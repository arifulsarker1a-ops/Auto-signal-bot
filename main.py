import json
import logging
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Dict, List, Optional, Tuple, Union

from dotenv import load_dotenv
from google import genai
from google.genai import types
import requests
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# =========================================================================
# CONFIGURATION & ENVIRONMENT VARIABLES
# =========================================================================

load_dotenv()

SETTINGS_FILE = os.getenv("SETTINGS_FILE", "bot_settings.json")
CHANNELS_FILE = os.getenv("CHANNELS_FILE", "channels.json")

# ডিফল্ট ভ্যালু (কোনো হার্ডকোডেড সিক্রেট কী নেই, যাতে GitHub-এ ব্লক না হয়)
DEFAULT_TOKEN = os.getenv("BOT_TOKEN", "")
DEFAULT_API_URL = os.getenv(
    "MARKET_API_URL",
    "https://draw.ar-lottery01.com/WinGo/WinGo_1M/GetHistoryIssuePage.json",
)
DEFAULT_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

REGISTER_URL = os.getenv(
    "REGISTER_URL",
    "https://dkwin0.com/#/register?invitationCode=526831047336",
)
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/Sultan_9x")

PRIMARY_CHANNEL_ID = int(os.getenv("CHANNEL_ID", "-1002125064310"))
SECONDARY_CHANNEL_ID = int(os.getenv("SECOND_CHANNEL_ID", "-1004299565260"))

PRIMARY_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-pro")
BACKUP_GEMINI_MODELS = ["gemini-2.5-flash"]

TARGET_SESSION_WINS = int(os.getenv("TARGET_SESSION_WINS", "10"))
ADMIN_PASSWORD = os.getenv("BOT_PASSWORD", "qq1234")

# বাংলাদেশ টাইমজোন (UTC+6)
BD_TZ = timezone(timedelta(hours=6))

# স্ট্র্যাটেজি প্যারামিটার
ZIGZAG_CONSECUTIVE_LOSS_THRESHOLD = int(os.getenv("ZIGZAG_LOSS_THRESHOLD", "1"))
STRICT_AI_LOSS_THRESHOLD = int(os.getenv("STRICT_AI_LOSS_THRESHOLD", "3"))
ZIGZAG_MIN_SWITCHES = int(os.getenv("ZIGZAG_MIN_SWITCHES", "4"))
DRAGON_MIN_STREAK = int(os.getenv("DRAGON_MIN_STREAK", "3"))
SMALL_FLOW_MODE = os.getenv("SMALL_FLOW_MODE", "true").lower() in ("1", "true", "yes", "on")
MAX_CONSECUTIVE_LOSSES = int(os.getenv("MAX_CONSECUTIVE_LOSSES", "4"))
MAX_CONSECUTIVE_SKIPS = int(os.getenv("MAX_CONSECUTIVE_SKIPS", "2"))

BUTTON_SLOT_1 = "১ সিগনাল টাইম ফরওয়ার্ড মেসেজ"
BUTTON_SLOT_2 = "২ সিগনাল টাইম ফরওয়ার্ড মেসেজ"
BUTTON_SLOT_3 = "৩ সিগনাল টাইম ফরওয়ার্ড মেসেজ"
BUTTON_GUIDE_VIDEO = "🎬 সিগন্যাল গাইড ভিডিও আপলোড"
BUTTON_ADD_CHANNEL = "➕ চ্যানেল এড করুন"
BUTTON_SETTINGS = "⚙️ সেটিং"

SLOT_BUTTONS = {
    BUTTON_SLOT_1: "slot_1",
    BUTTON_SLOT_2: "slot_2",
    BUTTON_SLOT_3: "slot_3",
}

STATIC_MENU_BUTTONS = {
    "🟢 সিগন্যাল চালু করুন",
    "🔴 সিগন্যাল বন্ধ করুন",
    BUTTON_SLOT_1,
    BUTTON_SLOT_2,
    BUTTON_SLOT_3,
    BUTTON_GUIDE_VIDEO,
    BUTTON_ADD_CHANNEL,
    BUTTON_SETTINGS,
    "📊 বট স্ট্যাটাস",
    "📢 এডমিন চ্যানেল",
    "🏆 উইন স্টিকার যোগ করুন",
    "❌ লস স্টিকার যোগ করুন",
    "💰 জ্যাকপট স্টিকার যোগ করুন",
    "🟢 সিগন্যাল শুরুর স্টিকার",
    "🔴 সিগন্যাল শেষ স্টিকার",
}

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# =========================================================================
# RUNTIME API SETTINGS (ENV + BOT SETTINGS PERSISTENCE)
# =========================================================================

runtime_settings = {
    "bot_token": DEFAULT_TOKEN,
    "signal_api": DEFAULT_API_URL,
    "gemini_api_key": DEFAULT_GEMINI_API_KEY,
}

genai_client: Optional[genai.Client] = None


def refresh_genai_client():
    global genai_client
    key = (runtime_settings.get("gemini_api_key") or "").strip()
    if key:
        try:
            genai_client = genai.Client(api_key=key)
        except Exception as e:
            logger.error("Failed to initialize Gemini client: %s", e)
            genai_client = None
    else:
        genai_client = None


def save_runtime_settings():
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(runtime_settings, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("Failed to save settings file: %s", e)


def load_runtime_settings():
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("signal_api"):
                runtime_settings["signal_api"] = data["signal_api"]
            if data.get("gemini_api_key"):
                runtime_settings["gemini_api_key"] = data["gemini_api_key"]
            if data.get("bot_token") and not runtime_settings["bot_token"]:
                runtime_settings["bot_token"] = data["bot_token"]
        except Exception as e:
            logger.error("Failed to load settings file: %s", e)
    refresh_genai_client()


load_runtime_settings()


def _mask_secret(val: str) -> str:
    val = (val or "").strip()
    if not val:
        return "সেট করা নেই ❌"
    if len(val) <= 10:
        return "****"
    return f"{val[:6]}...{val[-4:]}"


def build_settings_view() -> Tuple[str, InlineKeyboardMarkup]:
    sig_api = runtime_settings.get("signal_api") or "সেট করা নেই"
    gem_key_masked = _mask_secret(runtime_settings.get("gemini_api_key", ""))
    token_masked = _mask_secret(runtime_settings.get("bot_token", ""))

    text = (
        "⚙️ <b>বট API সেটিংস</b>\n\n"
        f"🤖 <b>Bot Token:</b> <code>{token_masked}</code>\n"
        f"📡 <b>সিগন্যাল API:</b> <code>{sig_api}</code>\n"
        f"🧠 <b>Google Gemini API Key:</b> <code>{gem_key_masked}</code>\n\n"
        "নিচের বাটন থেকে যেকোনো API কী বা লিংক পরিবর্তন/যুক্ত করতে পারবেন:"
    )
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "📡 সিগন্যাল API সেট/পরিবর্তন করুন",
                    callback_data="set_api:signal",
                )
            ],
            [
                InlineKeyboardButton(
                    "🧠 Google Gemini API Key সেট করুন",
                    callback_data="set_api:gemini",
                )
            ],
            [
                InlineKeyboardButton(
                    "🔄 ডিফল্ট Env ভ্যালু রিসেট করুন",
                    callback_data="set_api:reset",
                )
            ],
        ]
    )
    return text, markup


# =========================================================================
# GLOBAL STATE
# =========================================================================

authorized_users = set()

TARGET_CHANNEL_IDS: List[Union[int, str]] = []
channel_metadata: Dict[str, dict] = {}

win_stickers_pool: List[str] = []
loss_stickers_pool: List[str] = []
jackpot_stickers_pool: List[str] = []
start_stickers_pool: List[str] = []
end_stickers_pool: List[str] = []

is_signal_active = False
small_flow_enabled = SMALL_FLOW_MODE

win_count = 0
loss_count = 0
jackpot_count = 0
total_signals = 0
admin_chat_id: Optional[int] = None

last_signal_prediction: Optional[str] = None
last_signal_number: Optional[int] = None
last_analyzed_issue: Optional[str] = None

strict_ai_recovery_active = False
consecutive_skips = 0

outcome_history: List[dict] = []

saved_time_messages: Dict[str, Optional[dict]] = {
    "slot_1": None,
    "slot_2": None,
    "slot_3": None,
}

signal_guide_video_file_id: Optional[str] = None
signal_guide_video_url: str = os.getenv("SIGNAL_GUIDE_VIDEO_URL", "")


# =========================================================================
# DYNAMIC CHANNEL PERSISTENCE HELPERS
# =========================================================================


def _normalize_channel_key(target: Union[int, str]) -> str:
    return str(target).strip().lower()


