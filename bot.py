import os
import time
import threading
import re
from threading import Thread
from flask import Flask
import telebot
from telebot import types
import requests

TOKEN = os.environ.get('BOT_TOKEN', '9006379873:AAFAqMpfyhsk3pPXT53OFs7tHwOue9FsH4o')
ADMIN_CHAT_ID = int(os.environ.get('ADMIN_CHAT_ID', '8208422375'))
GOOGLE_SHEET_WEB_APP_URL = os.environ.get(
    'GOOGLE_SHEET_WEB_APP_URL',
    'https://script.google.com/macros/s/AKfycbzQKLZvDOIOFLlcrtUjCt9jhLPf2DSkWOKgHyHb28HzASM8-8KkIYtN8DamLQVi57XejA/exec'
)

bot = telebot.TeleBot(TOKEN)

user_lang = {}
user_pvz_key = {}
user_action = {}
user_category = {}
user_media_buffer = {}
user_timers = {}
dialogue_timers = {}
admin_message_mapping = {}
active_dialogue = {}

buffer_lock = threading.Lock()

MAX_FILES_LIMIT = 10
MAX_FILE_SIZE_MB = 20
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
MAX_MAPPING_SIZE = 500
DIALOGUE_TIMEOUT = 1800
MEDIA_BUFFER_DELAY = 5.0


def add_to_mapping(msg_id, client_id):
    with buffer_lock:
        admin_message_mapping[msg_id] = client_id
        if len(admin_message_mapping) > MAX_MAPPING_SIZE:
            oldest_key = next(iter(admin_message_mapping))
            admin_message_mapping.pop(oldest_key, None)


def close_dialogue(chat_id):
    with buffer_lock:
        if active_dialogue.get(chat_id):
            active_dialogue.pop(chat_id, None)
            timer = dialogue_timers.pop(chat_id, None)
            if timer:
                timer.cancel()
            try:
                bot.send_message(
                    chat_id,
                    "⏳ Время сеанса связи по этому обращению истекло. Чтобы начать новое обращение, пожалуйста, нажмите /start."
                )
            except Exception:
                pass


def refresh_dialogue_timer(chat_id):
    with buffer_lock:
        old_timer = dialogue_timers.pop(chat_id, None)
        if old_timer:
            old_timer.cancel()
        active_dialogue[chat_id] = True
        timer = threading.Timer(DIALOGUE_TIMEOUT, close_dialogue, args=(chat_id,))
        timer.daemon = True
        dialogue_timers[chat_id] = timer
        timer.start()


PINNED_TEMPLATES_TEXT = (
    "📋 **ШАБЛОНЫ ОТВЕТОВ КЛИЕНТАМ**\n"
    "(Нажмите на нужный текст, чтобы скопировать, отредактируйте и ответьте клиенту):\n\n"
    "1️⃣ **В работу (Русский):**\n"
    "`Здравствуйте! Спасибо за обращение. Мы уже начали разбирать эту ситуацию с сотрудниками точки.`\n\n"
    "2️⃣ **В работу (Узбекский):**\n"
    "`Assalomu alaykum! Murojaatingiz uchun rahmat. Biz hozirda bu holatni punkt xodimlari bilan birgalikda o‘rganib chiqyapmiz.`\n\n"
    "3️⃣ **Уточнить детали (Русский):**\n"
    "`Здравствуйте! Чтобы мы могли точнее во всем разобраться, подскажите, пожалуйста, точную дату, примерное время визита или номер заказа.`\n\n"
    "4️⃣ **Уточнить детали (Узбекский):**\n"
    "`Assalomu alaykum! Vaziyatni aniqroq o‘rganib chiqishimiz uchun, iltimos, tashrif sanasi, taxminiy vaqt yoki buyurtma raqamini yozib yuboring.`\n\n"
    "5️⃣ **Решено / Извинения (Русский):**\n"
    "`Здравствуйте! Спасибо, что сообщили. Мы устранили проблему и провели работу с персоналом. Приносим извинения!`\n\n"
    "6️⃣ **Решено / Извинения (Узбекский):**\n"
    "`Assalomu alaykum! Xabar berganingiz uchun rahmat. Muammoni bartaraf etdik, xodimlar bilan ish olib bordik. Uzr so‘raymiz!`\n\n"
    "7️⃣ **Благодарность (Русский):**\n"
    "`Здравствуйте! Большое спасибо за теплые слова и высокую оценку! Обязательно передадим вашу благодарность сотруднику.`\n\n"
    "8️⃣ **Благодарность (Узбекский):**\n"
    "`Assalomu alaykum! Iliq so‘zlaringiz uchun katta rahmat! Minnatdorchiligingizni xodimimizga yetkazamiz.`\n\n"
    "9️⃣ **Другой ПВЗ / Не наша точка (Русский):**\n"
    "`Здравствуйте! К сожалению, этот бот принимает обращения только по нашим точкам. Ваша проблема относится к другому пункту выдачи. Пожалуйста, обратитесь в официальную службу поддержки в приложении Uzum Market.`\n\n"
    "🔟 **Другой ПВЗ / Не наша точка (Узбекский):**\n"
    "`Assalomu alaykum! Afsuski, ushbu bot faqat bizning punktlar bo‘yicha murojaatlarni qabul qiladi. Sizning murojaatingiz boshqa punktga tegishli. Iltimos, rasmiy Uzum Market ilovasidagi qo‘llab-quvvatlash xizmatiga murojaat qiling.`"
)

