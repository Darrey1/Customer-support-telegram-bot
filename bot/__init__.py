from telethon import TelegramClient, events
from datetime import datetime, timedelta, time as dt_time, date
from typing import Optional, List, Dict, Any
import re
import asyncio
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger



from utils.configs import (
                    APP_ID, API_HASH,
                    SESSION_NAME,SUPPORT_IDS,
                    ADMIN_CHAT_ID, LOCAL_TZ,
                        DAILY_REPORT_HOUR,
                        DAILY_REPORT_MINUTE
                )
from db.database import (insert_lead,
                         lead_exists_today,
                         set_support_reply_time,
                         get_keywords,
                         query_leads_for_date,
                         query_leads_range,
                         lead_exists,
                         update_user_country,
                         database)
from utils.helper import (normalize_keyword,
                          detect_keyword_in_text,
                          detect_country_from_sender,
                          fmt_date,
                          get_time_block,
                          )


import logging

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

# Initialize Telethon client and databases.Database (async)
client = TelegramClient(SESSION_NAME, APP_ID, API_HASH)



# ---------- Event handlers ----------

@client.on(events.NewMessage(incoming=True))
async def on_new_incoming(event: events.NewMessage.Event):
    """
    Fires on every incoming message. We only register a lead when:
    - it's a private chat (user messaging this support username)
    - it's the first message for that chat for the day
    """
    try:
        if not event.is_private:
            return 
        sender = await event.get_sender()
        if not sender:
            return

        chat_id = event.chat_id
        username = sender.username or f"{sender.first_name or ''} {sender.last_name or ''}".strip()
        text = event.raw_text or ""
        now_utc = datetime.now()
        print(f"New incoming message from chat {chat_id} user {username}")

        # Check if lead exists for this chat today
        # exists = await lead_exists_today(chat_id, now_utc)
        exists = await lead_exists(chat_id)
        if exists:
            log.warning("Lead already exists for chat %s", chat_id)
            return

        # Load keywords list from DB
        kws = await get_keywords()
        kws_norm = [normalize_keyword(k) for k in kws]

        detected = detect_keyword_in_text(text, kws_norm)
        # country = detect_country_from_sender(sender)

        # Save lead
        await insert_lead(chat_id=chat_id,
                          username=username,
                          first_message=text,
                          keyword=detected or None,
                          country=None,
                          first_timestamp=now_utc)
        log.info("Inserted new lead chat=%s user=%s kw=%s", chat_id, username, detected)
    except Exception as e:
        log.exception("Error handling incoming message: %s", e)




@client.on(events.NewMessage)
async def on_any_message(event: events.NewMessage.Event):
    """
    This handler watches for support replies. We consider a message as a support response if the sender.id is in SUPPORT_IDS.
    On detection, we set support_reply_minutes for the first lead record without reply time.
    """
    try:
        # skip incoming-only handler logic duplication; this runs for all messages
        sender = await event.get_sender()
        if sender and sender.id in SUPPORT_IDS:
            chat_id = event.chat_id
            country_type = None
            ts_support = datetime.now()
            support_reply_message = event.message.message.lower() if event.message else ""
            if support_reply_message.lower().startswith("/country"):
                country = support_reply_message.split(" ", 1)[1] if support_reply_message else None
                print(country)
                print(chat_id)
                await update_user_country(chat_id, country)
                return 

            if "så selv hvis du aldrig har prøvet at investere før, er det helt okay!".lower() in support_reply_message:
                country_type = "DENMARK"
            else:
                country_type = "INTERNATIONAL"

            await set_support_reply_time(chat_id, ts_support, country_type)
            log.info("Set support reply time for chat %s by support %s", chat_id, sender.id)
    except Exception as e:
        log.exception(e)