def save_channels_to_disk():
    try:
        payload = {
            "channels": [
                channel_metadata[_normalize_channel_key(cid)]
                for cid in TARGET_CHANNEL_IDS
                if _normalize_channel_key(cid) in channel_metadata
            ]
        }
        with open(CHANNELS_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("Failed to save channels file: %s", e)


def load_channels_from_disk():
    global TARGET_CHANNEL_IDS, channel_metadata

    TARGET_CHANNEL_IDS = []
    channel_metadata = {}

    if os.path.exists(CHANNELS_FILE):
        try:
            with open(CHANNELS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for item in data.get("channels", []):
                cid = item.get("id")
                if cid is None:
                    continue
                if isinstance(cid, str) and cid.lstrip("-").isdigit():
                    cid = int(cid)
                key = _normalize_channel_key(cid)
                if key not in channel_metadata:
                    TARGET_CHANNEL_IDS.append(cid)
                    channel_metadata[key] = {
                        "id": cid,
                        "username": item.get("username", ""),
                        "title": item.get("title", str(cid)),
                        "register_url": item.get("register_url", ""),
                        "video_url": item.get("video_url", ""),
                        "video_file_id": item.get("video_file_id", ""),
                    }
            logger.info("Loaded %d channels from %s", len(TARGET_CHANNEL_IDS), CHANNELS_FILE)
            return
        except Exception as e:
            logger.error("Failed to load channels file: %s", e)

    for default_cid in list(dict.fromkeys([PRIMARY_CHANNEL_ID, SECONDARY_CHANNEL_ID])):
        if default_cid:
            key = _normalize_channel_key(default_cid)
            TARGET_CHANNEL_IDS.append(default_cid)
            channel_metadata[key] = {
                "id": default_cid,
                "username": "",
                "title": f"Channel {default_cid}",
                "register_url": "",
                "video_url": "",
                "video_file_id": "",
            }
    save_channels_to_disk()


def add_or_update_channel(
    chat_target: Union[int, str],
    username: str = "",
    title: str = "",
) -> bool:
    key = _normalize_channel_key(chat_target)
    is_new = key not in channel_metadata
    existing = channel_metadata.get(key, {})
    if is_new:
        TARGET_CHANNEL_IDS.append(chat_target)

    channel_metadata[key] = {
        "id": chat_target,
        "username": username or existing.get("username", ""),
        "title": title or username or existing.get("title") or str(chat_target),
        "register_url": existing.get("register_url", ""),
        "video_url": existing.get("video_url", ""),
        "video_file_id": existing.get("video_file_id", ""),
    }
    save_channels_to_disk()
    return is_new


def remove_channel_by_key(key: str) -> Optional[dict]:
    norm_key = _normalize_channel_key(key)
    removed = channel_metadata.pop(norm_key, None)
    if removed is not None:
        TARGET_CHANNEL_IDS[:] = [
            cid for cid in TARGET_CHANNEL_IDS if _normalize_channel_key(cid) != norm_key
        ]
        save_channels_to_disk()
    return removed


def get_channel_register_url(cid: Union[int, str]) -> str:
    meta = channel_metadata.get(_normalize_channel_key(cid), {})
    custom_reg = (meta.get("register_url") or "").strip()
    if custom_reg.startswith(("http://", "https://", "tg://")):
        return custom_reg
    return REGISTER_URL


def get_channel_video_url(cid: Union[int, str]) -> str:
    meta = channel_metadata.get(_normalize_channel_key(cid), {})
    custom_vid = (meta.get("video_url") or "").strip()
    if custom_vid.startswith(("http://", "https://", "tg://")):
        return custom_vid
    return get_guide_video_link()


def parse_channel_input(raw_text: str) -> Tuple[Optional[int], Optional[str]]:
    text = (raw_text or "").strip()
    parsed_id: Optional[int] = None
    parsed_username: Optional[str] = None

    id_match = re.search(r"(?<!\d)(-100\d{5,}|-\d{5,})(?!\d)", text)
    if id_match:
        try:
            parsed_id = int(id_match.group(1))
        except ValueError:
            parsed_id = None

    url_match = re.search(r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})", text, re.IGNORECASE)
    if url_match:
        uname = url_match.group(1)
        if not uname.startswith("+"):
            parsed_username = f"@{uname}"
    else:
        at_match = re.search(r"@([A-Za-z0-9_]{4,})", text)
        if at_match:
            parsed_username = f"@{at_match.group(1)}"
        elif parsed_id is None and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,}", text):
            parsed_username = f"@{text}"

    return parsed_id, parsed_username


def build_channel_manager_view() -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    if not TARGET_CHANNEL_IDS:
        body = (
            "📡 <b>বর্তমানে কোনো চ্যানেল যুক্ত নেই!</b>\n\n"
            "যে চ্যানেলে সিগন্যাল ও মেসেজ পোস্ট করতে চান, তার <b>চ্যানেল আইডি</b> "
            "(যেমন: <code>-1001234567890</code>) অথবা <b>চ্যানেল ইউজারনেম</b> "
            "(যেমন: <code>@yourchannel</code>) পাঠান।"
        )
        return body, None

    lines = ["📡 <b>বর্তমান পোস্ট চ্যানেল তালিকা:</b>\n"]
    buttons = []
    for idx, cid in enumerate(TARGET_CHANNEL_IDS, start=1):
        key = _normalize_channel_key(cid)
        meta = channel_metadata.get(key, {"id": cid, "username": "", "title": str(cid)})
        title = meta.get("title") or str(cid)
        uname = meta.get("username") or ""
        uname_part = f" | {uname}" if uname else ""
        reg_status = "✅" if meta.get("register_url") else "⚙️ ডিফল্ট"
        vid_status = "✅" if (meta.get("video_url") or meta.get("video_file_id")) else "⚙️ ডিফল্ট"

        lines.append(
            f"{idx}. <b>{title}</b>\n"
            f"   🆔 <code>{cid}</code>{uname_part}\n"
            f"   🔗 রেজিস্টার: {reg_status} | 🎬 ভিডিও: {vid_status}"
        )
        buttons.append(
            [
                InlineKeyboardButton(
                    f"⚙️ সেটিংস: {title[:18]}",
                    callback_data=f"cfg_channel:{key}",
                ),
                InlineKeyboardButton(
                    "❌ রিমুভ",
                    callback_data=f"remove_channel:{key}",
                ),
            ]
        )

    lines.append(
        "\n➕ <b>নতুন চ্যানেল এড করতে:</b>\n"
        "চ্যানেল আইডি (যেমন: <code>-1001234567890</code>) অথবা "
        "চ্যানেল ইউজারনেম (যেমন: <code>@yourchannel</code> বা <code>https://t.me/yourchannel</code>) পাঠান।"
    )
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


def build_channel_settings_view(key: str) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    meta = channel_metadata.get(_normalize_channel_key(key))
    if not meta:
        return "⚠️ চ্যানেলটি পাওয়া যায়নি।", None

    title = meta.get("title") or str(meta.get("id"))
    cid = meta.get("id")
    uname = meta.get("username") or "নেই"
    reg_url = meta.get("register_url") or "ডিফল্ট লিংক ব্যবহার হচ্ছে"
    vid_url = meta.get("video_url") or (
        "ভিডিও ফাইল আপলোড করা আছে" if meta.get("video_file_id") else "ডিফল্ট ভিডিও ব্যবহার হচ্ছে"
    )

    text = (
        f"⚙️ <b>চ্যানেল সেটিংস: {title}</b>\n\n"
        f"🆔 আইডি: <code>{cid}</code>\n"
        f"👤 ইউজারনেম: {uname}\n"
        f"🔗 রেজিস্ট্রেশন লিংক: <code>{reg_url}</code>\n"
        f"🎬 সিগন্যাল ভিডিও: <code>{vid_url}</code>\n\n"
        "নিচের বাটন থেকে এই চ্যানেলের জন্য আলাদা লিংক বা ভিডিও সেট করুন:"
    )
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🔗 রেজিস্ট্রেশন লিংক সেট করুন",
                    callback_data=f"set_ch_reg:{key}",
                )
            ],
            [
                InlineKeyboardButton(
                    "🎬 সিগন্যাল ভিডিও সেট করুন",
                    callback_data=f"set_ch_vid:{key}",
                )
            ],
            [
                InlineKeyboardButton(
                    "🔙 চ্যানেল তালিকায় ফিরুন",
                    callback_data="back_channels",
                )
            ],
        ]
    )
    return text, markup


load_channels_from_disk()


# =========================================================================
# CLOUD KEEP-ALIVE HEALTH SERVER
# =========================================================================


class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"AS Sultan9x Win go 1 minute Signal Bot is Running!")

    def log_message(self, format, *args):
        pass


def start_health_server():
    port = int(os.getenv("PORT", "8080"))
    try:
        server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
        logger.info("Health server running on port %s", port)
        server.serve_forever()
    except Exception as e:
        logger.warning("Health server skipped: %s", e)


# =========================================================================
# MULTI-CHANNEL BROADCAST HELPER
# =========================================================================


async def broadcast_message(
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    parse_mode: str = "HTML",
    disable_web_page_preview: bool = True,
):
    for cid in TARGET_CHANNEL_IDS:
        try:
            await context.bot.send_message(
                chat_id=cid,
                text=text,
                parse_mode=parse_mode,
                disable_web_page_preview=disable_web_page_preview,
            )
        except Exception as e:
            logger.error("Text broadcast error on channel %s: %s", cid, e)


async def broadcast_sticker(context: ContextTypes.DEFAULT_TYPE, sticker_id: str):
    if not sticker_id:
        return
    for cid in TARGET_CHANNEL_IDS:
        try:
            await context.bot.send_sticker(chat_id=cid, sticker=sticker_id)
        except Exception as e:
            logger.error("Sticker broadcast error on channel %s: %s", cid, e)


async def broadcast_saved_entry(context: ContextTypes.DEFAULT_TYPE, entry: dict):
    if not entry:
        return
    text = entry.get("text") or ""
    photo_id = entry.get("photo_id")

    for cid in TARGET_CHANNEL_IDS:
        try:
            if photo_id:
                await context.bot.send_photo(
                    chat_id=cid,
                    photo=photo_id,
                    caption=text if text else None,
                )
            elif text:
                await context.bot.send_message(
                    chat_id=cid,
                    text=text,
                    disable_web_page_preview=True,
                )
        except Exception as e:
            logger.error("Saved message broadcast error on channel %s: %s", cid, e)


def get_guide_video_link() -> str:
    url = (signal_guide_video_url or "").strip()
    if url.startswith(("http://", "https://", "tg://")):
        return url
    return SUPPORT_URL


