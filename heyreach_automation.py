#!/usr/bin/env python3
"""
HeyReach Campaign Automation Script
Public API v1: https://api.heyreach.io/api/public/
Workflow: Create List → Import Leads → Add to Campaign → Start Campaign
"""

import argparse
import csv
import json
import logging
import os
import time
from pathlib import Path
from typing import Dict, List, Optional
from datetime import datetime

import requests
from dotenv import load_dotenv
from tqdm import tqdm

# ================= CONFIG =================
load_dotenv()  # Загружаем HEYREACH_API_KEY из .env

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger("HeyReachAuto")

BASE_URL = "https://api.heyreach.io/api/public"
BATCH_SIZE = 50  # HeyReach Public API лимит на импорт
REQUEST_DELAY = 0.5  # Задержка между батчами
# ==========================================


class HeyReachClient:
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = BASE_URL
        # 🔧 Правильные заголовки для Public API
        self.headers = {
            "X-API-KEY": api_key,
            "Content-Type": "application/json",
            "Accept": "text/plain"  # HeyReach Public API ожидает text/plain
        }

    def _request(self, method: str, endpoint: str, payload: dict = None, max_retries: int = 3) -> dict:
        """Универсальный метод запросов"""
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        data = json.dumps(payload) if payload else None
        
        for attempt in range(max_retries):
            try:
                resp = requests.request(
                    method, url, 
                    headers=self.headers, 
                    data=data,
                    timeout=30
                )
                
                # Логируем ответы для отладки
                if resp.status_code >= 400:
                    logger.warning(f"HTTP {resp.status_code} | {endpoint} | {resp.text[:300]}")
                
                if resp.status_code == 401:
                    logger.error("❌ 401 Unauthorized — неверный API-ключ")
                    raise ValueError("Invalid API key")
                if resp.status_code == 403:
                    logger.error(f"❌ 403 Forbidden | {resp.text}")
                    raise ValueError(f"Forbidden: {resp.text}")
                
                resp.raise_for_status()
                
                # Public API может возвращать plain text или JSON
                try:
                    return resp.json() if resp.text.strip() else {}
                except json.JSONDecodeError:
                    # Если не JSON — возвращаем как есть
                    return {"raw_response": resp.text}
                    
            except requests.exceptions.RequestException as e:
                logger.warning(f"Request failed: {e}. Retry {attempt+1}/{max_retries}")
                if attempt == max_retries - 1:
                    raise
                time.sleep(2 ** attempt)
        return {}

    # 1. CreateEmptyList
    def create_list(self, name: str, list_type: str = "USER_LIST") -> dict:
        """Создаёт пустой список лидов"""
        payload = {"name": name, "type": list_type}
        logger.info(f"Creating list: {name}")
        return self._request("POST", "list/CreateEmptyList", payload)

    # 2. AddLeadsToListV2 (batched)
    def add_leads_to_list_v2(self, list_id: str, leads: List[dict]) -> dict:
        """Добавляет лидов в список (пакетно)"""
        payload = {"listId": list_id, "leads": leads}
        return self._request("POST", "list/AddLeadsToListV2", payload)

    # 3. AddLeadsToCampaignV2
    def add_leads_to_campaign_v2(self, campaign_id: str, leads: List[dict]) -> dict:
        """Добавляет лидов напрямую в кампанию"""
        payload = {"campaignId": campaign_id, "leads": leads}
        return self._request("POST", "campaigns/AddLeadsToCampaignV2", payload)

    # 4. Resume campaign (start)
    def resume_campaign(self, campaign_id: str) -> dict:
        """Запускает кампанию"""
        payload = {"campaignId": campaign_id}
        logger.info(f"Starting campaign: {campaign_id}")
        return self._request("POST", "campaigns/Resume", payload)

    # Helper: Get list ID by name (если нужно найти существующий)
    def get_list_by_name(self, name: str) -> Optional[str]:
        """Ищет список по имени, возвращает ID или None"""
        payload = {"name": name}  # или пустой, если GetAll возвращает все
        resp = self._request("POST", "list/GetAll", payload)
        lists = resp.get("data", []) if isinstance(resp, dict) else []
        for lst in lists:
            if lst.get("name") == name:
                return lst.get("id")
        return None