def build_daily_report_string(target_date: date, rows: List[Dict[str, Any]]) -> str:
    total = len(rows)
    # header = f"[{fmt_date(target_date)}] New chats: {total}\n\nTime blocks\n"
    header = f"[{fmt_date(datetime.combine(target_date, datetime.min.time()))}] New chats: {total}\n\nTime blocks\n"
    blocks = {
        "00:00–06:00": 0,
        "06:00–12:00": 0,
        "12:00–18:00": 0,
        "18:00–00:00": 0
    }
    country_map: Dict[str, Dict[str, Any]] = {}

    # keywords set from DB rows and 'NO_KEYWORD'
    for r in rows:
        ts = r["first_timestamp"]
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts)
        ts_local = ts.replace(tzinfo=ZoneInfo("UTC")).astimezone(LOCAL_TZ).replace(tzinfo=None)
        block = get_time_block(ts_local)
        blocks[block] += 1

        country = r["country"]
        country = country if country else "UNKNOWN"
        keyword = r["keyword"] or "NO_KEYWORD"
        keyword = keyword.upper()
        country_type = r["type"]

        if country not in country_map:
            country_map[country] = {"total": 0, "no_keyword": 0, "keywords": {}}

        if country_type not in country_map:
            country_map[country_type] = {"total": 0, "no_keyword": 0, "keywords": {}}

        country_map[country]["total"] += 1
        country_map[country_type]["total"] += 1
        if keyword == "NONE" or keyword == "NO_KEYWORD":
            country_map[country]["no_keyword"] += 1
            country_map[country_type]["no_keyword"] += 1
        else:
            country_map[country]["keywords"][keyword] = country_map[country]["keywords"].get(keyword, 0) + 1
            country_map[country_type]["keywords"][keyword] = country_map[country_type]["keywords"].get(keyword, 0) + 1

    report_lines = [header]
    for b in ["00:00–06:00", "06:00–12:00", "12:00–18:00", "18:00–00:00"]:
        report_lines.append(f"{b} = {blocks[b]} chats")
    report_lines.append("") 

    # countries in alphabetical order
    for country in sorted(country_map.keys()):
        data = country_map[country]
        report_lines.append(f"[{country}]")
        report_lines.append(f"{data['total']} new chats")
        report_lines.append(f"{data['no_keyword']} chats with no keywords")
        report_lines.append("Keywords:")
        # top keywords
        for k, v in sorted(data["keywords"].items(), key=lambda x: -x[1]):
            report_lines.append(f"{k} = {v} chats")
        report_lines.append("")  

    # average support reply time
    mins_list = [r["support_reply_minutes"] for r in rows if r["support_reply_minutes"] is not None]
    avg = int(sum(mins_list)/len(mins_list)) if mins_list else 0
    report_lines.append(f"Average support reply time: {avg} minutes")
    return "\n".join(report_lines)



# ---------- Admin command handlers (via private message to the userbot) ----------

async def handle_admin_command(event: events.NewMessage.Event, cmd: str, args: List[str]):
    sender = await event.get_sender()
    # simple admin check: you must be ADMIN_CHAT_ID or username present
    if ADMIN_CHAT_ID:
        authorized = False
        try:
            admin_is_username = isinstance(ADMIN_CHAT_ID, str) and ADMIN_CHAT_ID.startswith("@")
            if admin_is_username:
                authorized = (getattr(sender, "username", None) and ("@" + sender.username) == ADMIN_CHAT_ID)
            else:
                authorized = (int(ADMIN_CHAT_ID) == sender.id)
        except Exception:
            authorized = False
        if not authorized:
            await event.reply("You are not authorized to use admin commands.")
            return

    if cmd == "addkeyword":
        if not args:
            await event.reply("Usage: /addkeyword <word>")
            return
        kw = normalize_keyword(args[0])
        try:
            await database.execute("INSERT INTO keywords (keyword) VALUES (:kw)", {"kw": kw})
            await event.reply(f"Keyword added: {kw}")
        except Exception:
            await event.reply("Keyword already exists or could not be added.")
    elif cmd == "removekeyword":
        if not args:
            await event.reply("Usage: /removekeyword <word>")
            return
        kw = normalize_keyword(args[0])
        await database.execute("DELETE FROM keywords WHERE keyword = :kw", {"kw": kw})
        await event.reply(f"Keyword removed: {kw}")
    elif cmd == "listkeywords":
        rows = await database.fetch_all("SELECT keyword FROM keywords")
        if not rows:
            await event.reply("No keywords tracked.")
        else:
            await event.reply("Tracked keywords:\n" + "\n".join([r["keyword"] for r in rows]))
    elif cmd == "report":
        # args[0] expected YYYY-MM-DD
        if not args:
            await event.reply("Usage: /report YYYY-MM-DD")
            return
        try:
            target = datetime.strptime(args[0], "%Y-%m-%d").date()
        except Exception:
            await event.reply("Invalid date format. Use YYYY-MM-DD")
            return
        rows = await query_leads_for_date(target)
        report = build_daily_report_string(target, rows)
        # send in a formatted message (plain text)
        await event.reply(report)
    else:
        await event.reply("Unknown admin command.")



