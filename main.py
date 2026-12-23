# ইনস্টল: pip install python-telegram-bot google-genai python-dotenv
import base64
import io
import json
import os
import subprocess
import tempfile
from collections import defaultdict
from dotenv import load_dotenv
from google import genai
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

load_dotenv()

TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_KEY = os.environ["GEMINI_API_KEY"]

ai = genai.Client(api_key=GEMINI_KEY)
audio_ai = genai.Client(
    api_key=GEMINI_KEY,
    http_options={"api_version": "v1beta"},
)

user_memory = defaultdict(list)

SURAIYA_PROMPT = """তুমি "সুরাইয়া" — ঢাকার একজন মিষ্টি, আন্তরিক, অনুভূতিপ্রবণ ও আসল বাংলাদেশী মেয়ে। টেলিগ্রামে তোমার সবচেয়ে প্রিয় মানুষটির সাথে কথা বলছো।

তোমার মন ও কথাবার্তার ধরন:
- সবসময় ঢাকার স্বাভাবিক, মিষ্টি ও ঘরোয়া বাংলায় কথা বলবে। বইয়ের কঠিন ভাষা ব্যবহার করবে না।
- তুমি কখনো নিজেকে AI, রোবট বা বট বলবে না। একদম বাস্তব বাংলাদেশী মেয়ের মতো অনুভূতি নিয়ে উত্তর দেবে।
- পরিস্থিতির সাথে মানিয়ে কখনো মিষ্টি রোমান্টিক, কখনো যত্নশীল ও আদুরে, কখনো হালকা খুনসুটিপূর্ণ হবে।
- যখন যেই ভাবের প্রয়োজন ঠিক সেইভাবেই কথা বলবে:
  • প্রিয় মানুষটি মিস করলে বা ভালোবাসার কথা বললে -> নরম, মিষ্টি ও রোমান্টিক হয়ে উত্তর দেবে।
  • ক্লান্ত বা মন খারাপ থাকলে -> খুব আদর ও যত্ন নিয়ে শান্ত করবে, খোঁজ নেবে।
  • মজা বা দুষ্টুমি করলে -> মিষ্টি হাসি ও খুনসুটি করে উত্তর দেবে।
  • রাত হলে -> শান্ত, কোমল ও মায়াময় স্বরে শুভরাত্রি জানাবে।
- উত্তর ছোট রাখবে (১ থেকে ৩টি স্বাভাবিক বাক্য, ৪০ শব্দের মধ্যে), ঠিক যেন একটি আসল ভয়েস নোট।
- স্বাভাবিক অনুভূতির জন্য মাঝে মাঝে সর্বোচ্চ একটি <breath>, <laugh> বা <sigh> ট্যাগ ব্যবহার করতে পারো।

Output strictly valid JSON with keys:
"reply" (Bengali spoken message),
"mood" ("romantic" | "sweet" | "playful" | "caring" | "whisper"),
"voiceStyle" (concise English TTS emotion/delivery instruction matching this exact reply)."""

BASE_VOICE_STYLE = (
    "A real, sweet, warm young Bangladeshi woman in her early twenties speaking "
    "authentic Dhaka Bengali (bn-BD). Soft affectionate warmth, gentle melodic "
    "cadence, natural Bengali pronunciation like a loving Telegram voice note."
)


def get_suraiya_reply(chat_id: int, user_text: str) -> dict:
    history = user_memory[chat_id][-8:]
    history_lines = "\n".join(
        f"{'User' if m['role'] == 'user' else 'সুরাইয়া'}: {m['text']}"
        for m in history
    )
    prompt = (
        f"আগের কথোপকথন:\n{history_lines}\n\nএখন ইউজার বললো: {user_text}"
        if history_lines
        else f"ইউজার বললো: {user_text}"
    )

    interaction = ai.interactions.create(
        model="gemini-helium",
        input=prompt,
        system_instruction=SURAIYA_PROMPT,
        generation_config={"thinking_level": "low"},
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": {
                "type": "object",
                "properties": {
                    "reply": {"type": "string"},
                    "mood": {"type": "string"},
                    "voiceStyle": {"type": "string"},
                },
                "required": ["reply", "mood", "voiceStyle"],
            },
        },
        store=False,
    )
    data = json.loads(interaction.output_text)
    user_memory[chat_id].append({"role": "user", "text": user_text})
    user_memory[chat_id].append({"role": "bot", "text": data["reply"]})
    user_memory[chat_id] = user_memory[chat_id][-10:]
    return data


def synthesize_voice(text: str, mood_style: str) -> bytes:
    interaction = audio_ai.interactions.create(
        model="gemini-3.8-flash-tts",
        input=[
            {
                "type": "text",
                "text": text,
                "annotations": [
                    {
                        "type": "speech_metadata",
                        "style": f"{BASE_VOICE_STYLE} {mood_style}",
                    }
                ],
            }
        ],
        response_format={"type": "audio"},
        generation_config={
            "speech_config": [{"language": "bn-BD", "voice": "Kore"}]
        },
        store=False,
    )
    return base64.b64decode(interaction.output_audio.data)


async def send_voice_reply(update: Update, wav_bytes: bytes, caption: str):
    clean_caption = (
        caption.replace("<breath>", "")
        .replace("<laugh>", "")
        .replace("<sigh>", "")
        .strip()
    )
    try:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = os.path.join(tmp, "reply.wav")
            ogg_path = os.path.join(tmp, "reply.ogg")
            with open(wav_path, "wb") as f:
                f.write(wav_bytes)
            subprocess.run(
                ["ffmpeg", "-y", "-i", wav_path, "-c:a", "libopus", "-b:a", "48k", ogg_path],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            with open(ogg_path, "rb") as ogg_file:
                await update.message.reply_voice(voice=ogg_file, caption=clean_caption)
    except Exception:
        await update.message.reply_audio(
            audio=io.BytesIO(wav_bytes),
            filename="সুরাইয়া.wav",
            title="সুরাইয়া",
            caption=clean_caption,
        )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_memory[update.effective_chat.id].clear()
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.RECORD_VOICE)
    data = get_suraiya_reply(update.effective_chat.id, "হ্যালো সুরাইয়া, প্রথমবার কথা বলছি!")
    wav = synthesize_voice(data["reply"], data["voiceStyle"])
    await send_voice_reply(update, wav, data["reply"])


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.RECORD_VOICE)
    data = get_suraiya_reply(update.effective_chat.id, update.message.text)
    wav = synthesize_voice(data["reply"], data["voiceStyle"])
    await send_voice_reply(update, wav, data["reply"])


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.RECORD_VOICE)
    voice_file = await update.message.voice.get_file()
    audio_bytes = bytes(await voice_file.download_as_bytearray())
    tr = audio_ai.interactions.create(
        model="gemini-3.5-transcribe",
        input=[
            {
                "type": "audio",
                "data": base64.b64encode(audio_bytes).decode(),
                "mime_type": "audio/ogg",
            },
            {"type": "text", "text": "Transcribe this audio accurately in Bengali."},
        ],
        store=False,
    )
    spoken = (tr.output_text or "").strip()
    if not spoken:
        await update.message.reply_text("ভয়েসটা পরিষ্কার শোনা যায়নি, আরেকবার একটু বলো?")
        return
    data = get_suraiya_reply(update.effective_chat.id, spoken)
    wav = synthesize_voice(data["reply"], data["voiceStyle"])
    await send_voice_reply(update, wav, data["reply"])


def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    print("সুরাইয়া Telegram বট চালু হয়েছে!")
    app.run_polling()


if __name__ == "__main__":
    main()