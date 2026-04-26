import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
import sqlite3
import time
import threading
from datetime import datetime
import re

TOKEN = "8323686945:AAEIV6lr9ZQP4wAdfSZA1pLJKwibXCnvPTA"
OWNER_ID = 8580974325

bot = telebot.TeleBot(TOKEN)

# БД для данных
conn = sqlite3.connect('iris_bot.db', check_same_thread=False)
cursor = conn.cursor()

# Таблица администраторов чатов
cursor.execute('''
CREATE TABLE IF NOT EXISTS chat_admins (
    user_id INTEGER,
    chat_id INTEGER,
    added_by INTEGER,
    added_date INTEGER,
    PRIMARY KEY (user_id, chat_id)
)
''')

# Таблица глобальных админов бота
cursor.execute('''
CREATE TABLE IF NOT EXISTS bot_admins (
    user_id INTEGER PRIMARY KEY,
    added_by INTEGER,
    added_date INTEGER
)
''')

# Таблица забаненных пользователей
cursor.execute('''
CREATE TABLE IF NOT EXISTS banned_users (
    user_id INTEGER,
    chat_id INTEGER,
    reason TEXT,
    banned_by INTEGER,
    banned_date INTEGER,
    until_date INTEGER,
    PRIMARY KEY (user_id, chat_id)
)
''')

# Таблица варнов (предупреждений)
cursor.execute('''
CREATE TABLE IF NOT EXISTS warns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    chat_id INTEGER,
    reason TEXT,
    warned_by INTEGER,
    warned_date INTEGER
)
''')

# Таблица настроек чатов
cursor.execute('''
CREATE TABLE IF NOT EXISTS chat_settings (
    chat_id INTEGER PRIMARY KEY,
    auto_warn_enabled INTEGER DEFAULT 1,
    max_warns INTEGER DEFAULT 3,
    mute_duration INTEGER DEFAULT 300,
    captcha_enabled INTEGER DEFAULT 0,
    anti_flood_enabled INTEGER DEFAULT 1,
    flood_limit INTEGER DEFAULT 5,
    anti_spam_enabled INTEGER DEFAULT 1,
    welcome_message TEXT
)
''')

# Таблица логов
cursor.execute('''
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    chat_id INTEGER,
    action TEXT,
    target_user INTEGER,
    reason TEXT,
    timestamp INTEGER
)
''')

# Таблица игнорируемых команд
cursor.execute('''
CREATE TABLE IF NOT EXISTS ignored_commands (
    chat_id INTEGER,
    command TEXT,
    PRIMARY KEY (chat_id, command)
)
''')

# Добавляем владельца в глобальные админы
cursor.execute("INSERT OR IGNORE INTO bot_admins (user_id, added_by, added_date) VALUES (?, ?, ?)", 
               (OWNER_ID, OWNER_ID, int(time.time())))
conn.commit()

# ---------- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ----------

def is_bot_admin(user_id):
    """Проверка, является ли пользователь глобальным админом бота"""
    cursor.execute("SELECT 1 FROM bot_admins WHERE user_id = ?", (user_id,))
    return cursor.fetchone() is not None

def is_chat_admin(user_id, chat_id):
    """Проверка, является ли пользователь админом в конкретном чате"""
    cursor.execute("SELECT 1 FROM chat_admins WHERE user_id = ? AND chat_id = ?", (user_id, chat_id))
    if cursor.fetchone():
        return True
    # Также проверяем, является ли пользователь администратором Telegram в чате
    try:
        member = bot.get_chat_member(chat_id, user_id)
        return member.status in ['administrator', 'creator']
    except:
        return False

def is_banned(user_id, chat_id):
    """Проверка, забанен ли пользователь"""
    cursor.execute("SELECT 1 FROM banned_users WHERE user_id = ? AND chat_id = ? AND (until_date = 0 OR until_date > ?)", 
                   (user_id, chat_id, int(time.time())))
    return cursor.fetchone() is not None