@client.on(events.NewMessage(pattern=r"^/(addkeyword|removekeyword|listkeywords|report)(?:\s+(.+))?"))
async def admin_cmd_event(event: events.NewMessage.Event):
    """
    Admin commands received by the userbot in private chat (the admin must message the userbot).
    Pattern captures /cmd and rest text.
    """
    try:
        raw = event.raw_text or ""
        m = re.match(r"^/(\w+)(?:\s+(.+))?", raw)
        if not m:
            return
        cmd = m.group(1)
        rest = m.group(2) or ""
        args = rest.split() if rest else []
        await handle_admin_command(event, cmd, args)
    except Exception as e:
        log.exception("Admin command error: %s", e)







# ---------- Scheduling (daily, weekly, monthly) ----------

scheduler = AsyncIOScheduler(timezone=LOCAL_TZ)

async def send_report_for_date(target_date: date, to_chat):
    rows = await query_leads_for_date(target_date)
    report = build_daily_report_string(target_date, rows)
    await client.send_message(to_chat, report)



async def send_weekly_summary_for_week(week_start: date, week_end: date, to_chat):
    rows = await query_leads_range(week_start, week_end)
    total = len(rows)
    header = f"[{fmt_date(week_start)} to {fmt_date(week_end)}] New chats: {total}\n\nTime blocks\n"
    report = build_daily_report_string(week_start, rows)
    await client.send_message(to_chat, f"Weekly summary for {fmt_date(week_start)} to {fmt_date(week_end)}:\n\n{report}")




async def send_monthly_summary_for_month(year: int, month: int, to_chat):
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        end = date(year, month + 1, 1) - timedelta(days=1)
    rows = await query_leads_range(start, end)
    report = build_daily_report_string(start, rows)
    await client.send_message(to_chat, f"Monthly summary for {start.strftime('%B %Y')}:\n\n{report}")





def schedule_jobs():
    scheduler.add_job(
        job_daily_report,
        CronTrigger(hour=DAILY_REPORT_HOUR, minute=DAILY_REPORT_MINUTE, timezone=LOCAL_TZ),
        id="daily_report"
    )

    scheduler.add_job(
        job_weekly_report,
        CronTrigger(day_of_week="mon", hour=DAILY_REPORT_HOUR, minute=DAILY_REPORT_MINUTE, timezone=LOCAL_TZ),
        id="weekly_report"
    )

    scheduler.add_job(
        job_monthly_report,
        CronTrigger(day=1, hour=DAILY_REPORT_HOUR, minute=DAILY_REPORT_MINUTE, timezone=LOCAL_TZ),
        id="monthly_report"
    )

    scheduler.start()
    log.info("Scheduler started with daily/weekly/monthly jobs.")





async def job_daily_report():
    if ADMIN_CHAT_ID is None:
        log.warning("ADMIN_CHAT_ID not configured - can't send daily report.")
        return

    now_local = datetime.now(LOCAL_TZ)
    target_date = (now_local.date() - timedelta(days=1))
    try:
        await send_report_for_date(target_date, ADMIN_CHAT_ID)

    except Exception as e:
        log.exception("Failed to send daily report: %s", e)




async def job_weekly_report():
    if ADMIN_CHAT_ID is None:
        log.warning("ADMIN_CHAT_ID not configured - can't send weekly report.")
        return
    now_local = datetime.now(LOCAL_TZ)
    last_monday = (now_local.date() - timedelta(days=7)) - timedelta(days=now_local.weekday()) 
    week_start = last_monday
    week_end = week_start + timedelta(days=6)
    try:
        await send_weekly_summary_for_week(week_start, week_end, ADMIN_CHAT_ID)
    except Exception as e:
        log.exception("Failed to send weekly report: %s", e)





async def job_monthly_report():
    if ADMIN_CHAT_ID is None:
        log.warning("ADMIN_CHAT_ID not configured - can't send monthly report.")
        return
    now_local = datetime.now(LOCAL_TZ)
    first_of_this_month = date(now_local.year, now_local.month, 1)
    prev_month_last_day = first_of_this_month - timedelta(days=1)
    prev_month = prev_month_last_day.month
    prev_year = prev_month_last_day.year
    try:
        await send_monthly_summary_for_month(prev_year, prev_month, ADMIN_CHAT_ID)
    except Exception as e:
        log.exception("Failed to send monthly report: %s", e)


