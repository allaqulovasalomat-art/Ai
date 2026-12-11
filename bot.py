"""
Videodan (yoki audiodan) vokal va minusovkani ajratuvchi Telegram bot.
Chegaralar: fayl hajmi 1 GB gacha, davomiyligi 30 daqiqagacha.

Oddiy Telegram Bot API botga faqat 20 MB gacha fayl yuklab olishga ruxsat
beradi. Shuning uchun bot LOKAL Bot API server orqali ishlaydi (2 GB gacha).

Ishga tushirish:
    1) docker compose up -d          # lokal Bot API server (docker-compose.yml)
    2) pip install -r requirements.txt
    3) export BOT_TOKEN="..."
    4) python bot.py
"""

import asyncio
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.filters import CommandStart
from aiogram.types import FSInputFile, Message

BOT_TOKEN = os.getenv("BOT_TOKEN", "9268629223:AAFtnYpIPmHKwcf01TGpqGUnqET-GhjCAtQ")
API_SERVER = os.getenv("API_SERVER", "http://localhost:8081")

MODEL = "htdemucs"                 # sifatliroq, lekin sekinroq: "htdemucs_ft"
MAX_SIZE_MB = 1024                 # 1 GB
MAX_DURATION_SEC = 30 * 60         # 30 daqiqa
MAX_PARALLEL_JOBS = 1              # uzun fayllar ko‘p xotira yeydi, 1 tavsiya

logging.basicConfig(level=logging.INFO)
dp = Dispatcher()
job_limit = asyncio.Semaphore(MAX_PARALLEL_JOBS)


async def run(*cmd: str) -> str:
    """Tashqi buyruqni bloklamasdan ishga tushiradi."""
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(err.decode(errors="ignore")[-1500:])
    return out.decode(errors="ignore")


async def get_duration(path: Path) -> float:
    """ffprobe orqali fayl davomiyligini (soniyada) aniqlaydi."""
    out = await run(
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(path),
    )
    return float(json.loads(out)["format"]["duration"])


async def has_audio(path: Path) -> bool:
    out = await run(
        "ffprobe", "-v", "error", "-select_streams", "a",
        "-show_entries", "stream=index", "-of", "json", str(path),
    )
    return bool(json.loads(out).get("streams"))


async def extract_audio(video: Path, wav: Path) -> None:
    """Videodan audio yo‘lakni 44.1 kHz stereo WAV qilib ajratadi."""
    await run(
        "ffmpeg", "-y", "-i", str(video), "-vn",
        "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(wav),
    )


async def separate(wav: Path, out_dir: Path) -> tuple[Path, Path]:
    """Demucs orqali vokal va minusga ajratadi."""
    await run(
        sys.executable, "-m", "demucs",
        "--two-stems=vocals", "-n", MODEL,
        "--mp3", "--mp3-bitrate", "320",
        "-o", str(out_dir), str(wav),
    )
    result = out_dir / MODEL / wav.stem
    return result / "vocals.mp3", result / "no_vocals.mp3"


def fmt_time(sec: float) -> str:
    return f"{int(sec // 60)}:{int(sec % 60):02d}"


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Salom! 🎬🎵\n\n"
        "Menga video yoki qo‘shiq yuboring — men undan:\n"
        "🎤 Vokalni\n🎹 Minusovkani\nalohida ajratib beraman.\n\n"
        f"Chegaralar: {MAX_SIZE_MB // 1024} GB gacha, "
        f"{MAX_DURATION_SEC // 60} daqiqagacha."
    )


@dp.message(F.video | F.video_note | F.audio | F.voice | F.document)
async def handle_media(message: Message, bot: Bot):
    file = (message.video or message.video_note or message.audio
            or message.voice or message.document)

    if message.document and not (file.mime_type or "").startswith(("audio", "video")):
        await message.answer("❌ Iltimos, video yoki audio fayl yuboring.")
        return

    if file.file_size and file.file_size > MAX_SIZE_MB * 1024 * 1024:
        await message.answer(f"❌ Fayl juda katta. Maksimum {MAX_SIZE_MB // 1024} GB.")
        return

    # Telegram davomiylikni bilsa — yuklab olmasdan oldin tekshiramiz
    duration = getattr(file, "duration", None)
    if duration and duration > MAX_DURATION_SEC:
        await message.answer(
            f"❌ Juda uzun ({fmt_time(duration)}). "
            f"Maksimum {MAX_DURATION_SEC // 60} daqiqa."
        )
        return

    title = Path(getattr(file, "file_name", None) or "track").stem
    status = await message.answer("⏳ Navbatga qo‘shildi...")
    work_dir = Path(tempfile.mkdtemp(prefix="sep_"))

    try:
        async with job_limit:
            await status.edit_text("📥 Fayl qabul qilinmoqda...")
            tg_file = await bot.get_file(file.file_id)
            # Lokal serverda file_path — diskdagi to‘liq yo‘l
            src = Path(tg_file.file_path)
            if not src.exists():
                src = work_dir / "input"
                await bot.download_file(tg_file.file_path, destination=src)

            if not await has_audio(src):
                await status.edit_text("❌ Bu faylda ovoz yo‘lagi yo‘q.")
                return

            real_duration = await get_duration(src)
            if real_duration > MAX_DURATION_SEC:
                await status.edit_text(
                    f"❌ Juda uzun ({fmt_time(real_duration)}). "
                    f"Maksimum {MAX_DURATION_SEC // 60} daqiqa."
                )
                return

            await status.edit_text("🎞 Videodan ovoz ajratilmoqda...")
            wav = work_dir / "audio.wav"
            await extract_audio(src, wav)

            await status.edit_text(
                f"🎛 Vokal va minus ajratilmoqda ({fmt_time(real_duration)})...\n"
                "Uzun fayllar uchun bu bir necha daqiqa vaqt olishi mumkin."
            )
            vocals, minus = await separate(wav, work_dir / "out")

        await status.edit_text("📤 Yuborilmoqda...")
        await message.answer_audio(
            FSInputFile(vocals, filename=f"{title} (vokal).mp3"),
            title=f"{title} — vokal", caption="🎤 Vokal",
            request_timeout=600,
        )
        await message.answer_audio(
            FSInputFile(minus, filename=f"{title} (minus).mp3"),
            title=f"{title} — minus", caption="🎹 Minusovka",
            request_timeout=600,
        )
        await status.delete()

    except Exception as e:
        logging.exception("Xatolik: %s", e)
        await status.edit_text("❌ Faylni qayta ishlashda xatolik yuz berdi.")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


async def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN o‘rnatilmagan!")
    session = AiohttpSession(
        api=TelegramAPIServer.from_base(API_SERVER, is_local=True),
        timeout=1800,
    )
    bot = Bot(BOT_TOKEN, session=session)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