PVZ_NAMES_RU = {
    'pvz1': '📍 ПВЗ №1 ДУКЕНТ-КАСКАД (14-квартал, дом-6)',
    'pvz2': '📍 ПВЗ №2 УРИКЗОР_МАРКЕТ (ул. Ахунбабаева, дом-14/1)',
    'pvz3': '📍 ПВЗ №3 УНИВЕРСИТЕТ (ул. Узбекистон Мустакиллиги, дом-80)',
    'pvz4': '📍 ПВЗ №4 30-ЛЕТ_ЗАМИН-1 (ул. Бунёдкор, дом-210)',
}

PVZ_NAMES_UZ = {
    'pvz1': '📍 BTP №1 DUKENT-KASKAD (14-kvartal, 6-uy)',
    'pvz2': '📍 BTP №2 O‘RIKZOR_MARKET (Oxunboboyev ko‘chasi, 14/1-uy)',
    'pvz3': '📍 BTP №3 UNIVERSITET (O‘zbekiston Mustaqilligi ko‘chasi, 80-uy)',
    'pvz4': '📍 BTP №4 30-YIL ZAMIN-1 (Bunyodkor ko‘chasi, 210-uy)',
}

TEXTS = {
    'ru': {
        'choose_action': 'Пожалуйста, выберите цель вашего обращения:',
        'btn_complaint': '📩 Обращение к руководству ПВЗ',
        'btn_praise': '⭐️ Поблагодарить сотрудника',
        'choose_category': 'Выберите категорию вопроса:',
        'cat_1': '🗣 Грубость / Хамство персонала',
        'cat_2': '⏳ Очередь / Медленное обслуживание',
        'cat_3': '📦 Ошибка при выдаче заказа',
        'cat_4': '🧹 Чистота / Порядок в помещении',
        'cat_5': '📝 Другой вопрос или предложение',
        'welcome_complaint': (
            'Категория: {cat}\n'
            'Точка: {pvz}\n\n'
            'Опишите детали вашего обращения.\n'
            f'📌 Можно отправить до {MAX_FILES_LIMIT} файлов (каждый до {MAX_FILE_SIZE_MB} МБ). Бот подождет и отправит всё автоматически.'
        ),
        'welcome_praise': (
            'Вы выбрали: Поблагодарить сотрудника (точка: {pvz}).\n\n'
            'Напишите ваши слова благодарности или отправьте фото/видео.'
        ),
        'success_complaint': '✅ Ваше обращение успешно направлено руководству ПВЗ. Спасибо за помощь в улучшении сервиса!',
        'success_praise': '✅ Ваша благодарность успешно передана руководству! Большое спасибо за теплые слова!',
        'file_too_big': f'⚠️ Файл превышает лимит {MAX_FILE_SIZE_MB} МБ и не был добавлен.',
        'file_limit': f'⚠️ Достигнут лимит {MAX_FILES_LIMIT} файлов за одно обращение.',
    },
    'uz': {
        'choose_action': 'Murojaatingiz maqsadini tanlang:',
        'btn_complaint': '📩 BTP rahbariyatiga murojaat',
        'btn_praise': '⭐️ Xodimga minnatdorchilik bildirish',
        'choose_category': 'Mavzu turini tanlang:',
        'cat_1': "🗣 Xodimning qo'pol muomalasi",
        'cat_2': '⏳ Sekin xizmat / Navbat',
        'cat_3': '📦 Buyurtmadagi xatolik',
        'cat_4': '🧹 Xona tozaligi / Tartib',
        'cat_5': '📝 Boshqa taklif yoki savol',
        'welcome_complaint': (
            'Kategoriya: {cat}\n'
            'Punkt: {pvz}\n\n'
            'Murojaatingiz tafsilotlarini yozib qoldiring.\n'
            f'📌 Ko‘pi bilan {MAX_FILES_LIMIT} ta fayl (har biri {MAX_FILE_SIZE_MB} MB gacha) yuborishingiz mumkin. Bot kutib, avtomatik yuboradi.'
        ),
        'welcome_praise': (
            'Siz tanladingiz: Xodimga minnatdorchilik bildirish (punkt: {pvz}).\n\n'
            'Minnatdorchilik so‘zlaringizni yoki rasmlarni yuboring.'
        ),
        'success_complaint': '✅ Murojaatingiz BTP rahbariyatiga muvaffaqiyatli yuborildi. Xizmat sifatini yaxshilashga yordam berganingiz uchun rahmat!',
        'success_praise': '✅ Minnatdorchiligingiz rahbariyatga yetkazildi! Iliq so‘zlaringiz uchun katta rahmat!',
        'file_too_big': f'⚠️ Fayl hajmi {MAX_FILE_SIZE_MB} MB dan katta, qo‘shilmadi.',
        'file_limit': f'⚠️ Bitta murojaatda eng ko‘pi bilan {MAX_FILES_LIMIT} ta fayl yuborish mumkin.',
    },
}

