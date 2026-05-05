"""
Export HeyReach conversations to CSV.
Supports multiple sender accounts from LINKEDIN_ACCOUNTS env var.

Usage:
    python export_conversations.py                          # все аккаунты
    python export_conversations.py --account 111111         # по ID
    python export_conversations.py --account "Ivan Ivanov"  # по имени
    python export_conversations.py --debug                  # с отладкой
    python export_conversations.py --unique-leads           # 1 строка = 1 лид
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

import httpx
from dotenv import load_dotenv

# ================= CONFIG =================
BASE_URL = "https://api.heyreach.io/api/public"
CONVERSATIONS_ENDPOINT = "inbox/GetConversationsV2"
RATE_LIMIT_PER_MIN = 300
PAGE_LIMIT = 100
MAX_PAGES = 500  # Safety limit per account
# ==========================================


def load_env_config() -> tuple[str, List[Dict[str, Any]]]:
    """Load API key and LinkedIn accounts from .env"""
    load_dotenv()
    
    api_key = os.getenv("HEYREACH_API_KEY")
    if not api_key:
        raise SystemExit("❌ HEYREACH_API_KEY not found in .env or environment")
    
    raw_accounts = os.getenv("LINKEDIN_ACCOUNTS", "[]")
    
    # 🔧 Robust JSON parsing: handle single quotes, trailing commas, etc.
    try:
        # Try standard JSON first
        accounts = json.loads(raw_accounts)
    except json.JSONDecodeError:
        # Fallback: try to fix common issues
        fixed = raw_accounts.replace("'", '"').replace(",]", "]").replace(",}", "}")
        try:
            accounts = json.loads(fixed)
        except json.JSONDecodeError as e:
            raise SystemExit(f"❌ Failed to parse LINKEDIN_ACCOUNTS: {e}\nRaw: {raw_accounts[:200]}")
    
    if not isinstance(accounts, list):
        raise SystemExit(f"❌ LINKEDIN_ACCOUNTS must be a JSON list, got {type(accounts)}")
    
    # Validate structure
    valid_accounts = []
    for acc in accounts:
        if isinstance(acc, dict) and "id" in acc:
            valid_accounts.append(acc)
        else:
            print(f"⚠️ Skipping invalid account entry: {acc}")
    
    if not valid_accounts:
        raise SystemExit("❌ No valid accounts found in LINKEDIN_ACCOUNTS")
    
    return api_key, valid_accounts


def resolve_account(accounts: List[Dict[str, Any]], selector: Optional[str]) -> Optional[Dict[str, Any]]:
    """Find account by ID (int) or name (string)"""
    if not selector:
        return None
    
    # Try parse as integer ID
    try:
        selector_id = int(selector)
        for acc in accounts:
            if acc.get("id") == selector_id:
                return acc
        print(f"⚠️ Account with id={selector_id} not found in LINKEDIN_ACCOUNTS")
        return None
    except ValueError:
        pass
    
    # Try match by name (case-insensitive, partial)
    selector_lower = selector.lower().strip()
    for acc in accounts:
        name = acc.get("name", "")
        if selector_lower in name.lower():
            print(f"✅ Matched account by name: '{name}' (id={acc['id']})")
            return acc
    
    print(f"⚠️ No account matches selector: '{selector}'")
    print(f"💡 Available accounts: {[a.get('name') or f'id={a.get('id')}' for a in accounts]}")
    return None


class RateLimiter:
    def __init__(self, limit: int, window_sec: int = 60):
        self.limit = limit
        self.window = window_sec
        self.timestamps: List[float] = []
        self._lock = asyncio.Lock()

    async def acquire(self):
        async with self._lock:
            now = time.time()
            self.timestamps = [t for t in self.timestamps if now - t < self.window]
            if len(self.timestamps) >= self.limit:
                wait = self.window - (now - self.timestamps[0]) + 0.1
                await asyncio.sleep(wait)
            self.timestamps.append(time.time())


async def fetch_conversations_for_account(
    client: httpx.AsyncClient,
    api_key: str,
    rate_limiter: RateLimiter,
    account_id: int,
    account_name: str,
    debug: bool = False,
) -> List[Dict[str, Any]]:
    """Fetch all conversations for a single LinkedIn account"""
    headers = {
        "X-API-KEY": api_key,
        "Content-Type": "application/json",
    }
    
    all_conversations: List[Dict[str, Any]] = []
    seen_conv_ids: Set[str] = set()
    offset = 0
    page = 0
    
    if debug:
        print(f"\n🔍 Fetching for account: {account_name} (id={account_id})")
    
    while page < MAX_PAGES:
        await rate_limiter.acquire()
        
        payload = {
            "filters": {
                "linkedInAccountIds": [account_id],
                "campaignIds": [],
                "searchString": "",
                "leadLinkedInId": "",
                "leadProfileUrl": "",
                "tags": [],
                "seen": None,
            },
            "offset": offset,
            "limit": PAGE_LIMIT,
        }
        
        response = await client.post(
            f"{BASE_URL}/{CONVERSATIONS_ENDPOINT}",
            headers=headers,
            json=payload,
            timeout=30
        )
        response.raise_for_status()
        data = response.json()
        
        items = data.get("items", [])
        total_count = data.get("totalCount", "unknown")
        
        if debug:
            print(f"   📄 Page {page+1}: offset={offset}, got {len(items)} items, totalCount={total_count}")
        
        if not items:
            break
        
        # Deduplicate by conversation_id (HeyReach may return overlaps)
        for item in items:
            conv_id = item.get("id")
            if conv_id and conv_id not in seen_conv_ids:
                seen_conv_ids.add(conv_id)
                all_conversations.append(item)
        
        if len(items) < PAGE_LIMIT:
            if debug:
                print(f"   ✅ Last page reached")
            break
        
        offset += PAGE_LIMIT
        page += 1
        
        # Progress indicator
        if debug and page % 5 == 0:
            print(f"   📊 Progress: {len(all_conversations)} conversations loaded...")
    
    if debug:
        print(f"   🎯 Final: {len(all_conversations)} unique conversations for {account_name}")
    
    return all_conversations


def format_messages(messages: List[Dict[str, Any]]) -> str:
    """Convert messages to single-line readable format"""
    if not messages:
        return ""
    parts = []
    for msg in messages:
        sender = "ME" if msg.get("sender") == "ME" else "THEM"
        body = (msg.get("body") or msg.get("text") or "").strip().replace("\n", " ")
        ts = msg.get("createdAt", "")
        if ts and "T" in ts:
            ts = ts.split("T")[0]  # Keep only date
        parts.append(f"[{ts}] {sender}: {body}" if ts else f"{sender}: {body}")
    return " | ".join(parts)


def extract_row(conv: Dict[str, Any], sender_account: Dict[str, Any]) -> Dict[str, Any]:
    """Flatten conversation + sender info into CSV row"""
    profile = conv.get("correspondentProfile") or {}
    
    return {
        # Sender info
        "sender_id": sender_account.get("id", ""),
        "sender_name": sender_account.get("name", ""),
        
        # Lead profile (from correspondentProfile)
        "lead_linkedin_url": profile.get("profileUrl", ""),
        "lead_linkedin_id": profile.get("linkedin_id", ""),
        "lead_first_name": profile.get("firstName", ""),
        "lead_last_name": profile.get("lastName", ""),
        "lead_position": profile.get("position", ""),
        "lead_location": profile.get("location", ""),
        "lead_company": profile.get("companyName", ""),
        "lead_headline": profile.get("headline", ""),
        "lead_email": profile.get("emailAddress", ""),
        
        # Conversation metadata
        "conversation_id": conv.get("id", ""),
        "last_message_at": conv.get("lastMessageAt", ""),
        "last_message_text": (conv.get("lastMessageText") or "").replace("\n", " "),
        "last_message_sender": "ME" if conv.get("lastMessageSender") == "ME" else "THEM",
        "total_messages": conv.get("totalMessages", 0),
        
        # Full message history
        "messages_text": format_messages(conv.get("messages", [])),
    }


async def main():
    parser = argparse.ArgumentParser(description="Export HeyReach conversations")
    parser.add_argument("--output", default="heyreach_export.csv", help="Output CSV path")
    parser.add_argument("--account", help="Filter by account ID or name (e.g., 111111 or 'Ivan Ivanov')")
    parser.add_argument("--unique-leads", action="store_true", help="Keep only 1 row per lead (latest message)")
    parser.add_argument("--debug", action="store_true", help="Enable verbose debug output")
    args = parser.parse_args()
    
    # Load config
    api_key, all_accounts = load_env_config()
    
    # Resolve target account(s)
    if args.account:
        target = resolve_account(all_accounts, args.account)
        if not target:
            raise SystemExit("❌ Could not resolve target account. Use --debug to see available options.")
        accounts_to_process = [target]
    else:
        accounts_to_process = all_accounts
        print(f"📋 Will process {len(accounts_to_process)} accounts from LINKEDIN_ACCOUNTS")
    
    rate_limiter = RateLimiter(RATE_LIMIT_PER_MIN)
    all_conversations: List[tuple[Dict, Dict]] = []  # (conv, sender_account)
    
    async with httpx.AsyncClient(timeout=60) as client:
        for acc in accounts_to_process:
            convs = await fetch_conversations_for_account(
                client, api_key, rate_limiter,
                account_id=acc["id"],
                account_name=acc.get("name", str(acc["id"])),
                debug=args.debug
            )
            # Pair each conversation with its sender account for CSV
            all_conversations.extend((conv, acc) for conv in convs)
    
    print(f"\n✅ Total conversations loaded: {len(all_conversations)}")
    
    # Optional: deduplicate by lead profile URL (keep latest message)
    if args.unique_leads:
        seen_leads: Dict[str, tuple[Dict, Dict]] = {}
        for conv, sender in all_conversations:
            profile_url = (conv.get("correspondentProfile") or {}).get("profileUrl", "")
            if not profile_url:
                continue
            last_ts = conv.get("lastMessageAt", "")
            # Keep the conversation with the most recent message
            if profile_url not in seen_leads or last_ts > seen_leads[profile_url][0].get("lastMessageAt", ""):
                seen_leads[profile_url] = (conv, sender)
        all_conversations = list(seen_leads.values())
        print(f"🗑️ After --unique-leads: {len(all_conversations)} unique leads")
    
    # Build rows
    rows = [extract_row(conv, sender) for conv, sender in all_conversations]
    
    # Write CSV
    output_path = Path(args.output)
    fieldnames = [
        "sender_id", "sender_name",
        "lead_linkedin_url", "lead_linkedin_id", "lead_first_name", "lead_last_name",
        "lead_position", "lead_location", "lead_company", "lead_headline", "lead_email",
        "conversation_id", "last_message_at", "last_message_text", "last_message_sender", "total_messages",
        "messages_text",
    ]
    
    with output_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        writer.writerows(rows)
    
    print(f"📊 Exported {len(rows)} rows to {output_path.resolve()}")
    
    # Quick stats
    if rows:
        replied = sum(1 for r in rows if r["last_message_sender"] == "THEM")
        print(f"📈 Reply rate: {replied}/{len(rows)} ({100*replied/len(rows):.1f}%)")


if __name__ == "__main__":
    asyncio.run(main())