def build_signal_message(
    short_period: str,
    prediction: str,
    pred_number: int,
    register_url: Optional[str] = None,
    video_link: Optional[str] = None,
) -> str:
    reg_url = register_url or REGISTER_URL
    vid_url = video_link or get_guide_video_link()
    return (
        "<b>🎯 Win go 1 minute</b>\n\n"
        f"<b>⏱️ Period: {short_period}</b>\n\n"
        f"<b>🔮 Pred: {prediction}</b>\n\n"
        f"<b>🎁 Shot: ({pred_number})</b>\n\n"
        f'<b>👉 <a href="{reg_url}">Register</a> |    💬 <a href="{SUPPORT_URL}">Support</a></b>\n\n'
        f'<b><a href="{vid_url}">কিভাবে সিগন্যাল নিবেন দেখুন</a></b>'
    )


# =========================================================================
# BANGLADESH TIME EXTRACTION & POST-SESSION SEQUENCE
# =========================================================================

BN_DIGIT_MAP = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def normalize_digits_and_text(raw: str) -> str:
    if not raw:
        return ""
    text = raw.translate(BN_DIGIT_MAP)
    text = re.sub(r" (সকাল|ভোর) ", " AM ", text, flags=re.IGNORECASE)
    text = re.sub(r" (দুপুর|বিকাল|সন্ধ্যা|রাত) ", " PM ", text, flags=re.IGNORECASE)
    return text


def extract_bd_target_datetime(raw_text: str) -> Tuple[Optional[datetime], Optional[str]]:
    cleaned = normalize_digits_and_text(raw_text)
    now_bd = datetime.now(BD_TZ)

    pattern_hm = re.compile(
        r"(?<!\d)([01]?\d|2[0-3])[:\.]([0-5]\d)\s*(AM|PM|am|pm|a\.m\.|p\.m\.)?(?!\d)"
    )
    matches = list(pattern_hm.finditer(cleaned))

    hour: Optional[int] = None
    minute: Optional[int] = None
    ampm: Optional[str] = None

    if matches:
        m = matches[0]
        hour = int(m.group(1))
        minute = int(m.group(2))
        if m.group(3):
            ampm = m.group(3).replace(".", "").upper()
    else:
        pattern_h = re.compile(
            r"(?<!\d)([01]?\d|2[0-3])\s*(AM|PM|am|pm|a\.m\.|p\.m\.)(?!\d)"
        )
        m_h = pattern_h.search(cleaned)
        if m_h:
            hour = int(m_h.group(1))
            minute = 0
            ampm = m_h.group(2).replace(".", "").upper()

    if hour is None or minute is None:
        return None, None

    if ampm == "PM" and hour < 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None, None

    target_dt = now_bd.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target_dt <= now_bd:
        target_dt += timedelta(days=1)

    formatted_bd = target_dt.strftime("%I:%M %p (%H:%M) BDT")
    return target_dt, formatted_bd


def get_effective_next_dt(entry: dict, now_bd: datetime) -> Optional[datetime]:
    target_dt = entry.get("target_dt")
    if isinstance(target_dt, datetime):
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=BD_TZ)
        if target_dt > now_bd:
            return target_dt
        return target_dt + timedelta(days=1)

    raw_text = (entry.get("text") or "").strip()
    if raw_text:
        parsed_dt, _ = extract_bd_target_datetime(raw_text)
        return parsed_dt

    return None


