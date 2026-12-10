import os
import logging
import asyncio
import requests
from datetime import datetime, timezone, timedelta
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# Configuration via Environment Variables
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHANNEL_ID = os.getenv("CHANNEL_ID", "")
API_URL = os.getenv("API_URL", "https://draw.ar-lottery01.com/WinGo/WinGo_1M/GetHistoryIssuePage.json")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "2"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("AutoSignalBot")

# Track last processed issue so we post once per new round without skipping
last_processed_issue = None
last_prediction = None
win_count = 0
loss_count = 0
total_signals = 0

# Browser-like headers to prevent 403 Forbidden from target API
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-G998B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,bn;q=0.8",
    "Referer": "https://draw.ar-lottery01.com/",
    "Origin": "https://draw.ar-lottery01.com",
    "Connection": "keep-alive"
}


def fetch_latest_rounds():
    """Fetch latest Wingo round data from API with browser headers."""
    session = requests.Session()
    resp = session.get(API_URL, headers=REQUEST_HEADERS, timeout=12)
    resp.raise_for_status()
    payload = resp.json()
    data_list = payload.get("data", {}).get("list", [])
    return data_list


def evaluate_previous_result(latest_item):
    """Update win/loss stats if we had a prediction for the completed round."""
    global last_prediction, win_count, loss_count
    if not last_prediction or not latest_item:
        return

    try:
        num = int(latest_item.get("number", -1))
        actual_size = "BIG" if num >= 5 else "SMALL"
        if last_prediction == actual_size:
            win_count += 1
        else:
            loss_count += 1
    except Exception as e:
        logger.warning(f"Result evaluation error: {e}")
    finally:
        last_prediction = None


def generate_next_signal(latest_item):
    """
    Always produce a valid signal every round without skipping or filtering out.
    Always returns BIG or SMALL.
    """
    try:
        num = int(latest_item.get("number", 0))
    except Exception:
        num = 0

    color = str(latest_item.get("color", "")).lower()

    if "green" in color:
        pred = "SMALL" if num % 2 == 0 else "BIG"
    elif "red" in color:
        pred = "BIG" if num % 2 == 0 else "SMALL"
    else:
        pred = "BIG" if num < 5 else "SMALL"

    return pred


def format_bdt_time():
    bdt = timezone(timedelta(hours=6))
    return datetime.now(bdt).strftime("%I:%M:%S %p")


def send_telegram_signal(issue_no, pred, shot_num=1):
    """Send signal message directly to Telegram channel."""
    global total_signals, last_prediction
    if not BOT_TOKEN or not CHANNEL_ID:
        logger.warning("BOT_TOKEN or CHANNEL_ID is missing. Skipping Telegram post.")
        return

    next_issue = str(int(issue_no) + 1) if str(issue_no).isdigit() else str(issue_no)
    short_period = next_issue[-4:] if len(next_issue) >= 4 else next_issue
    bdt_now = format_bdt_time()

    message = (
        f"⚡ *VIP SIGNAL (AUTO EVERY ROUND)* ⚡\n\n"
        f"🕒 *Time (BDT):* `{bdt_now}`\n"
        f"🔢 *Period:* `..{short_period}` (`{next_issue}`)\n"
        f"🎯 *Prediction:* *{pred}*\n"
        f"🎲 *Shot:* `{shot_num}`\n"
        f"📊 *Stats:* ✅ Win `{win_count}` | ❌ Loss `{loss_count}`"
    )

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHANNEL_ID,
        "text": message,
        "parse_mode": "Markdown"
    }

    try:
        r = requests.post(url, json=payload, timeout=12)
        if r.status_code == 200:
            total_signals += 1
            last_prediction = pred
            logger.info(f"Signal sent for next period {next_issue}: {pred} (Total: {total_signals})")
        else:
            logger.error(f"Telegram API error {r.status_code}: {r.text}")
    except Exception as e:
        logger.error(f"Failed to send Telegram message: {e}")


async def global_market_monitor():
    """Scheduled job running every POLL_INTERVAL seconds."""
    global last_processed_issue
    try:
        rounds = fetch_latest_rounds()
        if not rounds:
            return

        latest = rounds[0]
        issue_no = str(latest.get("issueNumber", ""))

        if not issue_no:
            return

        if issue_no != last_processed_issue:
            evaluate_previous_result(latest)
            pred = generate_next_signal(latest)
            last_processed_issue = issue_no
            send_telegram_signal(issue_no=issue_no, pred=pred, shot_num=1)

    except Exception as e:
        logger.error(f"Monitor loop error: {e}")


async def main():
    logger.info("Starting Auto Signal Bot (403 Bypass + Every-Round Mode)...")
    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        global_market_monitor,
        "interval",
        seconds=POLL_INTERVAL,
        id="global_market_monitor",
        replace_existing=True
    )
    scheduler.start()

    await global_market_monitor()

    try:
        while True:
            await asyncio.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