app = Flask('')


@app.route('/')
def home():
    return 'Bot is active and running 24/7!'


def run():
    port = int(os.environ.get('PORT', 8080))
    app.run(host='0.0.0.0', port=port, use_reloader=False)


def keep_alive():
    t = Thread(target=run, daemon=True)
    t.start()


def get_pvz_label(pvz_key, lang):
    mapping = PVZ_NAMES_UZ if lang == 'uz' else PVZ_NAMES_RU
    return mapping.get(pvz_key, mapping['pvz1'])


def send_language_keyboard(chat_id):
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton('🇷🇺 Русский', callback_data='lang_ru'),
        types.InlineKeyboardButton("🇺🇿 O'zbekcha", callback_data='lang_uz'),
    )
    bot.send_message(
        chat_id,
        'Выберите язык / Tilni tanlang:',
        reply_markup=markup
    )


def send_action_keyboard(chat_id, lang):
    t = TEXTS[lang]
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(t['btn_complaint'], callback_data='act_complaint'))
    markup.add(types.InlineKeyboardButton(t['btn_praise'], callback_data='act_praise'))
    bot.send_message(chat_id, t['choose_action'], reply_markup=markup)


def send_category_keyboard(chat_id, lang):
    t = TEXTS[lang]
    markup = types.InlineKeyboardMarkup()
    for i in range(1, 6):
        markup.add(types.InlineKeyboardButton(t[f'cat_{i}'], callback_data=f'cat_{i}'))
    bot.send_message(chat_id, t['choose_category'], reply_markup=markup)


def log_to_google_sheets(payload):
    if not GOOGLE_SHEET_WEB_APP_URL:
        return
    try:
        requests.post(GOOGLE_SHEET_WEB_APP_URL, json=payload, timeout=10)
    except Exception as e:
        print(f'Google Sheets error: {e}')