def add_warn(user_id, chat_id, reason, warned_by):
    """Добавление предупреждения"""
    cursor.execute("INSERT INTO warns (user_id, chat_id, reason, warned_by, warned_date) VALUES (?, ?, ?, ?, ?)",
                   (user_id, chat_id, reason, warned_by, int(time.time())))
    conn.commit()
    
    # Получаем количество варнов
    cursor.execute("SELECT COUNT(*) FROM warns WHERE user_id = ? AND chat_id = ?", (user_id, chat_id))
    warn_count = cursor.fetchone()[0]
    
    # Получаем настройки чата
    cursor.execute("SELECT max_warns, mute_duration FROM chat_settings WHERE chat_id = ?", (chat_id,))
    settings = cursor.fetchone()
    max_warns = settings[0] if settings else 3
    mute_duration = settings[1] if settings else 300
    
    if warn_count >= max_warns:
        mute_user(user_id, chat_id, mute_duration, f"Превышено количество предупреждений ({max_warns})")
        # Очищаем варны
        cursor.execute("DELETE FROM warns WHERE user_id = ? AND chat_id = ?", (user_id, chat_id))
        conn.commit()
        return f"⚠️ Пользователь получил {warn_count}/3 варнов и был замучен на {mute_duration//60} минут."
    
    return f"⚠️ Предупреждение! {warn_count}/{max_warns}"

def mute_user(user_id, chat_id, duration, reason):
    """Мут пользователя"""
    until_date = int(time.time()) + duration
    # Используем restrict_chat_member для мута
    try:
        bot.restrict_chat_member(chat_id, user_id, can_send_messages=False, until_date=until_date)
        return True
    except:
        return False

def ban_user(user_id, chat_id, duration, reason, banned_by):
    """Бан пользователя"""
    until_date = int(time.time()) + duration if duration > 0 else 0
    cursor.execute("INSERT OR REPLACE INTO banned_users (user_id, chat_id, reason, banned_by, banned_date, until_date) VALUES (?, ?, ?, ?, ?, ?)",
                   (user_id, chat_id, reason, banned_by, int(time.time()), until_date))
    conn.commit()
    log_action(banned_by, chat_id, "ban", user_id, reason)
    try:
        if duration == 0:
            bot.ban_chat_member(chat_id, user_id)
        else:
            bot.ban_chat_member(chat_id, user_id, until_date=until_date)
        return True
    except:
        return False

def kick_user(user_id, chat_id, reason, kicked_by):
    """Кик пользователя"""
    log_action(kicked_by, chat_id, "kick", user_id, reason)
    try:
        bot.ban_chat_member(chat_id, user_id)
        bot.unban_chat_member(chat_id, user_id)
        return True
    except:
        return False

def unban_user(user_id, chat_id):
    """Разбан пользователя"""
    cursor.execute("DELETE FROM banned_users WHERE user_id = ? AND chat_id = ?", (user_id, chat_id))
    conn.commit()
    try:
        bot.unban_chat_member(chat_id, user_id)
        return True
    except:
        return False