def parse_csv_leads(csv_path: Path) -> List[dict]:
    """Парсит CSV и приводит к формату HeyReach Public API"""
    leads = []
    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            # 🔧 Формат лида для HeyReach Public API
            lead = {
                "profileUrl": row.get("lead_linkedin_url", "").strip(),
                "firstName": row.get("lead_first_name", "").strip(),
                "lastName": row.get("lead_last_name", "").strip(),
                "companyName": row.get("lead_company", "").strip(),
                "location": row.get("lead_location", "").strip(),
                "headline": row.get("lead_headline", "").strip(),
                "email": row.get("lead_email", "").strip()
            }
            # HeyReach требует минимум profileUrl
            if lead["profileUrl"]:
                # Убираем пустые поля
                lead = {k: v for k, v in lead.items() if v}
                leads.append(lead)
    return leads


def batch_process(items: List, size: int):
    """Генератор для разбиения на батчи"""
    for i in range(0, len(items), size):
        yield items[i:i + size]


def main():
    parser = argparse.ArgumentParser(description="HeyReach Public API Automation")
    
    # API ключ: из аргумента или .env
    parser.add_argument("--api-key", default=os.getenv("HEYREACH_API_KEY"), 
                        help="HeyReach API Key (или задайте HEYREACH_API_KEY в .env)")
    parser.add_argument("--csv", required=True, help="Path to filtered CSV")
    
    # Режимы работы
    parser.add_argument("--mode", choices=["to-list", "to-campaign"], default="to-list",
                        help="'to-list' = создать список и импортировать, 'to-campaign' = добавить в существующую кампанию")
    
    # Для режима to-list
    parser.add_argument("--list-name", default="AutoImportList", help="Name for new list")
    
    # Для режима to-campaign
    parser.add_argument("--campaign-id", help="Campaign ID (required for to-campaign mode)")
    
    # Общие настройки
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE, help="Leads per API call")
    parser.add_argument("--delay", type=float, default=REQUEST_DELAY, help="Delay between batches (sec)")
    
    args = parser.parse_args()

    if not args.api_key:
        logger.error("❌ API key not provided. Use --api-key or set HEYREACH_API_KEY in .env")
        return

    client = HeyReachClient(api_key=args.api_key)
    leads = parse_csv_leads(Path(args.csv))
    
    if not leads:
        logger.error("No valid leads found in CSV (need lead_linkedin_url)")
        return

    logger.info(f"Loaded {len(leads)} leads. Processing in batches of {args.batch_size}...")

    try:
        if args.mode == "to-campaign":
            if not args.campaign_id:
                logger.error("❌ --campaign-id is required for to-campaign mode")
                return
                
            logger.info(f"Adding {len(leads)} leads to campaign: {args.campaign_id}")
            for batch in tqdm(batch_process(leads, args.batch_size), desc="Adding to campaign"):
                resp = client.add_leads_to_campaign_v2(args.campaign_id, batch)
                logger.debug(f"Batch response: {resp}")
                time.sleep(args.delay)
            logger.info(f"✅ Successfully added {len(leads)} leads to campaign {args.campaign_id}")
            
        else:  # mode == "to-list"
            # 1. Create list
            list_resp = client.create_list(args.list_name)
            logger.info(f"Create list response: {list_resp}")
            
            # 🔍 Извлекаем listId из ответа (формат зависит от HeyReach)
            list_id = (list_resp.get("id") or 
                      list_resp.get("data", {}).get("id") or
                      list_resp.get("listId") or
                      list_resp.get("raw_response"))
            
            if not list_id:
                logger.error(f"❌ Could not extract listId from response: {list_resp}")
                return
            logger.info(f"✅ List created: {list_id}")

            # 2. Import leads to list
            logger.info(f"Importing {len(leads)} leads to list {list_id}")
            for batch in tqdm(batch_process(leads, args.batch_size), desc="Importing to list"):
                resp = client.add_leads_to_list_v2(list_id, batch)
                logger.debug(f"Batch response: {resp}")
                time.sleep(args.delay)
            logger.info(f"✅ Successfully imported {len(leads)} leads to list {list_id}")
            
            print(f"\n📋 List ID: {list_id}")
            print(f"💡 Теперь добавьте этот список в кампанию через UI или используйте:")
            print(f"   python {Path(__file__).name} --csv new_leads.csv --mode to-campaign --campaign-id YOUR_CAMPAIGN_ID")

    except Exception as e:
        logger.error(f"❌ Automation failed: {e}")
        raise


if __name__ == "__main__":
    main()