def flush_media_buffer(chat_id):
    with buffer_lock:
        data = user_media_buffer.pop(chat_id, None)
        timer = user_timers.pop(chat_id, None)
        if timer:
            timer.cancel()

    if not data:
        return

    lang = data.get('lang', 'ru')
    pvz_key = data.get('pvz_key', 'pvz1')
    action = data.get('action', 'complaint')
    category = data.get('category', '-')
    texts = data.get('texts', [])
    items = data.get('items', [])
    user_info = data.get('user_info', '')
    pvz_label = get_pvz_label(pvz_key, lang)

    header = (
        f"{'📩 ОБРАЩЕНИЕ' if action == 'complaint' else '⭐️ БЛАГОДАРНОСТЬ'}\n"
        f"👤 Клиент: {user_info} (ID: `{chat_id}`)\n"
        f"🌐 Язык: {lang.upper()}\n"
        f"{pvz_label}\n"
        f"{f'🗂 Категория: {category}\n' if action == 'complaint' else ''}"
        f"💬 Текст: {' | '.join(texts) if texts else '(без текста)'}"
    )

    try:
        admin_msg = bot.send_message(ADMIN_CHAT_ID, header, parse_mode='Markdown')
        add_to_mapping(admin_msg.message_id, chat_id)

        for item in items:
            kind = item['kind']
            file_id = item['file_id']
            sent = None
            if kind == 'photo':
                sent = bot.send_photo(ADMIN_CHAT_ID, file_id)
            elif kind == 'video':
                sent = bot.send_video(ADMIN_CHAT_ID, file_id)
            elif kind == 'document':
                sent = bot.send_document(ADMIN_CHAT_ID, file_id)
            elif kind == 'voice':
                sent = bot.send_voice(ADMIN_CHAT_ID, file_id)
            if sent:
                add_to_mapping(sent.message_id, chat_id)

        success_text = TEXTS[lang]['success_praise'] if action == 'praise' else TEXTS[lang]['success_complaint']
        bot.send_message(chat_id, success_text)
        refresh_dialogue_timer(chat_id)

        log_to_google_sheets({
            'chat_id': chat_id,
            'user_info': user_info,
            'lang': lang,
            'pvz': pvz_label,
            'action': action,
            'category': category,
            'text': ' | '.join(texts),
            'files_count': len(items),
            'timestamp': int(time.time()),
        })
    except Exception as e:
        print(f'Error sending to admin: {e}')


def schedule_flush(chat_id, message, media_item=None, text_part=None):
    with buffer_lock:
        lang = user_lang.get(chat_id, 'ru')
        pvz_key = user_pvz_key.get(chat_id, 'pvz1')
        action = user_action.get(chat_id, 'complaint')
        category = user_category.get(chat_id, '-')

        u = message.from_user
        username = f"@{u.username}" if u and u.username else "без username"
        full_name = " ".join(filter(None, [u.first_name if u else "", u.last_name if u else ""])).strip() or "Клиент"

        buf = user_media_buffer.setdefault(chat_id, {
            'lang': lang,
            'pvz_key': pvz_key,
            'action': action,
            'category': category,
            'user_info': f"{full_name} ({username})",
            'texts': [],
            'items': [],
        })

        if text_part:
            buf['texts'].append(text_part)

        if media_item:
            if len(buf['items']) >= MAX_FILES_LIMIT:
                try:
                    bot.send_message(chat_id, TEXTS[lang]['file_limit'])
                except Exception:
                    pass
            else:
                buf['items'].append(media_item)

        old_timer = user_timers.pop(chat_id, None)
        if old_timer:
            old_timer.cancel()

        timer = threading.Timer(MEDIA_BUFFER_DELAY, flush_media_buffer, args=(chat_id,))
        timer.daemon = True
        user_timers[chat_id] = timer
        timer.start()


@bot.message_handler(commands=['start'])
def send_welcome(message):
    try:
        chat_id = message.chat.id
        with buffer_lock:
            user_lang.pop(chat_id, None)
            user_pvz_key.pop(chat_id, None)
            user_action.pop(chat_id, None)
            user_category.pop(chat_id, None)
            user_media_buffer.pop(chat_id, None)
            active_dialogue.pop(chat_id, None)
            t1 = user_timers.pop(chat_id, None)
            if t1:
                t1.cancel()
            t2 = dialogue_timers.pop(chat_id, None)
            if t2:
                t2.cancel()

        current_pvz_key = 'pvz1'
        args = (message.text or '').split()
        if len(args) > 1:
            param = re.sub(r'[^a-zA-Z0-9_-]', '', args[1]).lower()
            if param in PVZ_NAMES_RU:
                current_pvz_key = param

        user_pvz_key[chat_id] = current_pvz_key
        send_language_keyboard(chat_id)
    except Exception as e:
        print(f'Error in /start: {e}')


@bot.message_handler(commands=['templates'])
def send_templates(message):
    if message.chat.id == ADMIN_CHAT_ID:
        bot.send_message(ADMIN_CHAT_ID, PINNED_TEMPLATES_TEXT, parse_mode='Markdown')


