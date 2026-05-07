from __future__ import annotations

import sqlite3
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd


DB_PATH = Path(__file__).with_name("leads.db")

CONVERSATION_COLUMNS = [
    "conversation_id",
    "sender_id",
    "sender_name",
    "lead_linkedin_url",
    "lead_first_name",
    "lead_last_name",
    "lead_position",
    "lead_location",
    "lead_company",
    "lead_headline",
    "lead_email",
    "last_message_at",
    "last_message_text",
    "last_message_sender",
    "total_messages",
    "messages_text",
    "country_code",
    "country_name",
    "region",
    "city",
    "location_status",
    "fetched_at",
    "normalized_at",
]


def init_db(db_path: str | Path = DB_PATH) -> None:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                sender_id INTEGER NOT NULL,
                sender_name TEXT,
                lead_linkedin_url TEXT,
                lead_first_name TEXT,
                lead_last_name TEXT,
                lead_position TEXT,
                lead_location TEXT,
                lead_company TEXT,
                lead_headline TEXT,
                lead_email TEXT,
                last_message_at TEXT,
                last_message_text TEXT,
                last_message_sender TEXT,
                total_messages INTEGER,
                messages_text TEXT,
                country_code TEXT,
                country_name TEXT,
                region TEXT,
                city TEXT,
                location_status TEXT,
                fetched_at TEXT NOT NULL,
                normalized_at TEXT
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conv_sender ON conversations(sender_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conv_country ON conversations(country_code)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conv_last_msg ON conversations(last_message_at)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS account_sync_state (
                account_id INTEGER PRIMARY KEY,
                account_name TEXT,
                last_fetched_at TEXT,
                last_message_at_seen TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS campaigns (
                campaign_id INTEGER PRIMARY KEY,
                list_id INTEGER NOT NULL,
                campaign_name TEXT NOT NULL,
                list_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                created_by TEXT,
                leads_count INTEGER NOT NULL,
                filters_snapshot TEXT NOT NULL,
                sequence_snapshot TEXT NOT NULL,
                senders TEXT NOT NULL,
                last_synced_at TEXT,
                status TEXT,
                sent_count INTEGER,
                accepted_count INTEGER,
                replied_count INTEGER,
                total_users INTEGER,
                users_in_progress INTEGER,
                users_pending INTEGER,
                users_finished INTEGER,
                users_failed INTEGER,
                raw_stats_json TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS campaign_leads (
                campaign_id INTEGER NOT NULL,
                lead_linkedin_url TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (campaign_id, lead_linkedin_url)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_campaign_leads_url ON campaign_leads(lead_linkedin_url)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_campaign_leads_created ON campaign_leads(created_at)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sequence_templates (
                name TEXT PRIMARY KEY,
                msg1 TEXT,
                msg1_fb TEXT,
                msg2 TEXT,
                msg2_fb TEXT,
                msg3 TEXT,
                msg3_fb TEXT,
                created_at TEXT NOT NULL
            )
            """
        )


def _clean_value(value: Any) -> Any:
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    return value


def _row_for_insert(row: dict[str, Any], fetched_at: str) -> dict[str, Any]:
    prepared = {column: _clean_value(row.get(column)) for column in CONVERSATION_COLUMNS}
    prepared["fetched_at"] = prepared.get("fetched_at") or fetched_at
    return prepared


def upsert_conversations(rows: list[dict[str, Any]], db_path: str | Path = DB_PATH) -> int:
    if not rows:
        return 0

    init_db(db_path)
    fetched_at = datetime.now().isoformat()
    prepared_rows = [_row_for_insert(row, fetched_at) for row in rows if row.get("conversation_id")]
    if not prepared_rows:
        return 0

    placeholders = ", ".join(f":{column}" for column in CONVERSATION_COLUMNS)
    columns = ", ".join(CONVERSATION_COLUMNS)
    updates = ", ".join(
        f"{column}=COALESCE(excluded.{column}, conversations.{column})"
        for column in CONVERSATION_COLUMNS
        if column != "conversation_id"
    )

    with sqlite3.connect(db_path) as conn:
        conn.executemany(
            f"""
            INSERT INTO conversations ({columns})
            VALUES ({placeholders})
            ON CONFLICT(conversation_id) DO UPDATE SET {updates}
            """,
            prepared_rows,
        )
    return len(prepared_rows)


def get_conversations(filters: dict[str, Any] | None = None, db_path: str | Path = DB_PATH) -> pd.DataFrame:
    init_db(db_path)
    filters = filters or {}
    where = []
    params: list[Any] = []

    sender_ids = filters.get("sender_ids") or []
    if sender_ids:
        where.append(f"sender_id IN ({', '.join('?' for _ in sender_ids)})")
        params.extend(sender_ids)

    country_codes = filters.get("country_codes") or []
    if country_codes:
        where.append(f"country_code IN ({', '.join('?' for _ in country_codes)})")
        params.extend(country_codes)

    date_from = filters.get("date_from")
    if date_from:
        where.append("last_message_at >= ?")
        params.append(date_from)

    date_to = filters.get("date_to")
    if date_to:
        where.append("last_message_at < ?")
        params.append(date_to)

    query = "SELECT * FROM conversations"
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " ORDER BY last_message_at DESC"

    with sqlite3.connect(db_path) as conn:
        return pd.read_sql_query(query, conn, params=params)


def get_last_synced_at(account_id: int, db_path: str | Path = DB_PATH) -> str | None:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT last_message_at_seen FROM account_sync_state WHERE account_id = ?",
            (account_id,),
        ).fetchone()
    return row[0] if row and row[0] else None


def update_sync_state(
    account_id: int,
    account_name: str,
    last_fetched_at: str,
    last_message_at_seen: str | None,
    db_path: str | Path = DB_PATH,
) -> None:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO account_sync_state (
                account_id, account_name, last_fetched_at, last_message_at_seen
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(account_id) DO UPDATE SET
                account_name = excluded.account_name,
                last_fetched_at = excluded.last_fetched_at,
                last_message_at_seen = COALESCE(
                    MAX(account_sync_state.last_message_at_seen, excluded.last_message_at_seen),
                    excluded.last_message_at_seen,
                    account_sync_state.last_message_at_seen
                )
            """,
            (account_id, account_name, last_fetched_at, last_message_at_seen),
        )


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def record_campaign_run(
    campaign: dict[str, Any],
    filters_snapshot: dict[str, Any],
    sequence_snapshot: dict[str, Any],
    senders: list[int],
    created_by: str | None = None,
    db_path: str | Path = DB_PATH,
) -> None:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO campaigns (
                campaign_id, list_id, campaign_name, list_name, created_at, created_by,
                leads_count, filters_snapshot, sequence_snapshot, senders
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(campaign_id) DO UPDATE SET
                list_id = excluded.list_id,
                campaign_name = excluded.campaign_name,
                list_name = excluded.list_name,
                created_at = excluded.created_at,
                created_by = excluded.created_by,
                leads_count = excluded.leads_count,
                filters_snapshot = excluded.filters_snapshot,
                sequence_snapshot = excluded.sequence_snapshot,
                senders = excluded.senders
            """,
            (
                int(campaign["campaignId"]),
                int(campaign["listId"]),
                campaign.get("campaignName") or "",
                campaign.get("listName") or "",
                campaign.get("createdAt") or datetime.now().isoformat(),
                created_by,
                int(campaign.get("leadsCount") or 0),
                _json_dump(filters_snapshot),
                _json_dump(sequence_snapshot),
                _json_dump(senders),
            ),
        )


def record_campaign_leads(
    campaign_id: int,
    lead_urls: list[str],
    created_at: str | None = None,
    db_path: str | Path = DB_PATH,
) -> int:
    init_db(db_path)
    timestamp = created_at or datetime.now().isoformat()
    rows = [
        (campaign_id, url.strip(), timestamp)
        for url in lead_urls
        if isinstance(url, str) and url.strip()
    ]
    if not rows:
        return 0

    with sqlite3.connect(db_path) as conn:
        conn.executemany(
            """
            INSERT OR IGNORE INTO campaign_leads (campaign_id, lead_linkedin_url, created_at)
            VALUES (?, ?, ?)
            """,
            rows,
        )
    return len(rows)


def get_recent_campaign_lead_urls(window_days: int, db_path: str | Path = DB_PATH) -> set[str]:
    init_db(db_path)
    if window_days <= 0:
        return set()

    cutoff = (datetime.now() - timedelta(days=window_days)).isoformat()
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT lead_linkedin_url FROM campaign_leads WHERE created_at >= ?",
            (cutoff,),
        ).fetchall()
    return {row[0] for row in rows}


def get_campaigns(db_path: str | Path = DB_PATH) -> pd.DataFrame:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        return pd.read_sql_query(
            """
            SELECT *
            FROM campaigns
            ORDER BY created_at DESC
            """,
            conn,
        )


def update_campaign_stats(
    campaign_id: int,
    status: str | None,
    stats: dict[str, Any],
    raw_stats: dict[str, Any],
    db_path: str | Path = DB_PATH,
) -> None:
    init_db(db_path)
    progress = stats.get("progressStats") or {}
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            UPDATE campaigns
            SET last_synced_at = ?,
                status = COALESCE(?, status),
                sent_count = ?,
                accepted_count = ?,
                replied_count = ?,
                total_users = ?,
                users_in_progress = ?,
                users_pending = ?,
                users_finished = ?,
                users_failed = ?,
                raw_stats_json = ?
            WHERE campaign_id = ?
            """,
            (
                datetime.now().isoformat(),
                status,
                stats.get("sent_count"),
                stats.get("accepted_count"),
                stats.get("replied_count"),
                progress.get("totalUsers"),
                progress.get("totalUsersInProgress"),
                progress.get("totalUsersPending"),
                progress.get("totalUsersFinished"),
                progress.get("totalUsersFailed"),
                _json_dump(raw_stats),
                campaign_id,
            ),
        )


def save_sequence_template(
    name: str,
    template: dict[str, Any],
    db_path: str | Path = DB_PATH,
) -> None:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Template name is required")

    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sequence_templates (
                name, msg1, msg1_fb, msg2, msg2_fb, msg3, msg3_fb, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                msg1 = excluded.msg1,
                msg1_fb = excluded.msg1_fb,
                msg2 = excluded.msg2,
                msg2_fb = excluded.msg2_fb,
                msg3 = excluded.msg3,
                msg3_fb = excluded.msg3_fb
            """,
            (
                clean_name,
                template.get("msg1", ""),
                template.get("msg1_fb", ""),
                template.get("msg2", ""),
                template.get("msg2_fb", ""),
                template.get("msg3", ""),
                template.get("msg3_fb", ""),
                datetime.now().isoformat(),
            ),
        )


def get_sequence_templates(db_path: str | Path = DB_PATH) -> pd.DataFrame:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        return pd.read_sql_query(
            """
            SELECT *
            FROM sequence_templates
            ORDER BY name
            """,
            conn,
        )


def get_sequence_template(name: str, db_path: str | Path = DB_PATH) -> dict[str, Any] | None:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT name, msg1, msg1_fb, msg2, msg2_fb, msg3, msg3_fb, created_at
            FROM sequence_templates
            WHERE name = ?
            """,
            (name,),
        ).fetchone()
    if not row:
        return None

    columns = ["name", "msg1", "msg1_fb", "msg2", "msg2_fb", "msg3", "msg3_fb", "created_at"]
    return dict(zip(columns, row))
