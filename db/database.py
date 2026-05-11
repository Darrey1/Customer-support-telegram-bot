from databases import Database
from typing import Optional, List
from utils.configs  import DATABASE_URL
import logging
from datetime import datetime, timedelta, time as dt_time, date

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

database = Database(DATABASE_URL)

async def init_db():
    logger.info("Connecting to the database...")
    await database.connect()
    
    
async def close_connection():
    logger.info("Closing the database connection...")
    await database.disconnect()






async def initialize_database():
    CREATE_LEADS_TABLE = """
        CREATE TABLE IF NOT EXISTS leads (
        id BIGINT AUTO_INCREMENT PRIMARY KEY,
        chat_id BIGINT NOT NULL,
        username VARCHAR(255),
        first_message TEXT,
        keyword VARCHAR(255),
        country VARCHAR(255) DEFAULT NULL,
        first_timestamp DATETIME,
        first_date DATE AS (DATE(first_timestamp)) STORED,
        support_reply_minutes INT DEFAULT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        type VARCHAR(255) DEFAULT NULL,
        UNIQUE KEY unique_chat (chat_id, first_date)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

        """

    CREATE_KEYWORDS_TABLE = """
    CREATE TABLE IF NOT EXISTS keywords (
        keyword VARCHAR(255) PRIMARY KEY,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """

    await database.connect()
#     await database.execute(
#     "ALTER TABLE leads MODIFY COLUMN country VARCHAR(255) DEFAULT NULL"
# )

#     await database.execute(
#     "ALTER TABLE leads ADD COLUMN type VARCHAR(255) DEFAULT NULL"
# )
    await database.execute(CREATE_LEADS_TABLE)
    await database.execute(CREATE_KEYWORDS_TABLE)
    logger.info("Database initialized successfully")




async def insert_lead(chat_id: int, username: Optional[str], first_message: str,
                      keyword: Optional[str], country: Optional[str], first_timestamp: datetime):
    # Insert unique per chat per day. We rely on unique key constraint to avoid duplicates.
    try:
        await database.execute(
            """
            INSERT INTO leads (chat_id, username, first_message, keyword, country, first_timestamp)
            VALUES (:chat_id, :username, :first_message, :keyword, :country, :first_timestamp)
            """,
            {"chat_id": chat_id, "username": username, "first_message": first_message,
             "keyword": keyword, "country": country, "first_timestamp": first_timestamp}
        )
    except Exception as e:
        logger.debug("Insert lead error (ignored): %s", e)



async def lead_exists_today(chat_id: int, ts: datetime) -> bool:
    dstart = datetime(ts.year, ts.month, ts.day, 0, 0, 0)
    dstop = dstart + timedelta(days=1)
    row = await database.fetch_one(
        "SELECT id FROM leads WHERE chat_id = :chat_id AND first_timestamp >= :dstart AND first_timestamp < :dstop",
        {"chat_id": chat_id, "dstart": dstart, "dstop": dstop}
    )
    return bool(row)



async def lead_exists(chat_id: int) -> bool:    
    row = await database.fetch_one(
        "SELECT id FROM leads WHERE chat_id = :chat_id LIMIT 1",
        {"chat_id": chat_id}
    )
    return bool(row)



async def set_support_reply_time(chat_id: int, ts_support: datetime, type: Optional[str] = "INTERNATIONAL"):
    row = await database.fetch_one(
        "SELECT id, first_timestamp FROM leads WHERE chat_id = :chat_id AND support_reply_minutes IS NULL ORDER BY first_timestamp ASC LIMIT 1",
        {"chat_id": chat_id}
    )
    if not row:
        return
    
    first_ts = row["first_timestamp"]
    diff_mins = int((ts_support - first_ts).total_seconds() / 60)
    await database.execute(
        "UPDATE leads SET support_reply_minutes = :mins, type = :type WHERE id = :id",
        {"mins": diff_mins, "type": type, "id": row["id"]}
    )



# ---------- Report generation ----------

async def query_leads_for_date(target_date: date):
    start = datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0)
    end = start + timedelta(days=1)
    rows = await database.fetch_all(
        "SELECT * FROM leads WHERE first_timestamp >= :start AND first_timestamp < :end",
        {"start": start, "end": end}
    )
    return rows




async def query_leads_range(start_date: date, end_date: date):
    start = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0)
    end = datetime(end_date.year, end_date.month, end_date.day, 0, 0, 0) + timedelta(days=1)
    rows = await database.fetch_all(
        "SELECT * FROM leads WHERE first_timestamp >= :start AND first_timestamp < :end",
        {"start": start, "end": end}
    )
    return rows





async def get_keywords() -> List[str]:
    rows = await database.fetch_all("SELECT keyword FROM keywords")
    return [r["keyword"] for r in rows]




async def update_user_country(chat_id:int, country:str):
    await database.execute(
        "UPDATE leads SET country = :country WHERE chat_id = :chat_id",
        {"country": country, "chat_id": chat_id}
    )