@bot.callback_query_handler(func=lambda call: True)
def handle_callback(call):
    chat_id = call.message.chat.id
    data = call.data or ''

    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    if data.startswith('lang_'):
        lang = data.split('_', 1)[1]
        if lang not in TEXTS:
            lang = 'ru'
        user_lang[chat_id] = lang
        send_action_keyboard(chat_id, lang)

    elif data == 'act_complaint':
        lang = user_lang.get(chat_id, 'ru')
        user_action[chat_id] = 'complaint'
        send_category_keyboard(chat_id, lang)

    elif data == 'act_praise':
        lang = user_lang.get(chat_id, 'ru')
        user_action[chat_id] = 'praise'
        pvz_label = get_pvz_label(user_pvz_key.get(chat_id, 'pvz1'), lang)
        bot.send_message(chat_id, TEXTS[lang]['welcome_praise'].format(pvz=pvz_label))

    elif data.startswith('cat_'):
        lang = user_lang.get(chat_id, 'ru')
        cat_text = TEXTS[lang].get(data, TEXTS[lang]['cat_5'])
        user_category[chat_id] = cat_text
        pvz_label = get_pvz_label(user_pvz_key.get(chat_id, 'pvz1'), lang)
        bot.send_message(
            chat_id,
            TEXTS[lang]['welcome_complaint'].format(cat=cat_text, pvz=pvz_label)
        )


@bot.message_handler(content_types=['text', 'photo', 'video', 'document', 'voice'])
def handle_messages(message):
    chat_id = message.chat.id

    # Ответ администратора клиенту через Reply
    if chat_id == ADMIN_CHAT_ID and message.reply_to_message:
        client_id = admin_message_mapping.get(message.reply_to_message.message_id)
        if client_id:
            try:
                bot.copy_message(client_id, ADMIN_CHAT_ID, message.message_id)
                refresh_dialogue_timer(client_id)
                bot.reply_to(message, '✅ Ответ отправлен клиенту.')
            except Exception as e:
                bot.reply_to(message, f'❌ Не удалось отправить ответ: {e}')
        return

    if chat_id == ADMIN_CHAT_ID:
        return

    lang = user_lang.get(chat_id)
    if not lang:
        send_language_keyboard(chat_id)
        return

    if chat_id not in user_action:
        send_action_keyboard(chat_id, lang)
        return

    media_item = None
    text_part = None

    if message.content_type == 'text':
        text_part = message.text
    elif message.content_type == 'photo':
        photo = message.photo[-1]
        if photo.file_size and photo.file_size > MAX_FILE_SIZE_BYTES:
            bot.send_message(chat_id, TEXTS[lang]['file_too_big'])
            return
        media_item = {'kind': 'photo', 'file_id': photo.file_id}
        if message.caption:
            text_part = message.caption
    elif message.content_type == 'video':
        vid = message.video
        if vid.file_size and vid.file_size > MAX_FILE_SIZE_BYTES:
            bot.send_message(chat_id, TEXTS[lang]['file_too_big'])
            return
        media_item = {'kind': 'video', 'file_id': vid.file_id}
        if message.caption:
            text_part = message.caption
    elif message.content_type == 'document':
        doc = message.document
        if doc.file_size and doc.file_size > MAX_FILE_SIZE_BYTES:
            bot.send_message(chat_id, TEXTS[lang]['file_too_big'])
            return
        media_item = {'kind': 'document', 'file_id': doc.file_id}
        if message.caption:
            text_part = message.caption
    elif message.content_type == 'voice':
        voice = message.voice
        if voice.file_size and voice.file_size > MAX_FILE_SIZE_BYTES:
            bot.send_message(chat_id, TEXTS[lang]['file_too_big'])
            return
        media_item = {'kind': 'voice', 'file_id': voice.file_id}

    schedule_flush(chat_id, message, media_item=media_item, text_part=text_part)


def init_admin_templates():
    try:
        msg = bot.send_message(ADMIN_CHAT_ID, PINNED_TEMPLATES_TEXT, parse_mode='Markdown')
        try:
            bot.pin_chat_message(ADMIN_CHAT_ID, msg.message_id, disable_notification=True)
        except Exception as e:
            print(f'Pin warning: {e}')
        print('Шаблоны успешно отправлены в чат администратора!')
    except Exception as e:
        print(f'Admin templates warning (не критично для старта): {e}')


if __name__ == '__main__':
    keep_alive()
    threading.Thread(target=init_admin_templates, daemon=True).start()
    print('Старт приема сообщений (polling)...')
    while True:
        try:
            bot.infinity_polling(none_stop=True, interval=1, timeout=30)
        except Exception as e:
            print(f'Polling error: {e}')
            time.sleep(5)
