# language: Python 3.11+, file: main.py
# Telegram voice story bot for Render (Docker) — health server + polling.
import os
import uuid
import logging
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import asyncio
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, FSInputFile

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("rokeya_bot")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
LLM_API_BASE = os.getenv("LLM_API_BASE", "https://openrouter.ai/api/v1").rstrip("/")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "meta-llama/llama-3.3-70b-instruct:free")
TTS_VOICE = os.getenv("TTS_VOICE", "bn-BD-NabanitaNeural")
TTS_RATE = os.getenv("TTS_RATE", "-5%")
TTS_PITCH = os.getenv("TTS_PITCH", "+8Hz")
PORT = int(os.getenv("PORT", "10000"))

SYSTEM_PROMPT = (
    "You are a Bengali fiction writer penning vivid, character-driven scenes between adults. "
    "Write in natural spoken Bengali with sensory detail. Stay in character voice. "
    "Keep replies under 120 words so they sound good when read aloud."
)

bot = Bot(TELEGRAM_BOT_TOKEN)
dp = Dispatcher()


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):
        pass


def start_health_server():
    HTTPServer(("0.0.0.0", PORT), HealthHandler).serve_forever()


async def generate_reply(user_text: str) -> str:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_text},
    ]
    payload = {"model": LLM_MODEL, "messages": messages, "max_tokens": 512, "temperature": 0.9}
    headers = {"Authorization": f"Bearer {LLM_API_KEY}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=120.0) as client:
        r = await client.post(f"{LLM_API_BASE}/chat/completions", headers=headers, json=payload)
        if r.status_code >= 400:
            logger.error("LLM %s: %s", r.status_code, r.text[:300])
            raise RuntimeError(f"LLM {r.status_code}")
        return r.json()["choices"][0]["message"]["content"].strip()


async def synthesize(text: str) -> str:
    path = f"/tmp/{uuid.uuid4()}.mp3"
    try:
        import edge_tts
        c = edge_tts.Communicate(text, TTS_VOICE, rate=TTS_RATE, pitch=TTS_PITCH)
        await c.save(path)
        return path
    except Exception as e:
        logger.warning("edge-tts failed (%s), fallback gTTS", e)
        from gtts import gTTS
        gTTS(text=text, lang="bn", slow=False).save(path)
        return path


@dp.message(F.text == "/start")
async def start(msg: Message):
    await msg.answer("বস, যা লিখবেন — ভয়েসে উত্তর দেব।")


@dp.message(F.text)
async def on_text(msg: Message):
    await msg.bot.send_chat_action(msg.chat.id, "typing")
    try:
        text = await generate_reply(msg.text)
    except Exception as e:
        await msg.answer(f"উত্তর বানাতে সমস্যা: {e}")
        return

    await msg.answer(f"📝 {text}")

    try:
        mp3 = await synthesize(text)
        ogg = mp3.replace(".mp3", ".ogg")
        subprocess.run(
            ["ffmpeg", "-y", "-i", mp3, "-c:a", "libopus", "-b:a", "48k", ogg],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        await msg.answer_voice(FSInputFile(ogg), caption="🔊 ভয়েস রিপ্লাই")
    except Exception as e:
        await msg.answer(f"ভয়েস বানাতে সমস্যা: {e}")


async def main():
    threading.Thread(target=start_health_server, daemon=True).start()
    logger.info("Bot started")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())