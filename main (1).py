import asyncio
import json
import logging
import os
import random
from datetime import datetime
from urllib.parse import urlparse

import aiohttp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import Conflict, TelegramError
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("signal-bot")

CONFIG_FILE = "bot_config.json"

DEFAULT_CONFIG = {
    "bot_token": os.getenv("BOT_TOKEN", "").strip(),
    "gemini_api_key": os.getenv("GEMINI_API_KEY", "").strip(),
    "signal_api_url": os.getenv(
        "SIGNAL_API_URL",
        "https://draw.ar-lottery01.com/WinGo/WinGo_1M/GetHistoryIssuePage.json",
    ).strip(),
    "signal_active": False,
    "channels": ["-10012125064310", "-1004299565260"],
    "win_stickers": [],
    "loss_stickers": [],
    "jackpot_stickers": [],
    "awaiting": None,
}


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                cfg.update(saved)
        except Exception as e:
            logger.warning("Failed to load config: %s", e)
    if os.getenv("BOT_TOKEN"):
        cfg["bot_token"] = os.getenv("BOT_TOKEN").strip()
    return cfg


def save_config(cfg: dict) -> None:
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


STATE = load_config()
SIGNAL_TASK: asyncio.Task | None = None
LAST_ISSUE_SENT: str | None = None


def main_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("🟢 সিগন্যাল চালু করুন", callback_data="sig_start"),
            InlineKeyboardButton("🔴 সিগন্যাল বন্ধ করুন", callback_data="sig_stop"),
        ],
        [
            InlineKeyboardButton("📡 এখনি ১টি সিগন্যাল পাঠান", callback_data="sig_now"),
            InlineKeyboardButton("📊 বট স্ট্যাটাস", callback_data="bot_status"),
        ],
        [
            InlineKeyboardButton("➕ চ্যানেল যুক্ত করুন", callback_data="add_channel"),
            InlineKeyboardButton("🔗 API লিংক সেট করুন", callback_data="set_api"),
        ],
    ]
    return InlineKeyboardMarkup(rows)


def is_valid_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


async def fetch_market_prediction(api_url: str) -> tuple[str, str, str]:
    """API থেকে সর্বশেষ ডেটা এনে (issue, prediction, source) রিটার্ন করে; না পেলে ফলব্যাক দেয়।"""
    fallback_issue = datetime.now().strftime("%Y%m%d%H%M")
    fallback_pred = random.choice(["BIG", "SMALL"])

    if not is_valid_url(api_url):
        return fallback_issue, fallback_pred, "Fallback"

    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(api_url) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    items = []
                    if isinstance(data, dict):
                        for key in ("data", "list", "result", "items"):
                            val = data.get(key)
                            if isinstance(val, list) and val:
                                items = val
                                break
                            if isinstance(val, dict) and isinstance(val.get("list"), list):
                                items = val["list"]
                                break

                    if items and isinstance(items[0], dict):
                        latest = items[0]
                        issue = str(
                            latest.get("issueNumber")
                            or latest.get("issue")
                            or latest.get("period")
                            or fallback_issue
                        )
                        num_raw = (
                            latest.get("number")
                            or latest.get("result")
                            or latest.get("code")
                        )
                        if num_raw is not None and str(num_raw).isdigit():
                            n = int(str(num_raw)[-1])
                            pred = "BIG" if n >= 5 else "SMALL"
                            return issue, pred, "Live API"
                        return issue, fallback_pred, "Live API"
    except Exception as e:
        logger.warning("API fetch fallback triggered: %s", e)

    return fallback_issue, fallback_pred, "Fallback"


async def send_signal_once(bot, force_new_issue: bool = False) -> tuple[bool, str]:
    global LAST_ISSUE_SENT
    channels = STATE.get("channels") or []
    if not channels:
        return False, "কোনো চ্যানেল যুক্ত করা নেই।"

    issue, pred, src = await fetch_market_prediction(STATE.get("signal_api_url", ""))
    if force_new_issue and issue == LAST_ISSUE_SENT:
        issue = f"{issue}-{random.randint(10, 99)}"

    LAST_ISSUE_SENT = issue
    text = (
        f"⚡ *VIP SIGNAL ({src})*\n\n"
        f"🔢 *Period:* `{issue}`\n"
        f"🎯 *Prediction:* *{pred}*\n"
        f"🔫 *Shot:* `(2)`"
    )

    sent_count = 0
    errors = []
    for ch in channels:
        try:
            await bot.send_message(
                chat_id=ch,
                text=text,
                parse_mode=ParseMode.MARKDOWN,
            )
            sent_count += 1
        except TelegramError as e:
            errors.append(f"{ch}: {e.message}")

    if sent_count > 0:
        return True, f"{sent_count}টি চ্যানেলে সিগন্যাল পাঠানো হয়েছে (Period: {issue}, Pred: {pred})।"
    return False, "চ্যানেলে পোস্ট করা যায়নি: " + ("; ".join(errors) if errors else "অজানা কারণ")