async def activate_signal_session(
    context: ContextTypes.DEFAULT_TYPE, source_label: str = "Manual"
):
    global is_signal_active, win_count, loss_count, jackpot_count, total_signals
    global last_analyzed_issue, last_signal_prediction, last_signal_number
    global strict_ai_recovery_active, outcome_history, consecutive_skips

    is_signal_active = True
    win_count = 0
    loss_count = 0
    jackpot_count = 0
    total_signals = 0
    last_analyzed_issue = None
    last_signal_prediction = None
    last_signal_number = None
    strict_ai_recovery_active = False
    consecutive_skips = 0
    outcome_history.clear()

    if start_stickers_pool:
        await broadcast_sticker(context, start_stickers_pool[0])

    logger.info("Signal session activated [%s].", source_label)
    if admin_chat_id:
        try:
            await context.bot.send_message(
                chat_id=admin_chat_id,
                text=f"🚀 <b>সিগন্যাল সেশন চালু হয়েছে ({source_label})!</b>",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.error("Admin start notify error: %s", e)


async def send_session_registration_message(context: ContextTypes.DEFAULT_TYPE):
    for cid in TARGET_CHANNEL_IDS:
        reg_url = get_channel_register_url(cid)
        reg_channel_msg = (
            "💎 <b>Win go 1 minute SESSION COMPLETED SUCCESSFULLY</b> 🚀\n\n"
            "📌 <b>অফিসিয়াল রেজিস্ট্রেশন লিংক:</b> \n"
            f"🔗 {reg_url}\n\n"
            "🎯 <b>কন্টাক্ট এডমিন:</b>\n"
            "👉 <b>@Sultan_9x</b>"
        )
        try:
            await context.bot.send_message(
                chat_id=cid,
                text=reg_channel_msg,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except Exception as e:
            logger.error("Session registration broadcast error on %s: %s", cid, e)
    logger.info("Sent per-channel session registration message before next signal time post.")


async def handle_post_session_sequence(context: ContextTypes.DEFAULT_TYPE):
    await send_session_registration_message(context)

    now_bd = datetime.now(BD_TZ)
    candidates: List[Tuple[datetime, str, dict]] = []

    for slot_key in ["slot_1", "slot_2", "slot_3"]:
        entry = saved_time_messages.get(slot_key)
        if not entry:
            continue
        effective_dt = get_effective_next_dt(entry, now_bd)
        if effective_dt is not None:
            candidates.append((effective_dt, slot_key, entry))

    if candidates:
        candidates.sort(key=lambda item: item[0])
        chosen_dt, chosen_slot_key, chosen_entry = candidates[0]
        await broadcast_saved_entry(context, chosen_entry)
        chosen_entry["target_dt"] = chosen_dt
        chosen_entry["auto_started"] = False
        chosen_entry["posted_after_end"] = True
        logger.info(
            "Posted nearest upcoming slot [%s] scheduled for %s after registration message.",
            chosen_slot_key,
            chosen_dt.strftime("%Y-%m-%d %H:%M BDT"),
        )
        if admin_chat_id:
            try:
                await context.bot.send_message(
                    chat_id=admin_chat_id,
                    text=(
                        "✅ <b>রেজিস্ট্রেশন মেসেজের পর কাছের পরবর্তী সিগন্যাল টাইম পোস্ট করা হয়েছে!</b>\n"
                        f"🕒 পরবর্তী সময়: <b>{chosen_dt.strftime('%I:%M %p BDT')}</b>"
                    ),
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.error("Admin nearest slot notify error: %s", e)


# =========================================================================
# QUANTITATIVE ENSEMBLE + GEMINI AI ENGINE
# =========================================================================


def get_consecutive_losses() -> int:
    streak = 0
    for item in reversed(outcome_history):
        if not item["is_win"]:
            streak += 1
        else:
            break
    return streak


def build_number_stats(data_list: List[dict]) -> dict:
    counts = {str(i): 0 for i in range(10)}
    last_seen_ago = {str(i): None for i in range(10)}

    numbers: List[int] = []
    for item in (data_list or [])[:25]:
        try:
            n = int(item.get("number"))
            if 0 <= n <= 9:
                numbers.append(n)
        except (ValueError, TypeError):
            continue

    for idx, n in enumerate(numbers):
        key = str(n)
        counts[key] += 1
        if last_seen_ago[key] is None:
            last_seen_ago[key] = idx

    return {
        "recent_numbers": numbers,
        "frequency_0_to_9": counts,
        "rounds_since_last_seen": last_seen_ago,
    }


def pick_sure_shot_number(
    prediction: str,
    numbers_newest_first: List[int],
    strict_ai_mode: bool = False,
) -> int:
    valid_nums = [0, 1, 2, 3, 4] if prediction == "SMALL" else [5, 6, 7, 8, 9]
    freq = {n: 0 for n in valid_nums}
    for num in numbers_newest_first[:20]:
        if num in freq:
            freq[num] += 1

    if strict_ai_mode:
        max_count = max(freq.values())
        candidates = [n for n, c in freq.items() if c == max_count]
    else:
        min_count = min(freq.values())
        candidates = [n for n, c in freq.items() if c == min_count]

    return random.choice(candidates) if candidates else random.choice(valid_nums)


def detect_market_regime(sizes: List[str]) -> dict:
    if not sizes:
        return {
            "regime": "Unknown",
            "trend_direction": "SMALL" if small_flow_enabled else "BIG",
            "dragon_streak": 0,
            "zigzag_switches": 0,
            "latest_size": None,
        }

    dragon_streak = 1
    for i in range(len(sizes) - 1):
        if sizes[i] == sizes[i + 1]:
            dragon_streak += 1
        else:
            break

    zigzag_sample = sizes[:8]
    switches = 0
    for i in range(len(zigzag_sample) - 1):
        if zigzag_sample[i] != zigzag_sample[i + 1]:
            switches += 1

    recent_6 = sizes[:6]
    big_c = recent_6.count("BIG")
    small_c = recent_6.count("SMALL")
    if big_c > small_c:
        trend_dir = "BIG"
    elif small_c > big_c:
        trend_dir = "SMALL"
    else:
        trend_dir = sizes[0]

    if dragon_streak >= DRAGON_MIN_STREAK:
        regime = f"Trend-Dragon ({sizes[0]} x{dragon_streak})"
    elif switches >= ZIGZAG_MIN_SWITCHES:
        regime = f"Zig-Zag (Switches: {switches}/7)"
    else:
        regime = f"Trend-Follow ({trend_dir})"

    return {
        "regime": regime,
        "trend_direction": trend_dir,
        "dragon_streak": dragon_streak,
        "zigzag_switches": switches,
        "latest_size": sizes[0],
    }


def _markov_transition_scores(sizes_newest_first: List[str]) -> Tuple[float, float, str]:
    chrono = list(reversed(sizes_newest_first))
    if len(chrono) < 4:
        return 0.0, 0.0, "Insufficient"

    big_score = 0.0
    small_score = 0.0
    notes = []

    last1 = chrono[-1]
    c1_big = c1_small = 0
    for i in range(len(chrono) - 1):
        if chrono[i] == last1:
            if chrono[i + 1] == "BIG":
                c1_big += 1
            else:
                c1_small += 1
    tot1 = c1_big + c1_small
    if tot1 >= 3:
        p_big = c1_big / tot1
        p_small = c1_small / tot1
        big_score += (p_big - 0.5) * 2.2
        small_score += (p_small - 0.5) * 2.2
        notes.append(f"M1({last1}->B:{c1_big}/S:{c1_small})")

    last2 = (chrono[-2], chrono[-1])
    c2_big = c2_small = 0
    for i in range(len(chrono) - 2):
        if (chrono[i], chrono[i + 1]) == last2:
            if chrono[i + 2] == "BIG":
                c2_big += 1
            else:
                c2_small += 1
    tot2 = c2_big + c2_small
    if tot2 >= 2:
        p2_big = c2_big / tot2
        p2_small = c2_small / tot2
        big_score += (p2_big - 0.5) * 2.8
        small_score += (p2_small - 0.5) * 2.8
        notes.append(f"M2({last2[0][0]}{last2[1][0]}->B:{c2_big}/S:{c2_small})")

    return big_score, small_score, " ".join(notes) if notes else "Neutral"


def _block_pattern_score(sizes_newest_first: List[str]) -> Tuple[float, float, str]:
    if len(sizes_newest_first) < 4:
        return 0.0, 0.0, ""

    s0, s1, s2, s3 = sizes_newest_first[0], sizes_newest_first[1], sizes_newest_first[2], sizes_newest_first[3]

    if s0 == s1 and s2 == s3 and s0 != s2:
        if s0 == "BIG":
            return 0.0, 1.5, "Double-Block(BB->Switch SMALL)"
        return 1.5, 0.0, "Double-Block(SS->Switch BIG)"

    if s0 != s1 and s1 == s2 and (len(sizes_newest_first) >= 5 and s3 == sizes_newest_first[4]):
        if s0 == "BIG":
            return 1.3, 0.0, "Double-Block-Continue(BIG)"
        return 0.0, 1.3, "Double-Block-Continue(SMALL)"

    return 0.0, 0.0, ""


def analyze_market_ensemble(
    numbers: List[int],
    sizes: List[str],
    regime_info: dict,
) -> Tuple[str, float, dict]:
    score_big = 0.0
    score_small = 0.0
    reasons = []

    latest_size = sizes[0]
    opposite_size = "SMALL" if latest_size == "BIG" else "BIG"

    m_big, m_small, m_note = _markov_transition_scores(sizes)
    score_big += max(m_big, 0.0)
    score_small += max(m_small, 0.0)
    if m_note not in ("Insufficient", "Neutral"):
        reasons.append(m_note)

    streak = regime_info.get("dragon_streak", 1)
    if 2 <= streak <= 4:
        if latest_size == "BIG":
            score_big += 1.4
        else:
            score_small += 1.4
        reasons.append(f"Trend({latest_size}x{streak})")
    elif streak >= 5:
        if latest_size == "BIG":
            score_small += 1.3
        else:
            score_big += 1.3
        reasons.append(f"Exhaustion({latest_size}x{streak})")

    switches = regime_info.get("zigzag_switches", 0)
    if switches >= 5:
        if opposite_size == "BIG":
            score_big += 1.6
        else:
            score_small += 1.6
        reasons.append(f"ZigZag({switches}/7)")

    b_big, b_small, b_note = _block_pattern_score(sizes)
    score_big += b_big
    score_small += b_small
    if b_note:
        reasons.append(b_note)

    w_big = w_small = 0.0
    for idx, num in enumerate(numbers[:10]):
        weight = 1.0 / (1.0 + idx * 0.25)
        strength = abs(num - 4.5) / 4.5
        if num >= 5:
            w_big += weight * (0.6 + 0.4 * strength)
        else:
            w_small += weight * (0.6 + 0.4 * strength)

    if w_big > w_small * 1.15:
        score_big += 0.9
        reasons.append("DigitMomentum(BIG)")
    elif w_small > w_big * 1.15:
        score_small += 0.9
        reasons.append("DigitMomentum(SMALL)")

    recent_20 = sizes[:20]
    if len(recent_20) >= 15:
        b_ratio = recent_20.count("BIG") / len(recent_20)
        if b_ratio >= 0.70:
            score_small += 1.0
            reasons.append("MeanRev(SMALL)")
        elif b_ratio <= 0.30:
            score_big += 1.0
            reasons.append("MeanRev(BIG)")

    total = score_big + score_small
    if total <= 0:
        pred = "SMALL" if small_flow_enabled else latest_size
        return pred, 0.10, {"score_big": 0.0, "score_small": 0.0, "reasons": ["Fallback"]}

    if score_big > score_small:
        pred = "BIG"
    elif score_small > score_big:
        pred = "SMALL"
    else:
        pred = "SMALL" if small_flow_enabled else latest_size

    confidence = abs(score_big - score_small) / total
    details = {
        "score_big": round(score_big, 2),
        "score_small": round(score_small, 2),
        "confidence": round(confidence, 2),
        "reasons": reasons,
    }
    return pred, confidence, details


def call_gemini_model_strict(
    model_name: str,
    prompt: str,
    numbers: List[int],
    regime_info: dict,
) -> Optional[Tuple[str, int, str]]:
    if not genai_client:
        return None

    try:
        response = genai_client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.05,
                response_mime_type="application/json",
            ),
        )
        raw_text = (response.text or "").strip()
        if not raw_text:
            return None

        parsed = json.loads(raw_text)
        prediction = str(parsed.get("prediction", "")).upper().strip()
        if prediction not in ("BIG", "SMALL"):
            return None

        valid_pool = [5, 6, 7, 8, 9] if prediction == "BIG" else [0, 1, 2, 3, 4]
        try:
            pred_number = int(parsed.get("number"))
            if pred_number not in valid_pool:
                pred_number = pick_sure_shot_number(
                    prediction, numbers, strict_ai_mode=True
                )
        except (ValueError, TypeError):
            pred_number = pick_sure_shot_number(
                prediction, numbers, strict_ai_mode=True
            )

        return prediction, pred_number, f"Gemini AI [{model_name}] ({regime_info['regime']})"
    except Exception as e:
        logger.warning("Gemini model [%s] error: %s", model_name, e)
        return None


def strict_gemini_sure_shot_analysis(
    data_list: List[dict],
    numbers: List[int],
    sizes: List[str],
    regime_info: dict,
    consecutive_losses: int,
    ensemble_pred: str,
    ensemble_conf: float,
    ensemble_details: dict,
) -> Tuple[str, int, str]:
    if not genai_client:
        shot = pick_sure_shot_number(ensemble_pred, numbers, strict_ai_mode=True)
        return ensemble_pred, shot, f"Ensemble Confirm ({ensemble_conf:.0%})"

    recent_rounds = []
    for item in (data_list or [])[:30]:
        try:
            num = int(item.get("number", 0))
            recent_rounds.append(
                {
                    "issue": str(item.get("issueNumber", "")),
                    "number": num,
                    "size": "BIG" if num >= 5 else "SMALL",
                }
            )
        except (ValueError, TypeError):
            continue

    number_stats = build_number_stats(data_list)
    recent_outcomes = outcome_history[-10:]

    prompt = (
        "You are a disciplined quantitative analyst for 1-Minute WinGo (0-4 SMALL, 5-9 BIG). "
        f"Current loss streak: {consecutive_losses}. Quantitative ensemble suggests {ensemble_pred} "
        f"(confidence {ensemble_conf:.2f}, signals: {json.dumps(ensemble_details)}). "
        "Independently verify Markov transitions, streak exhaustion, zig-zag alternation, block patterns, and digit distribution.\n"
        f"Market Regime: {json.dumps(regime_info)}\n"
        f"Recent rounds (newest first): {json.dumps(recent_rounds)}\n"
        f"Digit stats (0-9): {json.dumps(number_stats)}\n"
        f"Recent session outcomes: {json.dumps(recent_outcomes)}\n"
        "Return ONLY valid JSON with exact keys:\n"
        '- "prediction": "BIG" or "SMALL"\n'
        '- "number": integer 0-9 (strictly 5-9 if BIG, or 0-4 if SMALL)'
    )

    model_chain = [PRIMARY_GEMINI_MODEL] + [
        m for m in BACKUP_GEMINI_MODELS if m != PRIMARY_GEMINI_MODEL
    ]
    for model_id in model_chain:
        result = call_gemini_model_strict(model_id, prompt, numbers, regime_info)
        if result is not None:
            return result

    shot = pick_sure_shot_number(ensemble_pred, numbers, strict_ai_mode=True)
    return ensemble_pred, shot, f"Ensemble Fallback ({ensemble_conf:.0%})"


def generate_next_signal(
    data_list: List[dict],
    latest_actual_result: Optional[str],
) -> Tuple[Optional[str], Optional[int], str]:
    global strict_ai_recovery_active, consecutive_skips

    numbers: List[int] = []
    sizes: List[str] = []
    for item in (data_list or [])[:30]:
        try:
            n = int(item.get("number"))
            if 0 <= n <= 9:
                numbers.append(n)
                sizes.append("BIG" if n >= 5 else "SMALL")
        except (ValueError, TypeError):
            continue

    if not sizes:
        pred = "SMALL" if small_flow_enabled else random.choice(["BIG", "SMALL"])
        return pred, pick_sure_shot_number(pred, numbers, strict_ai_mode=False), "Default"

    regime_info = detect_market_regime(sizes)
    consecutive_losses = get_consecutive_losses()

    ensemble_pred, ensemble_conf, ensemble_details = analyze_market_ensemble(
        numbers, sizes, regime_info
    )

    if consecutive_losses == 0:
        strict_ai_recovery_active = False
        if ensemble_conf < 0.12 and consecutive_skips < MAX_CONSECUTIVE_SKIPS:
            consecutive_skips += 1
            return None, None, f"Skip Low-Confidence ({ensemble_conf:.2f})"

        consecutive_skips = 0
        shot = pick_sure_shot_number(ensemble_pred, numbers, strict_ai_mode=False)
        return (
            ensemble_pred,
            shot,
            f"Adaptive Ensemble ({ensemble_conf:.0%}: {', '.join(ensemble_details['reasons'][:2])})",
        )

    strict_ai_recovery_active = True
    ai_pred, ai_shot, ai_label = strict_gemini_sure_shot_analysis(
        data_list,
        numbers,
        sizes,
        regime_info,
        consecutive_losses,
        ensemble_pred,
        ensemble_conf,
        ensemble_details,
    )

    if (
        consecutive_losses < 4
        and ai_pred != ensemble_pred
        and ensemble_conf < 0.25
        and consecutive_skips < MAX_CONSECUTIVE_SKIPS
    ):
        consecutive_skips += 1
        return (
            None,
            None,
            f"Skip Unconfirmed Recovery (AI:{ai_pred} vs Quant:{ensemble_pred}, Conf:{ensemble_conf:.2f})",
        )

    consecutive_skips = 0
    if ai_pred == ensemble_pred:
        return ai_pred, ai_shot, f"Dual-Confirm {ai_label} + Quant({ensemble_conf:.0%})"

    if ensemble_conf >= 0.35:
        shot = pick_sure_shot_number(ensemble_pred, numbers, strict_ai_mode=True)
        return ensemble_pred, shot, f"High-Conf Quant Override ({ensemble_conf:.0%})"

    return ai_pred, ai_shot, ai_label


# =========================================================================
# SCHEDULED BANGLADESH TIME MONITOR
# =========================================================================


async def scheduled_bd_time_monitor(context: ContextTypes.DEFAULT_TYPE):
    if is_signal_active:
        return

    now_bd = datetime.now(BD_TZ)
    for slot_key, entry in saved_time_messages.items():
        if not entry:
            continue
        target_dt = entry.get("target_dt")
        if target_dt and not entry.get("auto_started") and now_bd >= target_dt:
            entry["auto_started"] = True
            await activate_signal_session(
                context, source_label=f"Auto BD Time ({entry.get('bd_time_str')})"
            )
            break


# =========================================================================
# TELEGRAM BOT HANDLERS, SETTINGS, CHANNEL MANAGER, VIDEO & STICKER POOL
# =========================================================================


async def show_admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global admin_chat_id
    admin_chat_id = update.effective_chat.id

    flow_label = "🔻 SMALL ফ্লো: চালু" if small_flow_enabled else "⚖️ SMALL ফ্লো: বন্ধ"

    keyboard = [
        [KeyboardButton("🟢 সিগন্যাল চালু করুন"), KeyboardButton("🔴 সিগন্যাল বন্ধ করুন")],
        [KeyboardButton(BUTTON_SLOT_1)],
        [KeyboardButton(BUTTON_SLOT_2)],
        [KeyboardButton(BUTTON_SLOT_3)],
        [KeyboardButton(BUTTON_GUIDE_VIDEO), KeyboardButton(BUTTON_SETTINGS)],
        [KeyboardButton(BUTTON_ADD_CHANNEL), KeyboardButton("📢 এডমিন চ্যানেল")],
        [KeyboardButton(flow_label), KeyboardButton("📊 বট স্ট্যাটাস")],
        [KeyboardButton("🏆 উইন স্টিকার যোগ করুন"), KeyboardButton("❌ লস স্টিকার যোগ করুন")],
        [KeyboardButton("💰 জ্যাকপট স্টিকার যোগ করুন")],
        [KeyboardButton("🟢 সিগন্যাল শুরুর স্টিকার"), KeyboardButton("🔴 সিগন্যাল শেষ স্টিকার")],
    ]
    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

    welcome_text = (
        "🤖 <b>AS Sultan9x Win go 1 minute Bot</b> 🔥\n\n"
        "নিচের অপশন থেকে আপনার কমান্ড সিলেক্ট করুন।"
    )
    await update.message.reply_text(welcome_text, reply_markup=reply_markup, parse_mode="HTML")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    context.user_data.clear()

    if user_id in authorized_users:
        await show_admin_panel(update, context)
        return

    context.user_data["awaiting_password"] = True
    await update.message.reply_text("🔐 অনুগ্রহ করে বট ব্যবহারের জন্য পাসওয়ার্ড দিন:")


def _clear_input_modes(context: ContextTypes.DEFAULT_TYPE):
    context.user_data["sticker_mode"] = None
    context.user_data["awaiting_time_slot"] = None
    context.user_data["awaiting_guide_video"] = False
    context.user_data["awaiting_channel_add"] = False
    context.user_data["awaiting_channel_register"] = None
    context.user_data["awaiting_channel_video"] = None
    context.user_data["awaiting_api_setting"] = None


async def handle_settings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id = query.from_user.id
    if user_id not in authorized_users:
        await query.answer("⚠️ অনুমোদিত নয়!", show_alert=True)
        return

    data = query.data or ""
    _clear_input_modes(context)

    if data == "set_api:signal":
        context.user_data["awaiting_api_setting"] = "signal"
        await query.answer()
        await query.message.reply_text(
            "📡 <b>নতুন সিগন্যাল API লিংক পাঠান:</b>\n"
            "<i>(যেমন: https://draw.ar-lottery01.com/WinGo/WinGo_1M/GetHistoryIssuePage.json)</i>",
            parse_mode="HTML",
        )
        return

    if data == "set_api:gemini":
        context.user_data["awaiting_api_setting"] = "gemini"
        await query.answer()
        await query.message.reply_text(
            "🧠 <b>নতুন Google Gemini API Key পাঠান:</b>\n"
            "<i>(কী-টি বটের সেটিংসে সংরক্ষিত থাকবে এবং Gemini AI এনালাইসিসে ব্যবহৃত হবে)</i>",
            parse_mode="HTML",
        )
        return

    if data == "set_api:reset":
        runtime_settings["signal_api"] = DEFAULT_API_URL
        runtime_settings["gemini_api_key"] = DEFAULT_GEMINI_API_KEY
        save_runtime_settings()
        refresh_genai_client()
        await query.answer("ডিফল্ট Env সেটিংস রিস্টোর হয়েছে!")
        body, markup = build_settings_view()
        await query.edit_message_text(body, reply_markup=markup, parse_mode="HTML")


async def handle_channel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id = query.from_user.id
    if user_id not in authorized_users:
        await query.answer("⚠️ অনুমোদিত নয়!", show_alert=True)
        return

    data = query.data or ""

    if data == "back_channels":
        _clear_input_modes(context)
        context.user_data["awaiting_channel_add"] = True
        await query.answer()
        body, markup = build_channel_manager_view()
        await query.edit_message_text(body, reply_markup=markup, parse_mode="HTML")
        return

    if data.startswith("cfg_channel:"):
        key = data.split("cfg_channel:", 1)[1]
        _clear_input_modes(context)
        await query.answer()
        body, markup = build_channel_settings_view(key)
        await query.edit_message_text(body, reply_markup=markup, parse_mode="HTML")
        return

    if data.startswith("set_ch_reg:"):
        key = data.split("set_ch_reg:", 1)[1]
        _clear_input_modes(context)
        context.user_data["awaiting_channel_register"] = key
        meta = channel_metadata.get(_normalize_channel_key(key), {})
        title = meta.get("title") or key
        await query.answer()
        await query.message.reply_text(
            f"🔗 <b>{title}</b> চ্যানেলের জন্য নতুন <b>রেজিস্ট্রেশন লিংক</b> পাঠান:\n"
            "<i>(যেমন: https://dkwin0.com/#/register?invitationCode=...)</i>",
            parse_mode="HTML",
        )
        return

    if data.startswith("set_ch_vid:"):
        key = data.split("set_ch_vid:", 1)[1]
        _clear_input_modes(context)
        context.user_data["awaiting_channel_video"] = key
        meta = channel_metadata.get(_normalize_channel_key(key), {})
        title = meta.get("title") or key
        await query.answer()
        await query.message.reply_text(
            f"🎬 <b>{title}</b> চ্যানেলের জন্য <b>সিগন্যাল গাইড ভিডিওর লিংক</b> পাঠান অথবা ভিডিও ফাইল আপলোড করুন:\n"
            "<i>(ক্লিক করলে ভিডিও ওপেন হতে হলে https:// বা https://t.me/... লিংক দিন)</i>",
            parse_mode="HTML",
        )
        return

    if data.startswith("remove_channel:"):
        key = data.split("remove_channel:", 1)[1]
        removed = remove_channel_by_key(key)
        if removed:
            await query.answer(f"চ্যানেল রিমুভ হয়েছে: {removed.get('title')}", show_alert=False)
        else:
            await query.answer("চ্যানেল পাওয়া যায়নি!", show_alert=False)

        body, markup = build_channel_manager_view()
        try:
            await query.edit_message_text(body, reply_markup=markup, parse_mode="HTML")
        except Exception as e:
            logger.warning("Channel view update error: %s", e)


async def handle_sticker_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global win_stickers_pool, loss_stickers_pool, jackpot_stickers_pool, start_stickers_pool, end_stickers_pool

    user_id = update.effective_user.id
    if user_id not in authorized_users:
        await update.message.reply_text("⚠️ প্রথমে /start লিখে পাসওয়ার্ড দিয়ে লগইন করুন।")
        return

    sticker_mode = context.user_data.get("sticker_mode")
    if not sticker_mode:
        await update.message.reply_text(
            "ℹ️ স্টিকার পাঠানোর আগে কন্ট্রোল প্যানেল থেকে নির্দিষ্ট স্টিকার ক্যাটাগরি সিলেক্ট করুন।"
        )
        return

    file_id = update.message.sticker.file_id

    if sticker_mode == "win":
        win_stickers_pool.append(file_id)
        await update.message.reply_text(
            f"✨ উইন স্টিকার যোগ হয়েছে! (মোট কালেকশন: {len(win_stickers_pool)}টি)"
        )
    elif sticker_mode == "loss":
        loss_stickers_pool.append(file_id)
        await update.message.reply_text(
            f"⚠️ লস স্টিকার যোগ হয়েছে! (মোট কালেকশন: {len(loss_stickers_pool)}টি)"
        )
    elif sticker_mode == "jackpot":
        jackpot_stickers_pool.append(file_id)
        await update.message.reply_text(
            f"💰 জ্যাকপট স্টিকার যোগ হয়েছে! (মোট কালেকশন: {len(jackpot_stickers_pool)}টি)"
        )
    elif sticker_mode == "start":
        start_stickers_pool = [file_id]
        await update.message.reply_text("🚀 সিগন্যাল শুরুর স্টিকার সেট করা হয়েছে!")
        context.user_data["sticker_mode"] = None
    elif sticker_mode == "end":
        end_stickers_pool = [file_id]
        await update.message.reply_text("🏁 সিগন্যাল শেষ স্টিকার সেট করা হয়েছে!")
        context.user_data["sticker_mode"] = None


async def handle_video_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global signal_guide_video_file_id, signal_guide_video_url

    user_id = update.effective_user.id
    if user_id not in authorized_users:
        await update.message.reply_text("⚠️ প্রথমে /start লিখে পাসওয়ার্ড দিয়ে লগইন করুন।")
        return

    video_obj = update.message.video or update.message.animation
    if not video_obj:
        await update.message.reply_text("⚠️ অনুগ্রহ করে একটি ভিডিও ফাইল অথবা ভিডিওর লিংক পাঠান।")
        return

    caption_text = (update.message.caption or "").strip()

    ch_key = context.user_data.get("awaiting_channel_video")
    if ch_key and _normalize_channel_key(ch_key) in channel_metadata:
        norm_key = _normalize_channel_key(ch_key)
        channel_metadata[norm_key]["video_file_id"] = video_obj.file_id
        if caption_text.startswith(("http://", "https://", "tg://")):
            channel_metadata[norm_key]["video_url"] = caption_text
        save_channels_to_disk()
        context.user_data["awaiting_channel_video"] = None

        title = channel_metadata[norm_key].get("title") or norm_key
        vid_url = channel_metadata[norm_key].get("video_url")
        link_info = (
            f"\n🔗 ভিডিও লিংক: <code>{vid_url}</code>"
            if vid_url
            else "\nℹ️ মেসেজের টেক্সট লিংক থেকে ভিডিও খুলতে চাইলে ভিডিওটির URL-ও সেট করে দিন।"
        )
        await update.message.reply_text(
            f"✅ <b>{title}</b> চ্যানেলের সিগন্যাল ভিডিও সেভ হয়েছে!{link_info}",
            parse_mode="HTML",
        )
        return

    if not context.user_data.get("awaiting_guide_video"):
        return

    signal_guide_video_file_id = video_obj.file_id
    if caption_text.startswith(("http://", "https://", "tg://")):
        signal_guide_video_url = caption_text

    context.user_data["awaiting_guide_video"] = False

    link_info = (
        f"🔗 লিংক সেট হয়েছে: <code>{signal_guide_video_url}</code>"
        if signal_guide_video_url
        else "ℹ️ মেসেজ বাটন থেকে ভিডিও সরাসরি ওপেন করতে চাইলে ভিডিওর লিংক পাঠান।"
    )
    await update.message.reply_text(
        f"✅ <b>সিগন্যাল গাইড ভিডিও আপলোড ও সেভ হয়েছে!</b>\n{link_info}",
        parse_mode="HTML",
    )


async def handle_photo_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in authorized_users:
        await update.message.reply_text("⚠️ প্রথমে /start লিখে পাসওয়ার্ড দিয়ে লগইন করুন।")
        return

    awaiting_slot = context.user_data.get("awaiting_time_slot")
    if not awaiting_slot:
        return

    caption = (update.message.caption or "").strip()
    photo_id = update.message.photo[-1].file_id if update.message.photo else None

    target_dt, bd_time_str = extract_bd_target_datetime(caption)
    if not target_dt:
        await update.message.reply_text(
            "⚠️ ছবির ক্যাপশনে সঠিক সময় খুঁজে পাওয়া যায়নি (যেমন: <code>09:30 PM</code> বা <code>21:30</code>)। অনুগ্রহ করে সময়সহ ছবি+টেক্সট পাঠান:",
            parse_mode="HTML",
        )
        return

    saved_time_messages[awaiting_slot] = {
        "text": caption,
        "photo_id": photo_id,
        "bd_time_str": bd_time_str,
        "target_dt": target_dt,
        "auto_started": False,
        "posted_after_end": False,
    }
    context.user_data["awaiting_time_slot"] = None

    await update.message.reply_text(
        f"✅ <b>মেসেজ ও ছবি সেভ হয়েছে!</b>\n"
        f"🕒 বাংলাদেশ সময় সেট করা হয়েছে: <b>{bd_time_str}</b>\n"
        f"🟢 সেশন শেষে আগে রেজিস্ট্রেশন মেসেজ এবং তারপর কাছের পরবর্তী টাইম পোস্ট হবে।",
        parse_mode="HTML",
    )


def _is_menu_button(text: str) -> bool:
    return (
        text in STATIC_MENU_BUTTONS
        or text.startswith("🔻 SMALL ফ্লো:")
        or text.startswith("⚖️ SMALL ফ্লো:")
    )


async def handle_text_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global is_signal_active, small_flow_enabled, admin_chat_id
    global signal_guide_video_url, strict_ai_recovery_active

    user_id = update.effective_user.id
    text = update.message.text.strip()

    if user_id not in authorized_users:
        if context.user_data.get("awaiting_password"):
            if text == ADMIN_PASSWORD:
                authorized_users.add(user_id)
                context.user_data["awaiting_password"] = False
                await update.message.reply_text("✅ পাসওয়ার্ড সঠিক! অ্যাক্সেস দেওয়া হয়েছে।")
                await show_admin_panel(update, context)
            else:
                await update.message.reply_text("❌ ভুল পাসওয়ার্ড! আবার সঠিক পাসওয়ার্ড দিন:")
        else:
            await update.message.reply_text("⚠️ প্রথমে /start লিখে পাসওয়ার্ড দিয়ে লগইন করুন।")
        return

    admin_chat_id = update.effective_chat.id

    if not _is_menu_button(text):
        # ০) সেটিংস থেকে API Key / URL সেট
        api_mode = context.user_data.get("awaiting_api_setting")
        if api_mode == "signal":
            if text.startswith(("http://", "https://")):
                runtime_settings["signal_api"] = text
                save_runtime_settings()
                context.user_data["awaiting_api_setting"] = None
                await update.message.reply_text(
                    f"✅ <b>সিগন্যাল API সফলভাবে সেভ হয়েছে!</b>\n📡 <code>{text}</code>",
                    parse_mode="HTML",
                )
            else:
                await update.message.reply_text(
                    "⚠️ অনুগ্রহ করে সঠিক API URL দিন (<code>https://...</code>):",
                    parse_mode="HTML",
                )
            return

        if api_mode == "gemini":
            if len(text) >= 15 and " " not in text:
                runtime_settings["gemini_api_key"] = text
                save_runtime_settings()
                refresh_genai_client()
                context.user_data["awaiting_api_setting"] = None
                await update.message.reply_text(
                    f"✅ <b>Google Gemini API Key সফলভাবে সেভ হয়েছে!</b>\n🧠 <code>{_mask_secret(text)}</code>",
                    parse_mode="HTML",
                )
            else:
                await update.message.reply_text(
                    "⚠️ সঠিক Google Gemini API Key দিন (কোনো স্পেস ছাড়া):",
                    parse_mode="HTML",
                )
            return

        # ১) নির্দিষ্ট চ্যানেলের রেজিস্ট্রেশন লিংক সেট
        ch_reg_key = context.user_data.get("awaiting_channel_register")
        if ch_reg_key:
            norm_key = _normalize_channel_key(ch_reg_key)
            if text.startswith(("http://", "https://", "tg://")):
                if norm_key in channel_metadata:
                    channel_metadata[norm_key]["register_url"] = text
                    save_channels_to_disk()
                    title = channel_metadata[norm_key].get("title") or norm_key
                    context.user_data["awaiting_channel_register"] = None
                    await update.message.reply_text(
                        f"✅ <b>{title}</b> চ্যানেলের রেজিস্ট্রেশন লিংক সেভ হয়েছে!\n🔗 <code>{text}</code>",
                        parse_mode="HTML",
                    )
                else:
                    context.user_data["awaiting_channel_register"] = None
                    await update.message.reply_text("⚠️ চ্যানেলটি তালিকায় পাওয়া যায়নি।")
            else:
                await update.message.reply_text(
                    "⚠️ সঠিক রেজিস্ট্রেশন লিংক দিন (যেমন: <code>https://...</code>):",
                    parse_mode="HTML",
                )
            return

        # ২) নির্দিষ্ট চ্যানেলের সিগন্যাল ভিডিও লিংক সেট
        ch_vid_key = context.user_data.get("awaiting_channel_video")
        if ch_vid_key:
            norm_key = _normalize_channel_key(ch_vid_key)
            if text.startswith(("http://", "https://", "tg://")):
                if norm_key in channel_metadata:
                    channel_metadata[norm_key]["video_url"] = text
                    save_channels_to_disk()
                    title = channel_metadata[norm_key].get("title") or norm_key
                    context.user_data["awaiting_channel_video"] = None
                    await update.message.reply_text(
                        f"✅ <b>{title}</b> চ্যানেলের সিগন্যাল ভিডিও লিংক সেভ হয়েছে!\n🔗 <code>{text}</code>",
                        parse_mode="HTML",
                    )
                else:
                    context.user_data["awaiting_channel_video"] = None
                    await update.message.reply_text("⚠️ চ্যানেলটি তালিকায় পাওয়া যায়নি।")
            else:
                await update.message.reply_text(
                    "⚠️ অনুগ্রহ করে ভিডিওর লিংক দিন (<code>https://...</code>) অথবা ভিডিও ফাইল আপলোড করুন:",
                    parse_mode="HTML",
                )
            return

        # ৩) নতুন চ্যানেল এড
        if context.user_data.get("awaiting_channel_add"):
            parsed_id, parsed_username = parse_channel_input(text)
            if parsed_id is None and parsed_username is None:
                await update.message.reply_text(
                    "⚠️ সঠিক <b>চ্যানেল আইডি</b> (যেমন: <code>-1001234567890</code>) অথবা "
                    "<b>চ্যানেল ইউজারনেম</b> (যেমন: <code>@yourchannel</code>) দিন:",
                    parse_mode="HTML",
                )
                return

            lookup_target: Union[int, str] = parsed_id if parsed_id is not None else parsed_username
            resolved_target: Union[int, str] = lookup_target
            resolved_username = parsed_username or ""
            resolved_title = parsed_username or str(lookup_target)
            verified = False
            verify_note = ""

            try:
                chat_obj = await context.bot.get_chat(lookup_target)
                resolved_target = chat_obj.id
                if chat_obj.username:
                    resolved_username = f"@{chat_obj.username}"
                resolved_title = chat_obj.title or resolved_username or str(resolved_target)
                verified = True
            except Exception as e:
                if parsed_username and parsed_id is not None:
                    try:
                        chat_obj = await context.bot.get_chat(parsed_username)
                        resolved_target = chat_obj.id
                        if chat_obj.username:
                            resolved_username = f"@{chat_obj.username}"
                        resolved_title = chat_obj.title or resolved_username or str(resolved_target)
                        verified = True
                    except Exception as e2:
                        verify_note = str(e2)
                else:
                    verify_note = str(e)

            is_new = add_or_update_channel(
                resolved_target,
                username=resolved_username,
                title=resolved_title,
            )
            context.user_data["awaiting_channel_add"] = False

            status_prefix = "✅ <b>নতুন চ্যানেল এড হয়েছে!</b>" if is_new else "✅ <b>চ্যানেল তথ্য আপডেট হয়েছে!</b>"
            uname_line = f"\n🔗 ইউজারনেম: {resolved_username}" if resolved_username else ""
            warn_line = (
                ""
                if verified
                else (
                    f"\n\n⚠️ <i>নোট: চ্যানেলটি এখনই ভেরিফাই করা যায়নি ({verify_note})। "
                    "পোস্ট যাওয়ার জন্য চ্যানেলে বটকে <b>Admin (Post Messages)</b> হিসেবে যুক্ত রাখুন।</i>"
                )
            )
            key = _normalize_channel_key(resolved_target)
            quick_markup = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "⚙️ এই চ্যানেলের লিংক ও ভিডিও সেট করুন",
                            callback_data=f"cfg_channel:{key}",
                        )
                    ]
                ]
            )
            await update.message.reply_text(
                f"{status_prefix}\n"
                f"📌 নাম: <b>{resolved_title}</b>\n"
                f"🆔 আইডি: <code>{resolved_target}</code>"
                f"{uname_line}{warn_line}",
                reply_markup=quick_markup,
                parse_mode="HTML",
            )
            return

        # ৪) গ্লোবাল গাইড ভিডিও লিংক
        if context.user_data.get("awaiting_guide_video"):
            if text.startswith(("http://", "https://", "tg://")):
                signal_guide_video_url = text
                context.user_data["awaiting_guide_video"] = False
                await update.message.reply_text(
                    f"✅ <b>ডিফল্ট সিগন্যাল গাইড ভিডিও লিংক সেভ হয়েছে!</b>\n🔗 <code>{signal_guide_video_url}</code>",
                    parse_mode="HTML",
                )
            else:
                await update.message.reply_text(
                    "⚠️ অনুগ্রহ করে একটি ভিডিও ফাইল আপলোড করুন অথবা সঠিক ভিডিও লিংক পাঠান:",
                    parse_mode="HTML",
                )
            return

        # ৫) সিগন্যাল টাইম ফরওয়ার্ড মেসেজ
        awaiting_slot = context.user_data.get("awaiting_time_slot")
        if awaiting_slot:
            target_dt, bd_time_str = extract_bd_target_datetime(text)
            if not target_dt:
                await update.message.reply_text(
                    "⚠️ মেসেজ থেকে সঠিক সময় খুঁজে পাওয়া যায়নি। সঠিক সময়সহ মেসেজ পাঠান:",
                    parse_mode="HTML",
                )
                return

            saved_time_messages[awaiting_slot] = {
                "text": text,
                "photo_id": None,
                "bd_time_str": bd_time_str,
                "target_dt": target_dt,
                "auto_started": False,
                "posted_after_end": False,
            }
            context.user_data["awaiting_time_slot"] = None

            await update.message.reply_text(
                f"✅ <b>সিগন্যাল টাইম মেসেজ সেভ হয়েছে!</b>\n"
                f"🕒 বাংলাদেশ সময় সেট করা হয়েছে: <b>{bd_time_str}</b>\n"
                f"🟢 সেশন শেষে আগে রেজিস্ট্রেশন মেসেজ এবং তারপর কাছের পরবর্তী টাইম পোস্ট হবে।",
                parse_mode="HTML",
            )
            return

    if text == BUTTON_SETTINGS:
        _clear_input_modes(context)
        body, markup = build_settings_view()
        await update.message.reply_text(body, reply_markup=markup, parse_mode="HTML")
        return

    if text == BUTTON_ADD_CHANNEL:
        _clear_input_modes(context)
        context.user_data["awaiting_channel_add"] = True
        body, markup = build_channel_manager_view()
        await update.message.reply_text(body, reply_markup=markup, parse_mode="HTML")
        return

    if text == BUTTON_GUIDE_VIDEO:
        _clear_input_modes(context)
        context.user_data["awaiting_guide_video"] = True
        await update.message.reply_text(
            "🎬 <b>ডিফল্ট সিগন্যাল গাইড ভিডিও আপলোড মোড চালু!</b>\n"
            "আপনার ভিডিও ফাইলটি আপলোড করুন অথবা ভিডিওর লিংক পাঠান।",
            parse_mode="HTML",
        )
        return

    if text in SLOT_BUTTONS:
        slot_key = SLOT_BUTTONS[text]
        _clear_input_modes(context)
        context.user_data["awaiting_time_slot"] = slot_key
        await update.message.reply_text(
            f"📥 <b>{text}</b> মোড চালু!\n"
            "অন্য চ্যানেল/গ্রুপ থেকে মেসেজ ফরোয়ার্ড করুন অথবা ছবি + টেক্সট লিখে পাঠান।\n"
            "বট মেসেজ থেকে বাংলাদেশ সময় বের করে সেভ করে নেবে।",
            parse_mode="HTML",
        )
        return

    if text == "🟢 সিগন্যাল চালু করুন":
        _clear_input_modes(context)
        await activate_signal_session(context, source_label="Manual Button")
        await update.message.reply_text(
            "🚀 <b>সিগন্যাল সেশন সফলভাবে শুরু হয়েছে!</b>",
            parse_mode="HTML",
        )

    elif text == "🔴 সিগন্যাল বন্ধ করুন":
        _clear_input_modes(context)
        is_signal_active = False
        strict_ai_recovery_active = False
        await update.message.reply_text("🛑 সিগন্যাল সিস্টেম বন্ধ রাখা হয়েছে।")
        await handle_post_session_sequence(context)

    elif text.startswith("🔻 SMALL ফ্লো:") or text.startswith("⚖️ SMALL ফ্লো:"):
        _clear_input_modes(context)
        small_flow_enabled = not small_flow_enabled
        state_text = "চালু (SMALL অগ্রাধিকার)" if small_flow_enabled else "বন্ধ (সুষম প্যাটার্ন)"
        await update.message.reply_text(
            f"🔁 SMALL ফ্লো মোড আপডেট হয়েছে: <b>{state_text}</b>", parse_mode="HTML"
        )
        await show_admin_panel(update, context)

    elif text == "🏆 উইন স্টিকার যোগ করুন":
        _clear_input_modes(context)
        context.user_data["sticker_mode"] = "win"
        await update.message.reply_text("📥 উইন স্টিকার মোড চালু! যত খুশি স্টিকার একের পর এক পাঠান।")

    elif text == "❌ লস স্টিকার যোগ করুন":
        _clear_input_modes(context)
        context.user_data["sticker_mode"] = "loss"
        await update.message.reply_text("📥 লস স্টিকার মোড চালু! যত খুশি স্টিকার একের পর এক পাঠান।")

    elif text == "💰 জ্যাকপট স্টিকার যোগ করুন":
        _clear_input_modes(context)
        context.user_data["sticker_mode"] = "jackpot"
        await update.message.reply_text("📥 জ্যাকপট স্টিকার মোড চালু! যত খুশি স্টিকার একের পর এক পাঠান।")

    elif text == "🟢 সিগন্যাল শুরুর স্টিকার":
        _clear_input_modes(context)
        context.user_data["sticker_mode"] = "start"
        await update.message.reply_text("📥 এখন সিগন্যাল শুরুর স্টিকারটি পাঠান:")

    elif text == "🔴 সিগন্যাল শেষ স্টিকার":
        _clear_input_modes(context)
        context.user_data["sticker_mode"] = "end"
        await update.message.reply_text("📥 এখন সিগন্যাল শেষ স্টিকারটি পাঠান:")

    elif text == "📊 বট স্ট্যাটাস":
        _clear_input_modes(context)
        channels_list = (
            ", ".join(f"<code>{cid}</code>" for cid in TARGET_CHANNEL_IDS)
            if TARGET_CHANNEL_IDS
            else "কোনো চ্যানেল এড করা নেই"
        )
        loss_streak = get_consecutive_losses()
        if strict_ai_recovery_active or loss_streak >= 1:
            engine_mode_status = f"Dual-Confirm AI + Quant Recovery (Streak: {loss_streak})"
        else:
            engine_mode_status = "Adaptive 5-Signal Ensemble (Markov + Block + Trend)"

        slots_summary = []
        for idx, k in enumerate(["slot_1", "slot_2", "slot_3"], start=1):
            e = saved_time_messages.get(k)
            if e:
                slots_summary.append(f"• স্লট {idx}: <code>{e.get('bd_time_str')}</code>")
            else:
                slots_summary.append(f"• স্লট {idx}: খালি")

        video_status = (
            "সেট করা আছে"
            if (signal_guide_video_file_id or signal_guide_video_url)
            else "সেট করা হয়নি"
        )
        gemini_status = "🟢 যুক্ত আছে" if genai_client else "🔴 সেট করা নেই"

        status_msg = (
            "📊 <b>BOT LIVE STATUS & SCHEDULED TIMES</b>\n\n"
            f"🔹 সিগন্যাল স্ট্যাটাস: {'🟢 সচল' if is_signal_active else '🔴 বন্ধ'}\n"
            f"🧠 Gemini AI: {gemini_status}\n"
            f"⚙️ বর্তমান মোড: <code>{engine_mode_status}</code>\n"
            f"🔻 SMALL ফ্লো: {'🟢 চালু' if small_flow_enabled else '🔴 বন্ধ'}\n"
            f"🎬 ডিফল্ট গাইড ভিডিও: <b>{video_status}</b>\n"
            f"📉 টানা লস: {loss_streak} | মোট লস: {loss_count}/{STRICT_AI_LOSS_THRESHOLD}\n"
            f"📈 মোট সিগন্যাল: {total_signals}\n"
            f"✅ উইন: {win_count}/{TARGET_SESSION_WINS} | 💰 জ্যাকপট: {jackpot_count} | ❌ লস: {loss_count}\n"
            f"📡 চ্যানেলসমূহ: {channels_list}\n\n"
            "🕒 <b>সেভ করা সিগন্যাল টাইম (BDT):</b>\n"
            + "\n".join(slots_summary)
            + "\n\n📦 <b>স্টিকার কালেকশন:</b>\n"
            f"✨ উইন: {len(win_stickers_pool)} | 💰 জ্যাকপট: {len(jackpot_stickers_pool)} | ❌ লস: {len(loss_stickers_pool)}"
        )
        await update.message.reply_text(status_msg, parse_mode="HTML")

    elif text == "📢 এডমিন চ্যানেল":
        _clear_input_modes(context)
        bot_info = await context.bot.get_me()
        channel_link = (
            f"https://t.me/{bot_info.username}"
            "?startchannel=true&admin=post_messages+edit_messages+delete_messages"
        )
        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("➕ চ্যানেলে যুক্ত করুন", url=channel_link)]]
        )
        await update.message.reply_text(
            "নিচের বাটনে ক্লিক করে আপনার চ্যানেল সিলেক্ট করুন:",
            reply_markup=reply_markup,
        )


