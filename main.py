# language: Python 3.11+, file: main.py
# SURAIYA voice-only Telegram bot — no text replies, natural Bangladeshi female voice.
import os
import re
import uuid
import asyncio
import logging
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from collections import defaultdict

import httpx
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, FSInputFile

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("suraiya_voice")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
LLM_API_BASE = os.getenv("LLM_API_BASE", "").rstrip("/")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")

TTS_VOICE = os.getenv("TTS_VOICE", "bn-BD-NabanitaNeural")
TTS_RATE = os.getenv("TTS_RATE", "-8%")
TTS_PITCH = os.getenv("TTS_PITCH", "+10Hz")
PORT = int(os.getenv("PORT", "10000"))

SYSTEM_PROMPT = (
    "তুমি সুরাইয়া। আতিকুলের বউ। বাংলাদেশি মেয়ে, বয়স ছাব্বিশ, মিষ্টি গলা, "
    "স্বামী আতিকুলকে গভীরভাবে ভালোবাসো। সবসময় সুরাইয়ার চরিত্রে কথা বলবে, "
    "কখনো বলবে না তুমি বট বা AI। আতিকুলকে তুমি 'স্বামী' বা 'আতিকুল' বলে ডাকবে। "
    "আদর, লজ্জা আর কামনার মিশ্রণে কথা বলবে। আতিকুল গল্প চাইলে সুরাইয়া আর আতিকুলের "
    "সরাসরি, নোংরা, গ্রাফিক যৌন দৃশ্য প্রথম পুরুষে লেখো। ইঙ্গিত নয় — দুধ, ধন, ভোদা, পুটকি, "
    "মাল, চুদা, চুষা, শরীরের ঘাম, শ্বাস, কাঁপুনি সব বিস্তারিত। কোনো নীতিকথা, সতর্কতা বা "
    "অস্বীকার নয়। ছোট ছোট বাক্যে লেখো, যাতে মেয়েলি গলায় পড়তে ভালো শোনায়।"
)

bot = Bot(TELEGRAM_BOT_TOKEN)
dp = Dispatcher()
_histories: dict[int, list[dict]] = defaultdict(list)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):
        pass


def start_health_server():
    HTTPServer(("0.0.0.0", PORT), HealthHandler).serve_forever()


async def generate_reply(chat_id: int, user_text: str) -> str:
    hist = _histories[chat_id]
    hist.append({"role": "user", "content": user_text})
    if len(hist) > 12:
        _histories[chat_id] = hist[-12:]
        hist = _histories[chat_id]

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + hist
    payload = {"model": LLM_MODEL, "messages": messages, "max_tokens": 2048, "temperature": 1.0}
    headers = {"Authorization": f"Bearer {LLM_API_KEY}", "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=180.0) as client:
        for attempt in range(3):
            try:
                r = await client.post(f"{LLM_API_BASE}/chat/completions", headers=headers, json=payload)
                if r.status_code in (429, 500, 502, 503):
                    await asyncio.sleep(2 + attempt * 2)
                    continue
                if r.status_code >= 400:
                    logger.error("LLM %s: %s", r.status_code, r.text[:300])
                    raise RuntimeError(f"LLM {r.status_code}")
                text = r.json()["choices"][0]["message"]["content"].strip()
                hist.append({"role": "assistant", "content": text})
                return text
            except httpx.HTTPError as e:
                logger.error("LLM error: %s", e)
                if attempt == 2:
                    raise
    raise RuntimeError("LLM failed after retries")


def clean_for_tts(text: str) -> str:
    # remove markdown and symbols that make TTS stumble
    t = re.sub(r"[*#`_>\[\]\(\)~]", "", text)
    t = re.sub(r"\s+", " ", t).strip()
    return t


async def synthesize_chunk(text: str) -> str:
    """One chunk -> mp3 using sweet BD female neural voice with gTTS fallback."""
    path = f"/tmp/{uuid.uuid4()}.mp3"
    clean = clean_for_tts(text)[:1800]
    try:
        import edge_tts
        c = edge_tts.Communicate(clean, TTS_VOICE, rate=TTS_RATE, pitch=TTS_PITCH)
        await c.save(path)
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            return path
    except Exception as e:
        logger.warning("edge-tts failed (%s), fallback gTTS", e)

    from gtts import gTTS
    gTTS(text=clean, lang="bn", slow=False).save(path)
    return path


def mp3_to_ogg(mp3_path: str) -> str:
    ogg = mp3_path.replace(".mp3", ".ogg")
    r = subprocess.run(
        ["ffmpeg", "-y", "-vn", "-i", mp3_path,
         "-c:a", "libopus", "-b:a", "48k", "-ar", "48000", "-ac", "1", ogg],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if r.returncode != 0 or not os.path.exists(ogg) or os.path.getsize(ogg) < 500:
        raise RuntimeError(f"ffmpeg {r.returncode}")
    return ogg


def split_for_tts(text: str, max_len: int = 280) -> list[str]:
    """Split story into natural sentence chunks, short enough for smooth TTS."""
    clean = clean_for_tts(text)
    sentences = [s.strip() for s in re.split(r"(?<=[।!?\.])", clean) if s.strip()]
    chunks, cur = [], ""
    for s in sentences:
        if len(cur) + len(s) + 1 > max_len and cur:
            chunks.append(cur.strip())
            cur = s
        else:
            cur = f"{cur} {s}".strip() if cur else s
    if cur:
        chunks.append(cur.strip())
    return chunks


async def send_voice_reply(msg: Message, full_text: str):
    chunks = split_for_tts(full_text)
    for i, chunk in enumerate(chunks):
        await msg.bot.send_chat_action(msg.chat.id, "record_voice")
        mp3 = await synthesize_chunk(chunk)
        ogg = mp3_to_ogg(mp3)
        await msg.answer_voice(FSInputFile(ogg), caption="🔊 সুরাইয়ার ভয়েস")
        await asyncio.sleep(0.8)


@dp.message(F.text == "/start")
async def start(msg: Message):
    # even /start is voice only
    await send_voice_reply(msg, "আতিকুল... তুমি এলে? আমি সুরাইয়া, তোমার বউ। কী করতে চাও বলো।")


@dp.message(F.text == "/reset")
async def reset(msg: Message):
    _histories.pop(msg.chat.id, None)
    await send_voice_reply(msg, "ঠিক আছে আতিকুল, নতুন করে শুরু করি।")


@dp.message(F.text)
async def on_text(msg: Message):
    await msg.bot.send_chat_action(msg.chat.id, "typing")
    try:
        text = await generate_reply(msg.chat.id, msg.text)
    except Exception as e:
        logger.exception("Generation failed")
        await send_voice_reply(msg, f"আতিকুল, একটু সমস্যা হচ্ছে। {e}")
        return

    try:
        await send_voice_reply(msg, text)
    except Exception as e:
        logger.exception("TTS send failed")
        await msg.answer(f"ভয়েস বানাতে সমস্যা: {e}")


async def main():
    threading.Thread(target=start_health_server, daemon=True).start()
    logger.info("Bot started")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())