# -*- coding: utf-8 -*-
import json
import os
import threading
import time as time_module
from datetime import datetime, date, timedelta

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

BOT_TOKEN = "8335820014:AAF59CiqHYP4JIfG7kbdDIsQs6eWrCvbs-0"
DATA_FILE = "tasks_db.json"
DEFAULT_REMINDER_TIME = "20:00"  # HH:MM, server/local PC time


# -------------------------
# Storage helpers
# -------------------------
def load_db():
    if not os.path.exists(DATA_FILE):
        return {"chats": {}}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_db(db):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def get_chat(db, chat_id):
    chats = db.setdefault("chats", {})
    chat = chats.setdefault(str(chat_id), {})
    chat.setdefault("tasks", [])
    chat.setdefault("next_id", 1)
    chat.setdefault("reminder_time", DEFAULT_REMINDER_TIME)
    return chat


# -------------------------
# Commands
# -------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    db = load_db()
    get_chat(db, chat_id)
    save_db(db)

    await update.message.reply_text(
        "Task Reminder Bot is active.\n\n"
        "Commands:\n"
        "/add_task [YYYY-MM-DD] task text\n"
        "/remove_task task_id\n"
        "/task_review\n"
        "/today\n"
        "/set_reminder_time HH:MM\n\n"
        "I will remind you about tomorrow's tasks every day."
    )


async def add_task(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    args = context.args

    if not args:
        await update.message.reply_text("Usage: /add_task 2025-12-19 Buy flowers\nOr: /add_task Call supplier")
        return

    # If first arg is date -> use it, else default to today
    try:
        task_date = datetime.strptime(args[0], "%Y-%m-%d").date()
        text = " ".join(args[1:]).strip()
        if not text:
            await update.message.reply_text("Please add task text after the date.")
            return
    except ValueError:
        task_date = date.today()
        text = " ".join(args).strip()

    db = load_db()
    chat = get_chat(db, chat_id)

    task_id = chat["next_id"]
    chat["next_id"] += 1
    chat["tasks"].append({"id": task_id, "text": text, "date": task_date.isoformat()})

    save_db(db)
    await update.message.reply_text(f"Added: #{task_id} for {task_date.isoformat()} - {text}")


async def remove_task(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /remove_task task_id")
        return

    task_id = int(context.args[0])

    db = load_db()
    chat = get_chat(db, chat_id)

    before = len(chat["tasks"])
    chat["tasks"] = [t for t in chat["tasks"] if t["id"] != task_id]
    save_db(db)

    if len(chat["tasks"]) < before:
        await update.message.reply_text(f"Removed task #{task_id}")
    else:
        await update.message.reply_text(f"Task #{task_id} not found")


async def task_review(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    db = load_db()
    chat = get_chat(db, chat_id)

    if not chat["tasks"]:
        await update.message.reply_text("No tasks yet.")
        return

    msg = "Your tasks:\n"
    for t in sorted(chat["tasks"], key=lambda x: (x["date"], x["id"])):
        msg += f"#{t['id']} • {t['date']} — {t['text']}\n"

    await update.message.reply_text(msg)


async def today(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    today_str = date.today().isoformat()

    db = load_db()
    chat = get_chat(db, chat_id)

    tasks = [t for t in chat["tasks"] if t["date"] == today_str]
    tasks = sorted(tasks, key=lambda x: x["id"])

    if not tasks:
        await update.message.reply_text("No tasks for today.")
        return

    msg = "Today's tasks:\n"
    for t in tasks:
        msg += f"#{t['id']} — {t['text']}\n"

    await update.message.reply_text(msg)


async def set_reminder_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not context.args:
        await update.message.reply_text("Usage: /set_reminder_time HH:MM (example: /set_reminder_time 20:00)")
        return

    raw = context.args[0].strip()
    try:
        hh, mm = raw.split(":")
        hh_i = int(hh)
        mm_i = int(mm)
        if not (0 <= hh_i <= 23 and 0 <= mm_i <= 59):
            raise ValueError
    except Exception:
        await update.message.reply_text("Invalid time format. Use HH:MM (example: 20:00).")
        return

    db = load_db()
    chat = get_chat(db, chat_id)
    chat["reminder_time"] = f"{hh_i:02d}:{mm_i:02d}"
    save_db(db)

    await update.message.reply_text(f"Reminder time set to {chat['reminder_time']} (PC/server time).")


# -------------------------
# Reminder thread (NO JobQueue, NO asyncio loop issues)
# -------------------------
def reminder_thread(app: Application):
    last_sent = {}  # chat_id -> "YYYY-MM-DD HH:MM" to avoid duplicates within the same minute

    while True:
        try:
            db = load_db()
            now_hm = datetime.now().strftime("%H:%M")
            tomorrow_str = (date.today() + timedelta(days=1)).isoformat()

            for chat_id_str, chat in db.get("chats", {}).items():
                reminder_time = chat.get("reminder_time", DEFAULT_REMINDER_TIME)
                if reminder_time != now_hm:
                    continue

                stamp = f"{date.today().isoformat()} {now_hm}"
                if last_sent.get(chat_id_str) == stamp:
                    continue  # already sent this minute
                last_sent[chat_id_str] = stamp

                tasks = [t for t in chat.get("tasks", []) if t.get("date") == tomorrow_str]
                tasks = sorted(tasks, key=lambda x: x["id"])

                if not tasks:
                    text = "Reminder: no tasks for tomorrow."
                else:
                    lines = ["Reminder: tomorrow's tasks:"]
                    for t in tasks:
                        lines.append(f"#{t['id']} — {t['text']}")
                    text = "\n".join(lines)

                # Send message from this background thread:
                app.create_task(app.bot.send_message(chat_id=int(chat_id_str), text=text))

        except Exception:
            pass

        time_module.sleep(20)  # check frequently; duplicate protection prevents spam


# -------------------------
# Main
# -------------------------
def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("add_task", add_task))
    app.add_handler(CommandHandler("remove_task", remove_task))
    app.add_handler(CommandHandler("task_review", task_review))
    app.add_handler(CommandHandler("today", today))
    app.add_handler(CommandHandler("set_reminder_time", set_reminder_time))

    # Start reminders in a background thread
    t = threading.Thread(target=reminder_thread, args=(app,), daemon=True)
    t.start()

    print("Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