async def signal_loop(app) -> None:
    """সিগন্যাল চালু থাকলে প্রতি ৬০ সেকেন্ডে সিগন্যাল পোস্ট করে।"""
    while STATE.get("signal_active"):
        await asyncio.sleep(60)
        if not STATE.get("signal_active"):
            break
        ok, msg = await send_signal_once(app.bot, force_new_issue=True)
        logger.info("Loop post -> %s: %s", ok, msg)


async def start_signal_session(app) -> tuple[bool, str]:
    global SIGNAL_TASK
    STATE["signal_active"] = True
    save_config(STATE)

    if SIGNAL_TASK and not SIGNAL_TASK.done():
        SIGNAL_TASK.cancel()

    # সাথে সাথে প্রথম সিগন্যাল পোস্ট করবে
    ok, msg = await send_signal_once(app.bot, force_new_issue=True)
    SIGNAL_TASK = asyncio.create_task(signal_loop(app))
    return ok, msg


async def stop_signal_session() -> None:
    global SIGNAL_TASK
    STATE["signal_active"] = False
    save_config(STATE)
    if SIGNAL_TASK and not SIGNAL_TASK.done():
        SIGNAL_TASK.cancel()
        SIGNAL_TASK = None


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    STATE["awaiting"] = None
    save_config(STATE)
    await update.message.reply_text(
        "✅ বট প্রস্তুত! নিচের বাটন থেকে সিগন্যাল চালু করলে সাথে সাথে পোস্ট শুরু হবে।",
        reply_markup=main_keyboard(),
    )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data
    app = context.application

    if data == "sig_start":
        ok, msg = await start_signal_session(app)
        prefix = "✅ সিগন্যাল সেশন চালু হয়েছে!\n" if ok else "⚠️ সেশন চালু হয়েছে, তবে পোস্টে সমস্যা:\n"
        await query.message.reply_text(prefix + msg, reply_markup=main_keyboard())

    elif data == "sig_stop":
        await stop_signal_session()
        await query.message.reply_text("🛑 সিগন্যাল সেশন বন্ধ করা হয়েছে।", reply_markup=main_keyboard())

    elif data == "sig_now":
        ok, msg = await send_signal_once(app.bot, force_new_issue=True)
        icon = "✅" if ok else "❌"
        await query.message.reply_text(f"{icon} {msg}", reply_markup=main_keyboard())

    elif data == "bot_status":
        status = "🟢 সচল (Active)" if STATE.get("signal_active") else "🔴 বন্ধ (Inactive)"
        ch_list = ", ".join(STATE.get("channels") or []) or "নেই"
        await query.message.reply_text(
            f"📊 *বট স্ট্যাটাস*\n"
            f"• সিগন্যাল: {status}\n"
            f"• চ্যানেলসমূহ: `{ch_list}`\n"
            f"• API URL: `{STATE.get('signal_api_url')}`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=main_keyboard(),
        )

    elif data == "add_channel":
        STATE["awaiting"] = "channel"
        save_config(STATE)
        await query.message.reply_text("চ্যানেল ID (যেমন `-1001234567890`) বা `@username` পাঠান:", parse_mode=ParseMode.MARKDOWN)

    elif data == "set_api":
        STATE["awaiting"] = "api_url"
        save_config(STATE)
        await query.message.reply_text("নতুন `https://...` API লিংক পাঠান:", parse_mode=ParseMode.MARKDOWN)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    txt = update.message.text.strip()
    waiting = STATE.get("awaiting")

    if waiting == "channel":
        if txt not in STATE["channels"]:
            STATE["channels"].append(txt)
        STATE["awaiting"] = None
        save_config(STATE)
        await update.message.reply_text(f"✅ চ্যানেল যুক্ত হয়েছে: `{txt}`", parse_mode=ParseMode.MARKDOWN, reply_markup=main_keyboard())

    elif waiting == "api_url":
        if is_valid_url(txt):
            STATE["signal_api_url"] = txt
            STATE["awaiting"] = None
            save_config(STATE)
            await update.message.reply_text(f"✅ API লিংক সেভ হয়েছে:\n`{txt}`", parse_mode=ParseMode.MARKDOWN, reply_markup=main_keyboard())
        else:
            await update.message.reply_text("⚠️ সঠিক `https://` লিংক দিন।", parse_mode=ParseMode.MARKDOWN)


async def post_init(app) -> None:
    if STATE.get("signal_active"):
        await start_signal_session(app)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, Conflict):
        logger.error("Conflict detected: Another instance is running with the same BOT_TOKEN.")
        return
    logger.error("Exception while handling update:", exc_info=context.error)


def main() -> None:
    token = STATE.get("bot_token", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN সেট করা নেই! Render Environment-এ BOT_TOKEN দিন।")

    app = (
        ApplicationBuilder()
        .token(token)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(error_handler)

    logger.info("Starting polling bot...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