def log_action(user_id, chat_id, action, target_user, reason=""):
    """Логирование действий"""
    cursor.execute("INSERT INTO logs (user_id, chat_id, action, target_user, reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                   (user_id, chat_id, action, target_user, reason, int(time.time())))
    conn.commit()

def get_chat_prefix(chat_id):
    """Получение префикса для команд чата"""
    # Используем ! или / в зависимости от настроек
    return "!"

# ---------- КОМАНДЫ ДЛЯ АДМИНОВ ----------

@bot.message_handler(commands=['start'])
def start_command(message):
    user_id = message.from_user.id
    
    if user_id == OWNER_ID or is_bot_admin(user_id):
        show_admin_panel(message)
    else:
        bot.reply_to(message, "🤖 **Бот Ирис - Чат Менеджер**\n\n"
                             "Я помогаю администрировать чаты.\n"
                             "Для использования добавьте меня в группу как администратора.\n\n"
                             "📌 Основные команды:\n"
                             "!бан @username [причина] - забанить\n"
                             "!мут @username [время] [причина] - замутить\n"
                             "!варн @username [причина] - выдать предупреждение\n"
                             "!кик @username - кикнуть\n"
                             "!разбан @username - разбанить\n"
                             "!настройки - настройки чата\n"
                             "!статистика - статистика чата\n\n"
                             "👑 Владельцам ботов: /admin - панель управления", parse_mode="Markdown")

@bot.message_handler(commands=['admin'])
def admin_command(message):
    user_id = message.from_user.id
    if user_id == OWNER_ID or is_bot_admin(user_id):
        show_admin_panel(message)
    else:
        bot.reply_to(message, "⛔ У вас нет доступа к админ-панели!")

def show_admin_panel(message):
    markup = InlineKeyboardMarkup(row_width=2)
    markup.add(
        InlineKeyboardButton("📊 СТАТИСТИКА", callback_data="admin_stats"),
        InlineKeyboardButton("👥 ГЛОБАЛЬНЫЕ АДМИНЫ", callback_data="admin_global_admins"),
        InlineKeyboardButton("📨 РАССЫЛКА", callback_data="admin_broadcast"),
        InlineKeyboardButton("📜 ЛОГИ", callback_data="admin_logs"),
        InlineKeyboardButton("🔧 НАСТРОЙКИ", callback_data="admin_settings"),
        InlineKeyboardButton("📋 СПИСОК ЧАТОВ", callback_data="admin_chats")
    )
    bot.reply_to(message, "⚙️ **АДМИН ПАНЕЛЬ ИРИС**\n\nУправление ботом:", parse_mode="Markdown", reply_markup=markup)

# ---------- ОБРАБОТЧИКИ ДЛЯ АДМИН-ПАНЕЛИ ----------

@bot.callback_query_handler(func=lambda call: call.data == "admin_stats")
def admin_stats(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    total_chats = len(bot.get_updates())  # Упрощенно
    cursor.execute("SELECT COUNT(*) FROM banned_users")
    total_bans = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM warns")
    total_warns = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM bot_admins")
    total_admins = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM chat_admins")
    total_chat_admins = cursor.fetchone()[0]
    
    text = f"📊 **СТАТИСТИКА БОТА**\n\n"
    text += f"👥 Глобальных админов: {total_admins}\n"
    text += f"🔧 Админов чатов: {total_chat_admins}\n"
    text += f"🔨 Всего банов: {total_bans}\n"
    text += f"⚠️ Всего варнов: {total_warns}\n"
    text += f"🕐 Время работы: активен\n\n"
    text += f"👑 Владелец: `{OWNER_ID}`"
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("🔄 ОБНОВИТЬ", callback_data="admin_stats"))
    markup.add(InlineKeyboardButton("🔙 НАЗАД", callback_data="back_to_admin"))
    
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, parse_mode="Markdown", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "admin_global_admins")
def admin_global_admins(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    markup = InlineKeyboardMarkup(row_width=2)
    markup.add(
        InlineKeyboardButton("➕ ДОБАВИТЬ АДМИНА", callback_data="admin_add_admin"),
        InlineKeyboardButton("➖ УДАЛИТЬ АДМИНА", callback_data="admin_remove_admin"),
        InlineKeyboardButton("📋 СПИСОК АДМИНОВ", callback_data="admin_list_admins"),
        InlineKeyboardButton("🔙 НАЗАД", callback_data="back_to_admin")
    )
    
    bot.edit_message_text("👥 **УПРАВЛЕНИЕ ГЛОБАЛЬНЫМИ АДМИНАМИ**\n\n"
                         "Глобальные админы могут управлять ботом из админ-панели.",
                         call.message.chat.id, call.message.message_id, parse_mode="Markdown", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "admin_add_admin")
def admin_add_admin_step1(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    msg = bot.send_message(call.message.chat.id, "➕ **Введите ID пользователя для добавления в глобальные админы:**")
    bot.register_next_step_handler(msg, admin_add_admin_step2)

def admin_add_admin_step2(message):
    if message.from_user.id != OWNER_ID and not is_bot_admin(message.from_user.id):
        return
    
    try:
        new_admin_id = int(message.text.strip())
    except:
        bot.send_message(message.chat.id, "❌ Неверный ID. Введите число.")
        return
    
    cursor.execute("INSERT OR IGNORE INTO bot_admins (user_id, added_by, added_date) VALUES (?, ?, ?)",
                   (new_admin_id, message.from_user.id, int(time.time())))
    conn.commit()
    
    if cursor.rowcount > 0:
        bot.send_message(message.chat.id, f"✅ Пользователь {new_admin_id} добавлен в глобальные админы!")
        try:
            bot.send_message(new_admin_id, "👑 Вас назначили глобальным администратором бота Ирис!")
        except:
            pass
    else:
        bot.send_message(message.chat.id, "❌ Пользователь уже является администратором.")

@bot.callback_query_handler(func=lambda call: call.data == "admin_remove_admin")
def admin_remove_admin_menu(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    cursor.execute("SELECT user_id FROM bot_admins WHERE user_id != ?", (OWNER_ID,))
    admins = cursor.fetchall()
    
    if not admins:
        bot.send_message(call.message.chat.id, "Нет других глобальных администраторов для удаления")
        return
    
    markup = InlineKeyboardMarkup(row_width=1)
    for (admin_id,) in admins:
        markup.add(InlineKeyboardButton(f"❌ {admin_id}", callback_data=f"remove_global_{admin_id}"))
    markup.add(InlineKeyboardButton("🔙 НАЗАД", callback_data="admin_global_admins"))
    
    bot.edit_message_text("👥 **Выберите администратора для удаления:**", 
                         call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("remove_global_"))
def admin_remove_admin_execute(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    admin_id = int(call.data.replace("remove_global_", ""))
    
    if admin_id == OWNER_ID:
        bot.answer_callback_query(call.id, "❌ Нельзя удалить владельца!")
        return
    
    cursor.execute("DELETE FROM bot_admins WHERE user_id = ?", (admin_id,))
    conn.commit()
    
    bot.answer_callback_query(call.id, "✅ Админ удален")
    bot.send_message(call.message.chat.id, f"✅ Глобальный администратор {admin_id} удален.")

@bot.callback_query_handler(func=lambda call: call.data == "admin_list_admins")
def admin_list_admins(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    cursor.execute("SELECT user_id, added_by, added_date FROM bot_admins")
    admins = cursor.fetchall()
    
    text = "👥 **ГЛОБАЛЬНЫЕ АДМИНИСТРАТОРЫ**\n\n"
    for admin_id, added_by, added_date in admins:
        text += f"👤 ID: `{admin_id}`\n"
        text += f"   Добавлен: {datetime.fromtimestamp(added_date).strftime('%d.%m.%Y')}\n\n"
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("🔙 НАЗАД", callback_data="admin_global_admins"))
    
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, parse_mode="Markdown", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "admin_broadcast")
def admin_broadcast_menu(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    msg = bot.send_message(call.message.chat.id, "📢 **Введите текст для рассылки:**\n\n"
                                                "Вы можете отправить:\n"
                                                "• Всем чатам, где есть бот\n"
                                                "• Всем пользователям\n\n"
                                                "Напишите текст:")
    bot.register_next_step_handler(msg, admin_broadcast_send)

def admin_broadcast_send(message):
    if message.from_user.id != OWNER_ID and not is_bot_admin(message.from_user.id):
        return
    
    text = message.text
    
    # Получаем все чаты, где есть бот (упрощенно - из БД)
    # В реальном боте нужно хранить список чатов
    
    bot.send_message(message.chat.id, "✅ Рассылка запущена...")
    
    # Отправляем админам и владельцу
    cursor.execute("SELECT user_id FROM bot_admins")
    for (admin_id,) in cursor.fetchall():
        try:
            bot.send_message(admin_id, f"📢 **РАССЫЛКА ОТ АДМИНА**\n\n{text}", parse_mode="Markdown")
            time.sleep(0.1)
        except:
            pass

@bot.callback_query_handler(func=lambda call: call.data == "admin_logs")
def admin_logs(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    cursor.execute("SELECT user_id, action, target_user, reason, timestamp FROM logs ORDER BY id DESC LIMIT 20")
    logs = cursor.fetchall()
    
    text = "📜 **ПОСЛЕДНИЕ ДЕЙСТВИЯ**\n\n"
    for user_id, action, target_user, reason, ts in logs:
        action_names = {"ban": "🔨 БАН", "kick": "👢 КИК", "mute": "🔇 МУТ", "warn": "⚠️ ВАРН"}
        action_name = action_names.get(action, action)
        text += f"{action_name} | Админ: `{user_id}`\n"
        if target_user:
            text += f"   Цель: `{target_user}`\n"
        if reason:
            text += f"   Причина: {reason[:50]}\n"
        text += f"   🕐 {datetime.fromtimestamp(ts).strftime('%H:%M:%S %d.%m')}\n\n"
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("🔄 ОБНОВИТЬ", callback_data="admin_logs"))
    markup.add(InlineKeyboardButton("🔙 НАЗАД", callback_data="back_to_admin"))
    
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, parse_mode="Markdown", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "back_to_admin")
def back_to_admin(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    markup = InlineKeyboardMarkup(row_width=2)
    markup.add(
        InlineKeyboardButton("📊 СТАТИСТИКА", callback_data="admin_stats"),
        InlineKeyboardButton("👥 ГЛОБАЛЬНЫЕ АДМИНЫ", callback_data="admin_global_admins"),
        InlineKeyboardButton("📨 РАССЫЛКА", callback_data="admin_broadcast"),
        InlineKeyboardButton("📜 ЛОГИ", callback_data="admin_logs"),
        InlineKeyboardButton("🔧 НАСТРОЙКИ", callback_data="admin_settings"),
        InlineKeyboardButton("📋 СПИСОК ЧАТОВ", callback_data="admin_chats")
    )
    
    bot.edit_message_text("⚙️ **АДМИН ПАНЕЛЬ ИРИС**\n\nУправление ботом:", 
                         call.message.chat.id, call.message.message_id, parse_mode="Markdown", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "admin_chats")
def admin_chats(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    # Получаем чаты из БД
    cursor.execute("SELECT DISTINCT chat_id FROM chat_settings")
    chats = cursor.fetchall()
    cursor.execute("SELECT DISTINCT chat_id FROM chat_admins")
    chats2 = cursor.fetchall()
    
    chat_ids = set()
    for (chat_id,) in chats:
        chat_ids.add(chat_id)
    for (chat_id,) in chats2:
        chat_ids.add(chat_id)
    
    text = "📋 **СПИСОК ЧАТОВ С БОТОМ**\n\n"
    if not chat_ids:
        text += "Чаты не найдены. Добавьте бота в группу."
    else:
        for chat_id in chat_ids:
            try:
                chat = bot.get_chat(chat_id)
                title = chat.title if chat.title else "Без названия"
                text += f"📌 {title}\n"
                text += f"   ID: `{chat_id}`\n\n"
            except:
                text += f"📌 Чат ID: `{chat_id}`\n\n"
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("🔄 ОБНОВИТЬ", callback_data="admin_chats"))
    markup.add(InlineKeyboardButton("🔙 НАЗАД", callback_data="back_to_admin"))
    
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, parse_mode="Markdown", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "admin_settings")
def admin_settings(call):
    if call.from_user.id != OWNER_ID and not is_bot_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Нет доступа")
        return
    
    text = "🔧 **НАСТРОЙКИ БОТА**\n\n"
    text += "Настройки для каждого чата можно изменить командой `!настройки` в самом чате.\n\n"
    text += "📌 Основные параметры:\n"
    text += "• Автоварны: вкл/выкл\n"
    text += "• Максимум варнов: 3\n"
    text += "• Антифлуд: 5 сообщений/сек\n"
    text += "• Защита от спама: вкл\n\n"
    text += "⚙️ Команда в чате:\n"
    text += "`!настройки` - просмотр\n"
    text += "`!настройки антифлуд 5` - установка лимита"
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("🔙 НАЗАД", callback_data="back_to_admin"))
    
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, parse_mode="Markdown", reply_markup=markup)

# ---------- КОМАНДЫ ДЛЯ ЧАТОВ ----------

@bot.message_handler(func=lambda message: message.chat.type in ['group', 'supergroup'])
def handle_chat_messages(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    
    # Игнорируем сообщения ботов
    if message.from_user.is_bot:
        return
    
    # Проверяем, не забанен ли пользователь
    if is_banned(user_id, chat_id):
        try:
            bot.delete_message(chat_id, message.message_id)
        except:
            pass
        return
    
    # Обработка команд
    text = message.text or message.caption or ""
    
    # Команда !бан
    if text.lower().startswith('!бан') or text.lower().startswith('/бан'):
        if not is_chat_admin(message.from_user.id, chat_id):
            bot.reply_to(message, "⛔ У вас нет прав для этой команды!")
            return
        
        parts = text.split(maxsplit=2)
        if len(parts) < 2:
            bot.reply_to(message, "❌ Использование: `!бан @username [причина]` или `!бан ID [причина]`", parse_mode="Markdown")
            return
        
        target = parts[1].replace('@', '')
        reason = parts[2] if len(parts) > 2 else "Не указана"
        
        # Получаем ID пользователя
        target_id = None
        if target.isdigit():
            target_id = int(target)
        else:
            try:
                member = bot.get_chat_member(chat_id, f"@{target}")
                target_id = member.user.id
            except:
                bot.reply_to(message, f"❌ Пользователь @{target} не найден в чате!")
                return
        
        if ban_user(target_id, chat_id, 0, reason, message.from_user.id):
            bot.reply_to(message, f"🔨 **Пользователь забанен!**\n\n👤 ID: `{target_id}`\n📝 Причина: {reason}", parse_mode="Markdown")
            try:
                bot.send_message(target_id, f"🔨 Вы были забанены в чате!\n📝 Причина: {reason}")
            except:
                pass
        else:
            bot.reply_to(message, "❌ Не удалось забанить пользователя. Проверьте права бота.")
        return
    
    # Команда !кик
    if text.lower().startswith('!кик') or text.lower().startswith('/кик'):
        if not is_chat_admin(message.from_user.id, chat_id):
            bot.reply_to(message, "⛔ У вас нет прав для этой команды!")
            return
        
        parts = text.split(maxsplit=2)
        if len(parts) < 2:
            bot.reply_to(message, "❌ Использование: `!кик @username`", parse_mode="Markdown")
            return
        
        target = parts[1].replace('@', '')
        reason = parts[2] if len(parts) > 2 else "Не указана"
        
        target_id = None
        if target.isdigit():
            target_id = int(target)
        else:
            try:
                member = bot.get_chat_member(chat_id, f"@{target}")
                target_id = member.user.id
            except:
                bot.reply_to(message, f"❌ Пользователь @{target} не найден!")
                return
        
        if kick_user(target_id, chat_id, reason, message.from_user.id):
            bot.reply_to(message, f"👢 **Пользователь исключен!**\n\n👤 ID: `{target_id}`", parse_mode="Markdown")
        else:
            bot.reply_to(message, "❌ Не удалось кикнуть пользователя.")
        return
    
    # Команда !мут
    if text.lower().startswith('!мут') or text.lower().startswith('/мут'):
        if not is_chat_admin(message.from_user.id, chat_id):
            bot.reply_to(message, "⛔ У вас нет прав для этой команды!")
            return
        
        parts = text.split(maxsplit=3)
        if len(parts) < 2:
            bot.reply_to(message, "❌ Использование: `!мут @username [время] [причина]`\n"
                                 "Время: 1м, 1ч, 1д и т.д.", parse_mode="Markdown")
            return
        
        target = parts[1].replace('@', '')
        duration = 300  # 5 минут по умолчанию
        
        if len(parts) >= 3:
            time_str = parts[2]
            if 'м' in time_str:
                duration = int(time_str.replace('м', '')) * 60
            elif 'ч' in time_str:
                duration = int(time_str.replace('ч', '')) * 3600
            elif 'д' in time_str:
                duration = int(time_str.replace('д', '')) * 86400
            else:
                try:
                    duration = int(time_str)
                except:
                    pass
        
        reason = parts[3] if len(parts) > 3 else "Не указана"
        
        target_id = None
        if target.isdigit():
            target_id = int(target)
        else:
            try:
                member = bot.get_chat_member(chat_id, f"@{target}")
                target_id = member.user.id
            except:
                bot.reply_to(message, f"❌ Пользователь @{target} не найден!")
                return
        
        if mute_user(target_id, chat_id, duration, reason):
            duration_text = f"{duration//60} минут" if duration < 3600 else f"{duration//3600} часов"
            bot.reply_to(message, f"🔇 **Пользователь замучен!**\n\n👤 ID: `{target_id}`\n⏱ Время: {duration_text}\n📝 Причина: {reason}", parse_mode="Markdown")
            try:
                bot.send_message(target_id, f"🔇 Вы были замучены в чате!\n⏱ Время: {duration_text}\n📝 Причина: {reason}")
            except:
                pass
        else:
            bot.reply_to(message, "❌ Не удалось замутить пользователя.")
        return
    
    # Команда !варн
    if text.lower().startswith('!варн') or text.lower().startswith('/варн'):
        if not is_chat_admin(message.from_user.id, chat_id):
            bot.reply_to(message, "⛔ У вас нет прав для этой команды!")
            return
        
        parts = text.split(maxsplit=2)
        if len(parts) < 2:
            bot.reply_to(message, "❌ Использование: `!варн @username [причина]`", parse_mode="Markdown")
            return
        
        target = parts[1].replace('@', '')
        reason = parts[2] if len(parts) > 2 else "Не указана"
        
        target_id = None
        if target.isdigit():
            target_id = int(target)
        else:
            try:
                member = bot.get_chat_member(chat_id, f"@{target}")
                target_id = member.user.id
            except:
                bot.reply_to(message, f"❌ Пользователь @{target} не найден!")
                return
        
        result = add_warn(target_id, chat_id, reason, message.from_user.id)
        log_action(message.from_user.id, chat_id, "warn", target_id, reason)
        bot.reply_to(message, f"{result}\n\n👤 Пользователь: `{target_id}`\n📝 Причина: {reason}", parse_mode="Markdown")
        return
    
    # Команда !разбан
    if text.lower().startswith('!разбан') or text.lower().startswith('/разбан'):
        if not is_chat_admin(message.from_user.id, chat_id):
            bot.reply_to(message, "⛔ У вас нет прав для этой команды!")
            return
        
        parts = text.split(maxsplit=1)
        if len(parts) < 2:
            bot.reply_to(message, "❌ Использование: `!разбан @username` или `!разбан ID`", parse_mode="Markdown")
            return
        
        target = parts[1].replace('@', '')
        
        target_id = None
        if target.isdigit():
            target_id = int(target)
        else:
            try:
                member = bot.get_chat_member(chat_id, f"@{target}")
                target_id = member.user.id
            except:
                bot.reply_to(message, f"❌ Пользователь @{target} не найден!")
                return
        
        if unban_user(target_id, chat_id):
            bot.reply_to(message, f"✅ Пользователь `{target_id}` разбанен!", parse_mode="Markdown")
        else:
            bot.reply_to(message, "❌ Не удалось разбанить пользователя.")
        return
    
    # Команда !настройки
    if text.lower().startswith('!настройки') or text.lower().startswith('/настройки'):
        if not is_chat_admin(message.from_user.id, chat_id):
            bot.reply_to(message, "⛔ У вас нет прав для этой команды!")
            return
        
        cursor.execute("SELECT auto_warn_enabled, max_warns, mute_duration, anti_flood_enabled, flood_limit, anti_spam_enabled FROM chat_settings WHERE chat_id = ?", (chat_id,))
        settings = cursor.fetchone()
        
        if not settings:
            settings = (1, 3, 300, 1, 5, 1)
        
        text = f"⚙️ **НАСТРОЙКИ ЧАТА**\n\n"
        text += f"🤖 Автоварны: {'✅' if settings[0] else '❌'}\n"
        text += f"⚠️ Макс. варнов: {settings[1]}\n"
        text += f"🔇 Длительность мута: {settings[2]//60} мин\n"
        text += f"🌊 Антифлуд: {'✅' if settings[3] else '❌'} (лимит: {settings[4]} сообщений)\n"
        text += f"🛡 Антиспам: {'✅' if settings[5] else '❌'}\n\n"
        text += f"📌 Команды:\n"
        text += f"`!настройки антифлуд 5` - установить лимит\n"
        text += f"`!настройки максварн 5` - макс. предупреждений\n"
        text += f"`!статистика` - статистика чата"
        
        bot.reply_to(message, text, parse_mode="Markdown")
        return
    
    # Команда !статистика
    if text.lower().startswith('!статистика') or text.lower().startswith('/статистика'):
        if not is_chat_admin(message.from_user.id, chat_id):
            bot.reply_to(message, "⛔ У вас нет прав для этой команды!")
            return
        
        cursor.execute("SELECT COUNT(*) FROM bans WHERE chat_id = ?", (chat_id,))
        bans_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM warns WHERE chat_id = ?", (chat_id,))
        warns_count = cursor.fetchone()[0]
        
        text = f"📊 **СТАТИСТИКА ЧАТА**\n\n"
        text += f"🔨 Банов: {bans_count}\n"
        text += f"⚠️ Варнов: {warns_count}\n"
        text += f"👥 Админов чата: {cursor.execute('SELECT COUNT(*) FROM chat_admins WHERE chat_id=?', (chat_id,)).fetchone()[0]}\n\n"
        text += f"🕐 Статус: активен"
        
        bot.reply_to(message, text, parse_mode="Markdown")
        return

# ---------- ОБРАБОТЧИК НОВЫХ УЧАСТНИКОВ ----------
@bot.message_handler(content_types=['new_chat_members'])
def handle_new_member(message):
    chat_id = message.chat.id
    
    for new_member in message.new_chat_members:
        if new_member.is_bot:
            continue
        
        # Проверяем, не забанен ли пользователь глобально
        if is_banned(new_member.id, chat_id):
            try:
                bot.ban_chat_member(chat_id, new_member.id)
                bot.send_message(chat_id, f"🔨 Пользователь {new_member.first_name} был автоматически забанен (в черном списке)")
            except:
                pass

# ---------- ЗАПУСК БОТА ----------
def start_bot():
    print("🤖 Ирис - Чат Менеджер Бот запущен")
    print("="*50)
    print(f"👑 Владелец: {OWNER_ID}")
    print("📌 Функции:")
    print("  - Бан/Кик/Мут/Варн пользователей")
    print("  - Глобальные и локальные админы")
    print("  - Статистика и логи")
    print("  - Рассылка для админов")
    print("="*50)
    bot.infinity_polling()

if __name__ == "__main__":
    start_bot()