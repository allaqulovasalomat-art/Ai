"""
Telegram AI bot (ChatGPT'ga o'xshash) - OpenRouter API bilan.

O'rnatish:
    pip install python-telegram-bot openai

Ishga tushirish:
    python ai_bot.py
"""
import os
import base64
import logging

from openai import AsyncOpenAI
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ContextTypes, filters,
)

logging.basicConfig(level=logging.INFO)

# Diqqat: bu faylni hech kimga yubormang va GitHub'ga yuklamang!
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "9268629223:AAFtnYpIPmHKwcf01TGpqGUnqET-GhjCAtQ")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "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")

# Modellarni xohlaganingizcha almashtiring: openrouter.ai/models (":free" bepul)
TEXT_MODEL = "meta-llama/llama-3.3-70b-instruct:free"
VISION_MODEL = "google/gemma-3-27b-it:free"

client = AsyncOpenAI(base_url="https://openrouter.ai/api/v1", api_key=OPENROUTER_API_KEY)

MODES = {
    "oddiy": "Sen foydali yordamchisan. Foydalanuvchi qaysi tilda yozsa, shu tilda javob ber.",
    "dasturchi": "Sen tajribali dasturchisan. Aniq, ishlaydigan kod va qisqa izoh ber.",
    "tarjimon": "Sen tarjimonsan. Yuborilgan matnni so'ralgan tilga tarjima qil, ortiqcha gap qo'shma.",
    "oqituvchi": "Sen sabrli o'qituvchisan. Mavzuni oddiy tilda, misollar bilan tushuntir.",
    "yozuvchi": "Sen ijodiy yozuvchisan. Hikoya, maqola va she'rlarni chiroyli yoz.",
}
MAX_HISTORY = 20

# user_id -> {"mode": str, "history": list}
sessions: dict[int, dict] = {}


def get_session(uid: int) -> dict:
    if uid not in sessions:
        sessions[uid] = {"mode": "oddiy", "history": []}
    return sessions[uid]


async def reply(update: Update, text: str):
    text = text or "Javob olinmadi, qayta urinib ko'ring."
    for i in range(0, len(text), 4000):
        await update.message.reply_text(text[i:i + 4000])


async def ask(update: Update, content, model: str = TEXT_MODEL, store_as: str | None = None):
    """content - matn yoki OpenAI formatidagi qismlar ro'yxati."""
    await update.message.chat.send_action(ChatAction.TYPING)
    s = get_session(update.effective_user.id)
    system = MODES[s["mode"]]

    if isinstance(content, str):
        user_msg = {"role": "user", "content": content}
    else:
        # ba'zi bepul modellar system rolini qabul qilmaydi, shuning uchun matnga qo'shamiz
        content = [{"type": "text", "text": system}] + content
        user_msg = {"role": "user", "content": content}

    messages = [{"role": "system", "content": system}] + s["history"] + [user_msg]
    try:
        resp = await client.chat.completions.create(model=model, messages=messages)
        answer = resp.choices[0].message.content
        s["history"].append({"role": "user", "content": store_as or (content if isinstance(content, str) else "[fayl]")})
        s["history"].append({"role": "assistant", "content": answer})
        s["history"] = s["history"][-MAX_HISTORY:]
        await reply(update, answer)
    except Exception as e:
        logging.exception("Xato")
        await reply(update, f"Xatolik yuz berdi: {e}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await reply(update, (
        "Salom! Men AI yordamchiman.\n\n"
        "Qila olaman:\n"
        "• Savollarga javob berish (suhbat xotirasi bilan)\n"
        "• Rasmni tahlil qilish (rasm yuboring)\n"
        "• PDF va matn fayllarni o'qish\n\n"
        "Buyruqlar:\n"
        "/new - yangi suhbat\n"
        "/mode - rejimni tanlash\n"
        "/help - yordam"
    ))


async def new_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    get_session(update.effective_user.id)["history"] = []
    await reply(update, "Yangi suhbat boshlandi.")


async def mode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or context.args[0] not in MODES:
        await reply(update, "Rejimlar: " + ", ".join(MODES) + "\nMasalan: /mode dasturchi")
        return
    sessions[update.effective_user.id] = {"mode": context.args[0], "history": []}
    await reply(update, f"Rejim: {context.args[0]}. Suhbat yangilandi.")


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await ask(update, update.message.text)


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    file = await update.message.photo[-1].get_file()
    b64 = base64.b64encode(bytes(await file.download_as_bytearray())).decode()
    caption = update.message.caption or "Bu rasmda nima bor? Batafsil tushuntir."
    await ask(update, [
        {"type": "text", "text": caption},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
    ], model=VISION_MODEL, store_as=f"[rasm yuborildi] {caption}")


async def on_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = update.message.document
    if doc.file_size and doc.file_size > 10 * 1024 * 1024:
        await reply(update, "Fayl juda katta (10 MB gacha).")
        return
    file = await doc.get_file()
    data = bytes(await file.download_as_bytearray())
    caption = update.message.caption or "Bu fayl mazmunini qisqacha tushuntirib ber."
    mime = doc.mime_type or ""
    if mime == "application/pdf":
        b64 = base64.b64encode(data).decode()
        await ask(update, [
            {"type": "text", "text": caption},
            {"type": "file", "file": {"filename": doc.file_name or "file.pdf",
                                      "file_data": f"data:application/pdf;base64,{b64}"}},
        ], model=VISION_MODEL, store_as=f"[PDF yuborildi] {caption}")
    else:
        text = data.decode("utf-8", errors="ignore")[:30000]
        await ask(update, f"{caption}\n\n{text}", store_as=f"[fayl yuborildi] {caption}")


def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("new", new_cmd))
    app.add_handler(CommandHandler("mode", mode_cmd))
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    app.add_handler(MessageHandler(filters.Document.ALL, on_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.run_polling()


if __name__ == "__main__":
    main()
