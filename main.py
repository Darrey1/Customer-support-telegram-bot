import asyncio
import logging
from db.database import initialize_database, close_connection
from bot import client, schedule_jobs
from utils.configs import SUPPORT_IDS
logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)


async def main():
    await initialize_database()
    log.info("Database initialized successfully.")

    # start telethon
    await client.start()
    me = await client.get_me()
    log.info("Userbot started as %s (id=%s)", me.username, me.id)

    # optionally include the current user as support id if required
    if me and me.id not in SUPPORT_IDS:
        SUPPORT_IDS.append(me.id)
        log.info("Added self id to SUPPORT_IDS for reply tracking: %s", me.id)



    # schedule jobs
    schedule_jobs()

    # idle
    log.info("Userbot is idle and listening for messages...")
    await client.run_until_disconnected()



if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Shutting down...")
        try:
            asyncio.run(close_connection())
        except Exception:
            pass