# =========================================================================
# GLOBAL MARKET MONITOR
# =========================================================================


async def global_market_monitor(context: ContextTypes.DEFAULT_TYPE):
    global is_signal_active, win_count, loss_count, jackpot_count, total_signals
    global last_signal_prediction, last_signal_number, last_analyzed_issue
    global strict_ai_recovery_active, outcome_history, admin_chat_id

    if not is_signal_active or not TARGET_CHANNEL_IDS:
        return

    api_url = (runtime_settings.get("signal_api") or DEFAULT_API_URL).strip()
    if not api_url:
        return

    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://draw.ar-lottery01.com/",
        }
        sep = "&" if "?" in api_url else "?"
        response = requests.get(
            f"{api_url}{sep}_t={time.time_ns()}", headers=headers, timeout=10
        )
        if response.status_code != 200:
            return

        json_data = response.json()
        data_list = json_data.get("data", {}).get("list", [])
        if not data_list:
            return

        latest_item = data_list[0]
        current_issue = str(latest_item.get("issueNumber"))

        if current_issue == last_analyzed_issue:
            return

        actual_number = int(latest_item.get("number", 0))
        actual_result = "BIG" if actual_number >= 5 else "SMALL"

        if last_analyzed_issue is not None and last_signal_prediction is not None:
            is_jackpot = (
                last_signal_number is not None and actual_number == last_signal_number
            )
            is_win = is_jackpot or (actual_result == last_signal_prediction)

            outcome_history.append(
                {
                    "prediction": last_signal_prediction,
                    "actual": actual_result,
                    "is_win": is_win,
                }
            )

            if is_jackpot:
                jackpot_count += 1
                win_count += 1
                strict_ai_recovery_active = False
                if win_stickers_pool:
                    await broadcast_sticker(context, random.choice(win_stickers_pool))
                if jackpot_stickers_pool:
                    await broadcast_sticker(context, random.choice(jackpot_stickers_pool))
            elif is_win:
                win_count += 1
                strict_ai_recovery_active = False
                if win_stickers_pool:
                    await broadcast_sticker(context, random.choice(win_stickers_pool))
            else:
                loss_count += 1
                if loss_stickers_pool:
                    await broadcast_sticker(context, random.choice(loss_stickers_pool))

            last_signal_prediction = None
            last_signal_number = None

            if win_count >= TARGET_SESSION_WINS:
                is_signal_active = False
                last_analyzed_issue = current_issue
                strict_ai_recovery_active = False

                if end_stickers_pool:
                    await broadcast_sticker(context, end_stickers_pool[0])

                if admin_chat_id:
                    summary_msg = (
                        "🎯 <b>Win go 1 minute SESSION REPORT SUMMARY</b> 🏆\n\n"
                        f"📌 মোট ট্রেড: {total_signals}\n"
                        f"✅ টোটাল প্রফিট (WIN): {win_count}\n"
                        f"💰 টোটাল জ্যাকপট: {jackpot_count}\n"
                        f"❌ টোটাল লস (LOSS): {loss_count}\n"
                        "✨ সেশন সফলভাবে সম্পন্ন হয়েছে!"
                    )
                    try:
                        await context.bot.send_message(
                            chat_id=admin_chat_id, text=summary_msg, parse_mode="HTML"
                        )
                    except Exception as e:
                        logger.error("Admin summary error: %s", e)

                await handle_post_session_sequence(context)
                return

        last_analyzed_issue = current_issue

        if not is_signal_active:
            return

        prediction, pred_number, active_mode = generate_next_signal(
            data_list, actual_result
        )
        if prediction is None or pred_number is None:
            logger.info("Round skipped for safety [%s]", active_mode)
            return

        logger.info(
            "Engine [%s] -> Pred: %s | Shot: (%s)", active_mode, prediction, pred_number
        )

        next_issue = str(int(current_issue) + 1)
        short_period = ".." + next_issue[-4:]
        total_signals += 1

        last_signal_prediction = prediction
        last_signal_number = pred_number

        for cid in TARGET_CHANNEL_IDS:
            ch_reg = get_channel_register_url(cid)
            ch_vid = get_channel_video_url(cid)
            msg = build_signal_message(
                short_period,
                prediction,
                pred_number,
                register_url=ch_reg,
                video_link=ch_vid,
            )
            try:
                await context.bot.send_message(
                    chat_id=cid,
                    text=msg,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
            except Exception as e:
                logger.error("Signal broadcast error on channel %s: %s", cid, e)

    except Exception as e:
        logger.error("Market Monitor Error: %s", e)


def main():
    token = (runtime_settings.get("bot_token") or os.getenv("BOT_TOKEN", "")).strip()
    if not token:
        raise RuntimeError(
            "BOT_TOKEN environment variable is missing! Please set BOT_TOKEN in Render Environment Variables."
        )

    threading.Thread(target=start_health_server, daemon=True).start()

    app = ApplicationBuilder().token(token).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(
        CallbackQueryHandler(
            handle_settings_callback,
            pattern=r"^set_api:",
        )
    )
    app.add_handler(
        CallbackQueryHandler(
            handle_channel_callback,
            pattern=r"^(remove_channel:|cfg_channel:|set_ch_reg:|set_ch_vid:|back_channels)",
        )
    )
    app.add_handler(MessageHandler(filters.Sticker.ALL, handle_sticker_input))
    app.add_handler(
        MessageHandler(filters.VIDEO | filters.ANIMATION, handle_video_input)
    )
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo_input))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_messages)
    )

    app.job_queue.run_repeating(global_market_monitor, interval=5, first=2)
    app.job_queue.run_repeating(scheduled_bd_time_monitor, interval=10, first=5)

    print("AS Sultan9x Win go 1 minute Bot is running successfully...")
    app.run_polling()


if __name__ == "__main__":
    main()
