"""
HeyReach Campaign Pipeline
==========================
Входной CSV формат (поля из getConversationsV2 + гео-обогащение):
  sender_id, sender_name, lead_linkedin_url, lead_linkedin_id,
  lead_first_name, lead_last_name, lead_position, lead_location,
  lead_company, lead_headline, lead_email, conversation_id,
  last_message_at, last_message_text, last_message_sender,
  total_messages, messages_text, country_code, country_name,
  region, city, location_status

Config:
  .streamlit/secrets.toml or config.toml with heyreach_api_key and linkedin_accounts
"""

import os
import sys
import time
import json
import logging
import requests
import pandas as pd
from datetime import datetime
import toml


class ConfigError(RuntimeError):
    """Raised when HeyReach TOML configuration is missing or invalid."""


_CONFIG_CACHE: tuple[str, list[dict], list[int]] | None = None

# ─────────────────────────────────────────────
#  КОНФИГУРАЦИЯ
# ─────────────────────────────────────────────

def parse_linkedin_accounts(accounts_raw: str) -> list[dict]:
    if not accounts_raw or not accounts_raw.strip():
        return []

    try:
        accounts = json.loads(accounts_raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"Ошибка парсинга LINKEDIN_ACCOUNTS: {e}") from e

    parsed = []
    for acc in accounts:
        if not isinstance(acc, dict):
            continue
        if "id" not in acc:
            continue

        try:
            parsed.append({
                "id": int(acc["id"]),
                "name": str(acc.get("name", "")).strip(),
            })
        except (ValueError, TypeError):
            continue

    return parsed


def load_config():
    # Try secrets.toml first (for Streamlit Cloud), then config.toml
    secrets_path = os.path.join(os.path.dirname(__file__), ".streamlit", "secrets.toml")
    config_path = os.path.join(os.path.dirname(__file__), "config.toml")

    config_file = secrets_path if os.path.exists(secrets_path) else config_path

    if not os.path.exists(config_file):
        raise ConfigError(f"TOML config not found: {config_file}")

    with open(config_file, "r", encoding="utf-8") as f:
        config = toml.load(f)

    api_key = config.get("heyreach_api_key", "").strip()
    if not api_key:
        raise ConfigError(f"heyreach_api_key not found in {config_file}")

    accounts = config.get("linkedin_accounts", [])
    if not accounts:
        raise ConfigError(f"linkedin_accounts not found or empty in {config_file}")

    account_ids = [acc["id"] for acc in accounts]

    return api_key, accounts, account_ids


def load_optional_config() -> dict:
    secrets_path = os.path.join(os.path.dirname(__file__), ".streamlit", "secrets.toml")
    config_path = os.path.join(os.path.dirname(__file__), "config.toml")
    config_file = secrets_path if os.path.exists(secrets_path) else config_path
    if not os.path.exists(config_file):
        return {}
    with open(config_file, "r", encoding="utf-8") as f:
        return toml.load(f)


def get_config(force_reload: bool = False) -> tuple[str, list[dict], list[int]]:
    global _CONFIG_CACHE
    if force_reload or _CONFIG_CACHE is None:
        _CONFIG_CACHE = load_config()
    return _CONFIG_CACHE


def get_api_key() -> str:
    return get_config()[0]


def get_linkedin_accounts() -> list[dict]:
    return get_config()[1]


def get_account_ids() -> list[int]:
    return get_config()[2]


def get_geonames_username() -> str:
    return str(load_optional_config().get("geonames_username", "") or "").strip()


def load_linkedin_accounts() -> list[dict]:
    try:
        return get_linkedin_accounts()
    except Exception as e:
        logging.warning(f"Ошибка загрузки TOML config: {e}")
        return []


API_KEY = None
LINKEDIN_ACCOUNTS: list[dict] = []
ACCOUNT_IDS: list[int] = []

BASE_URL  = "https://api.heyreach.io/api/public"
CSV_PATH  = "filtered_leads.csv"

_TS           = datetime.now().strftime("%Y-%m-%d %H:%M")
CAMPAIGN_NAME = f"Auto Campaign — {_TS}"
LIST_NAME     = f"Auto List — {_TS}"

# ── Тексты sequence ───────────────────────────────────────────────────────────
# Персонализация: {FIRST_NAME} (не {{firstName}})
# fallbackMessage обязателен когда используется {FIRST_NAME}

MSG_1      = "Hi {FIRST_NAME}, I came across your profile and would love to connect!"
MSG_1_FB   = "Hi there, I came across your profile and would love to connect!"

MSG_2      = "Hi {FIRST_NAME}, thanks for connecting! Would love to explore how we might work together."
MSG_2_FB   = "Hi there, thanks for connecting! Would love to explore how we might work together."

MSG_3      = "Hi {FIRST_NAME}, just following up in case my last message got buried!"
MSG_3_FB   = "Hi there, just following up in case my last message got buried!"

# ── Расписание ────────────────────────────────────────────────────────────────
SCHEDULE_TIMEZONE = "Europe/Amsterdam"
SCHEDULE_START    = "09:00:00"
SCHEDULE_END      = "18:00:00"

# ─────────────────────────────────────────────
#  Логирование
# ─────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────────
#  HTTP-клиент
# ─────────────────────────────────────────────

def check_list_details(list_id: int) -> None:
    res = _get("/list/GetById", {"listId": list_id})
    log.info(f"📋 Полный ответ GetById:\n{json.dumps(res, indent=2, ensure_ascii=False)}")
    lst_type = res.get("type") or res.get("listType") or "UNKNOWN"
    log.info(f"  → Type: {lst_type} (должен быть USER_LIST или аналог)")

def _headers() -> dict:
    return {"X-API-KEY": get_api_key(), "Content-Type": "application/json"}

def _post(path: str, body: dict, retries: int = 3) -> dict:
    url = f"{BASE_URL}{path}"
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            r = requests.post(url, headers=_headers(), json=body, timeout=30, allow_redirects=False)
            
            if r.status_code in (301, 302, 303, 307, 308):
                new_url = r.headers.get("Location")
                log.warning(f"Редирект {r.status_code} → {new_url}. Повторяем по новому URL")
                r = requests.post(new_url, headers=_headers(), json=body, timeout=30, allow_redirects=False)

            if r.status_code == 429:
                wait = int(r.headers.get("Retry-After", 15))
                log.warning(f"Rate limit — ждём {wait}s (попытка {attempt})")
                time.sleep(wait)
                continue
            if not r.ok:
                log.error(f"API {r.status_code} {path}: {r.text[:800]}")
                raise requests.HTTPError(f"{r.status_code}", response=r)
            return r.json() if r.content else {}
        except requests.HTTPError as e:
            last_err = e
            if attempt < retries: time.sleep(2 ** attempt)
            else: raise
        except requests.RequestException as e:
            last_err = e
            if attempt < retries: time.sleep(2 ** attempt)
            else: raise
    raise RuntimeError(f"Запрос {path} провалился после {retries} попыток") from last_err


def _get(path: str, params: dict = None) -> dict:
    url = f"{BASE_URL}{path}"
    r = requests.get(url, headers=_headers(), params=params, timeout=30)
    if not r.ok:
        log.error(f"API {r.status_code} {path}: {r.text[:800]}")
        r.raise_for_status()
    return r.json() if r.content else {}


def _campaign_payload(raw: dict) -> dict:
    items = raw.get("items")
    if isinstance(items, list) and items:
        return items[0]
    return raw


def _first_int(payload: dict, keys: list[str]) -> int | None:
    for key in keys:
        value = payload.get(key)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                continue
    return None


def get_campaign_status(campaign_id: int) -> dict:
    raw = _get("/campaign/GetById", {"campaignId": campaign_id})
    campaign = _campaign_payload(raw)
    return {
        "campaign_id": campaign.get("id") or campaign_id,
        "name": campaign.get("name"),
        "status": campaign.get("status"),
        "progressStats": campaign.get("progressStats") or {},
        "raw": raw,
    }


def get_campaign_stats(campaign_id: int) -> dict:
    status_payload = get_campaign_status(campaign_id)
    raw = status_payload["raw"]
    campaign = _campaign_payload(raw)
    progress = campaign.get("progressStats") or {}
    stats_source = {
        **campaign,
        **progress,
        **(campaign.get("performanceStats") or {}),
        **(campaign.get("stats") or {}),
    }

    return {
        "status": status_payload.get("status"),
        "sent_count": _first_int(stats_source, ["sentCount", "sent", "totalSent", "messagesSent"]),
        "accepted_count": _first_int(stats_source, ["acceptedCount", "accepted", "connectionsAccepted", "totalAccepted"]),
        "replied_count": _first_int(stats_source, ["repliedCount", "replies", "replyCount", "totalReplies"]),
        "progressStats": progress,
        "raw": raw,
    }


# ─────────────────────────────────────────────
#  Шаг 1 — Чтение CSV
# ─────────────────────────────────────────────

def _val(row: pd.Series, *cols: str) -> str | None:
    for col in cols:
        if col in row.index and pd.notna(row[col]) and str(row[col]).strip():
            return str(row[col]).strip()
    return None


def normalize_linkedin_url(url: str) -> str | None:
    if not url: return None
    url = url.strip().rstrip("/")
    if not url.startswith("https://"):
        url = "https://" + url.lstrip("http://")
    if "linkedin.com/in/" not in url:
        return None
    if "www.linkedin.com" not in url:
        url = url.replace("linkedin.com", "www.linkedin.com")
    return url + "/"


def row_to_lead(row: pd.Series) -> dict | None:
    raw_url = _val(row, "lead_linkedin_url")
    url = normalize_linkedin_url(raw_url)
    if not url:
        log.warning(f"Пропускаем — невалидный URL: {raw_url}")
        return None

    lead = {"profileUrl": url}

    optional = {
        "firstName":    _val(row, "lead_first_name"),
        "lastName":     _val(row, "lead_last_name"),
        "position":     _val(row, "lead_position"),
        "companyName":  _val(row, "lead_company"),
        "emailAddress": _val(row, "lead_email"),
        "location":     ", ".join(p for p in [_val(row, "city"), _val(row, "region"), _val(row, "country_name")] if p) or _val(row, "lead_location") or None,
    }
    for k, v in optional.items():
        if v:
            lead[k] = v

    return lead


def load_leads_from_csv(path: str) -> list[dict]:
    if not os.path.exists(path):
        log.error(f"❌ CSV не найден: {path}")
        sys.exit(1)

    df = pd.read_csv(path, encoding="utf-8-sig")
    df.columns = df.columns.str.strip().str.lower()
    log.info(f"CSV: {len(df)} строк | колонки: {list(df.columns)}")

    leads, skipped = [], 0
    for _, row in df.iterrows():
        lead = row_to_lead(row)
        if lead:
            leads.append(lead)
        else:
            skipped += 1

    log.info(f"Готово к загрузке: {len(leads)} лидов (пропущено: {skipped})")
    return leads


# ─────────────────────────────────────────────
#  Шаг 2 — CreateEmptyList
# ─────────────────────────────────────────────

def create_empty_list(name: str) -> int:
    log.info(f"CreateEmptyList: '{name}'")
    res = _post("/list/CreateEmptyList", {"name": name, "type": "USER_LIST"})
    list_id = res.get("listId") or res.get("id") or res.get("Id")
    if not list_id:
        raise ValueError(f"Нет listId в ответе: {res}")
    log.info(f"  → listId = {list_id}")
    return int(list_id)


# ─────────────────────────────────────────────
#  Шаг 3 — AddLeadsToList
# ─────────────────────────────────────────────

def add_leads_to_list(list_id: int, leads: list[dict], batch_size: int = 100) -> None:
    total = len(leads)
    log.info(f"AddLeadsToList: {total} лидов → listId={list_id}")
    
    if leads:
        log.info(f"📤 Пример payload первого лида: {json.dumps(leads[0], ensure_ascii=False)}")
        
    for i in range(0, total, batch_size):
        batch = leads[i : i + batch_size]
        res = _post("/list/AddLeadsToList", {"listId": list_id, "leads": batch})
        
        added = res if isinstance(res, int) else res.get("successCount", res.get("added", 0))
        log.info(f"  📦 Ответ API: {added} успешно добавлено")
        if added == 0:
            log.warning("  ⚠️ 0 лидов. Проверьте, что URL начинается с https://www.linkedin.com/in/ и заканчивается на /")
        time.sleep(0.5)


# ─────────────────────────────────────────────
#  Шаг 4 — Create Campaign
# ─────────────────────────────────────────────

def create_campaign(name: str, list_id: int, account_ids: list[int]) -> int:
    log.info(f"CreateCampaign: '{name}' | accounts={account_ids}")
    res = _post("/campaign/Create", {
        "name": name,
        "linkedInUserListId": list_id,
        "linkedInAccountIds": account_ids,
        "excludeContactedFromOtherCampaigns": True,
        "excludeHasOtherAccConversations": False,
    })
    campaign_id = res.get("campaignId") or res.get("id")
    if not campaign_id:
        raise ValueError(f"Нет campaignId в ответе: {res}")
    log.info(f"  → campaignId = {campaign_id}")
    return int(campaign_id)


def update_campaign_settings(
    campaign_id: int,
    name: str,
    list_id: int,
    exclude_contacted_from_other_campaigns: bool = True,
    exclude_has_other_acc_conversations: bool = False,
    exclude_contacted_from_sender_in_other_campaign: bool = False,
    exclude_list_id: int | None = None,
) -> None:
    """
    Обновляет общие настройки кампании: имя, список лидов и опции исключения.
    Нельзя вызывать на ACTIVE или COMPLETED кампаниях.
    Если кампания была в SCHEDULED, она вернётся в DRAFT.
    """
    log.info(f"UpdateCampaignSettings: campaignId={campaign_id} | name='{name}'")
    
    body = {
        "campaignId": campaign_id,
        "name": name,
        "linkedInUserListId": list_id,
        "excludeContactedFromOtherCampaigns": exclude_contacted_from_other_campaigns,
        "excludeHasOtherAccConversations": exclude_has_other_acc_conversations,
        "excludeContactedFromSenderInOtherCampaign": exclude_contacted_from_sender_in_other_campaign,
    }
    
    if exclude_list_id is not None:
        body["excludeListId"] = exclude_list_id
    
    _post("/campaign/UpdateSettings", body)
    log.info("  → настройки кампании обновлены ✓")


# ─────────────────────────────────────────────
#  Шаг 5 — UpdateSequence
# ─────────────────────────────────────────────

def _end(delay: int, unit: str) -> dict:
    """END нода — delay и unit обязательны."""
    return {"nodeType": "END", "actionDelay": delay, "actionDelayUnit": unit}


def _message(text: str, fallback: str, delay: int, unit: str, conditional_node: dict, unconditional_node: dict) -> dict:
    return {
        "nodeType": "MESSAGE",
        "actionDelay": delay,
        "actionDelayUnit": unit,
        "payload": {
            "messages": [text],
            "fallbackMessage": fallback,
        },
        "conditionalNode":   conditional_node,
        "unconditionalNode": unconditional_node,
    }


def build_sequence() -> dict:
    # Собираем только непустые сообщения в порядке приоритета
    messages = []
    if MSG_1.strip():
        messages.append(("MSG_1", MSG_1, MSG_1_FB, 3, "HOUR"))
    if MSG_2.strip():
        messages.append(("MSG_2", MSG_2, MSG_2_FB, 3, "DAY"))
    if MSG_3.strip():
        messages.append(("MSG_3", MSG_3, MSG_3_FB, 3, "DAY"))

    # Если нет сообщений, создаем простую sequence только с connection request
    if not messages:
        sequence = {
            "nodeType": "CONNECTION_REQUEST",
            "actionDelay": 0,
            "actionDelayUnit": "HOUR",
            "payload": {
                "messages": [""],  # Пустое сообщение или можно убрать
                "fallbackMessage": "",
                "toBeWithdrawnAfterDays": None,
            },
            "conditionalNode": _end(0, "HOUR"),
            "unconditionalNode": _end(31, "DAY"),
        }
        log.info(f"Sequence (no messages):\n{json.dumps(sequence, indent=2, ensure_ascii=False)}")
        return sequence

    # Строим цепочку сообщений от последнего к первому
    current_node = _end(31, "DAY")  # Конечный узел по умолчанию

    # Обрабатываем сообщения в обратном порядке
    for i in range(len(messages) - 1, -1, -1):
        name, text, fallback, delay, unit = messages[i]

        # Для последнего сообщения в цепочке
        if i == len(messages) - 1:
            if name == "MSG_3":
                unconditional_node = _end(4, "DAY")
            else:
                unconditional_node = _end(31, "DAY")
        else:
            unconditional_node = current_node

        current_node = _message(
            text=text, fallback=fallback,
            delay=delay, unit=unit,
            conditional_node=_end(0, "HOUR"),
            unconditional_node=unconditional_node,
        )

    # Определяем первое сообщение для connection request
    first_msg_name, first_msg_text, first_msg_fallback, _, _ = messages[0]

    sequence = {
        "nodeType": "CONNECTION_REQUEST",
        "actionDelay": 0,
        "actionDelayUnit": "HOUR",
        "payload": {
            "messages": [first_msg_text] if first_msg_text else [""],
            "fallbackMessage": first_msg_fallback if first_msg_fallback else "",
            "toBeWithdrawnAfterDays": None,
        },
        "conditionalNode": current_node,
        "unconditionalNode": _end(31, "DAY"),
    }

    log.info(f"Sequence ({len(messages)} messages):\n{json.dumps(sequence, indent=2, ensure_ascii=False)}")
    return sequence


def update_sequence(campaign_id: int, sequence: dict) -> None:
    log.info(f"UpdateSequence: campaignId={campaign_id}")
    _post("/campaign/UpdateSequence", {"campaignId": campaign_id, "sequence": sequence})
    log.info("  → sequence обновлён ✓")


# ─────────────────────────────────────────────
#  Шаг 6 — UpdateSchedule
# ─────────────────────────────────────────────

def update_schedule(
    campaign_id: int,
    timezone: str = SCHEDULE_TIMEZONE,
    start_time: str = SCHEDULE_START,
    end_time: str = SCHEDULE_END,
) -> None:
    log.info(f"UpdateSchedule: campaignId={campaign_id} | {start_time}–{end_time} {timezone}")
    _post("/campaign/UpdateSchedule", {
        "campaignId": campaign_id,
        "schedule": {
            "dailyStartTime":   start_time,
            "dailyEndTime":     end_time,
            "timeZoneId":       timezone,
            "enabledMonday":    True,
            "enabledTuesday":   True,
            "enabledWednesday": True,
            "enabledThursday":  True,
            "enabledFriday":    True,
            "enabledSaturday":  False,
            "enabledSunday":    False,
        },
    })
    log.info("  → расписание обновлено ✓")


def check_list_status(list_id: int) -> None:
    """Показывает реальное распределение лидов в списке."""
    res = _get(f"/list/GetById", {"listId": list_id})
    stats = res.get("leadStats", {})
    log.info(f"📊 Статус списка {list_id}:")
    log.info(f"  Total: {stats.get('total', 0)} | Valid: {stats.get('valid', 0)} | "
             f"Processing: {stats.get('processing', 0)} | Invalid: {stats.get('invalid', 0)} | "
             f"Skipped: {stats.get('skipped', 0)}")


# ─────────────────────────────────────────────
#  Шаг 8 — AddLeadsToCampaignV2 (отложенный пуш)
# ─────────────────────────────────────────────

def add_leads_to_campaign_v2(campaign_id: int, leads: list[dict], batch_size: int = 100) -> None:
    total = len(leads)
    log.info(f"AddLeadsToCampaignV2: {total} лидов → campaignId={campaign_id}")
    for i in range(0, total, batch_size):
        batch = leads[i : i + batch_size]
        _post("/campaign/AddLeadsToCampaignV2", {
            "campaignId": campaign_id,
            "leads": [{"profileUrl": l["profileUrl"]} for l in batch],
        })
        log.info(f"  → добавлено {min(i + batch_size, total)}/{total}")
        time.sleep(0.5)


# ─────────────────────────────────────────────
#  MAIN PIPELINE
# ─────────────────────────────────────────────

def run_pipeline(csv_path: str = CSV_PATH, account_ids: list[int] | None = None) -> dict:
    if account_ids is None:
        account_ids = get_account_ids()

    log.info("=" * 60)
    log.info("HEYREACH CAMPAIGN PIPELINE STARTED")
    log.info(f"Accounts: {account_ids} | CSV: {csv_path}")
    log.info("=" * 60)

    leads = load_leads_from_csv(csv_path)
    if not leads:
        log.error("Нет лидов. Проверьте CSV.")
        sys.exit(1)

    list_id = create_empty_list(LIST_NAME)
    check_list_details(list_id)
    add_leads_to_list(list_id, leads)
    check_list_status(list_id)
    
    campaign_id = create_campaign(CAMPAIGN_NAME, list_id, account_ids)
    
    # 👈 НОВЫЙ ШАГ: обновляем настройки кампании
    update_campaign_settings(
        campaign_id=campaign_id,
        name=CAMPAIGN_NAME,
        list_id=list_id,
        exclude_contacted_from_other_campaigns=True,   # пропускать лидов из других кампаний
        exclude_has_other_acc_conversations=False,     # не пропускать лидов с диалогами от других аккаунтов
        exclude_contacted_from_sender_in_other_campaign=False,
    )
    
    update_sequence(campaign_id, build_sequence())
    update_schedule(campaign_id)

    log.info("=" * 60)
    log.info(f"✅ DONE — campaignId={campaign_id} | listId={list_id} | leads={len(leads)}")
    log.info("=" * 60)

    result = {
        "campaignId":   campaign_id,
        "listId":       list_id,
        "leadsCount":   len(leads),
        "campaignName": CAMPAIGN_NAME,
        "listName":     LIST_NAME,
        "createdAt":    datetime.now().isoformat(),
    }
    with open("pipeline_result.json", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    log.info("Результат → pipeline_result.json")
    return result


def run_pipeline_custom(
    csv_path: str,
    campaign_name: str,
    list_name: str,
    msg1: str,
    msg1_fb: str,
    msg2: str,
    msg2_fb: str,
    msg3: str,
    msg3_fb: str,
    timezone: str,
    start_time: str,
    end_time: str,
    exclude_contacted: bool,
    exclude_other_acc: bool,
    exclude_sender: bool,
    account_ids: list[int] | None = None,
) -> dict:
    global CAMPAIGN_NAME, LIST_NAME, MSG_1, MSG_1_FB, MSG_2, MSG_2_FB, MSG_3, MSG_3_FB, SCHEDULE_TIMEZONE, SCHEDULE_START, SCHEDULE_END
    
    # Временно переопределяем глобалы
    old_campaign_name = CAMPAIGN_NAME
    old_list_name = LIST_NAME
    old_msg1 = MSG_1
    old_msg1_fb = MSG_1_FB
    old_msg2 = MSG_2
    old_msg2_fb = MSG_2_FB
    old_msg3 = MSG_3
    old_msg3_fb = MSG_3_FB
    old_timezone = SCHEDULE_TIMEZONE
    old_start = SCHEDULE_START
    old_end = SCHEDULE_END
    
    CAMPAIGN_NAME = campaign_name
    LIST_NAME = list_name
    MSG_1 = msg1
    MSG_1_FB = msg1_fb
    MSG_2 = msg2
    MSG_2_FB = msg2_fb
    MSG_3 = msg3
    MSG_3_FB = msg3_fb
    SCHEDULE_TIMEZONE = timezone
    SCHEDULE_START = start_time
    SCHEDULE_END = end_time
    
    try:
        result = run_pipeline(csv_path, account_ids=account_ids)
        # Обновляем настройки кампании с кастомными
        update_campaign_settings(
            campaign_id=result['campaignId'],
            name=campaign_name,
            list_id=result['listId'],
            exclude_contacted_from_other_campaigns=exclude_contacted,
            exclude_has_other_acc_conversations=exclude_other_acc,
            exclude_contacted_from_sender_in_other_campaign=exclude_sender,
        )
        return result
    finally:
        # Восстанавливаем глобалы
        CAMPAIGN_NAME = old_campaign_name
        LIST_NAME = old_list_name
        MSG_1 = old_msg1
        MSG_1_FB = old_msg1_fb
        MSG_2 = old_msg2
        MSG_2_FB = old_msg2_fb
        MSG_3 = old_msg3
        MSG_3_FB = old_msg3_fb
        SCHEDULE_TIMEZONE = old_timezone
        SCHEDULE_START = old_start
        SCHEDULE_END = old_end


def push_new_leads(campaign_id: int, csv_path: str = CSV_PATH) -> dict:
    leads = load_leads_from_csv(csv_path)
    if not leads:
        raise ValueError("Нет валидных лидов для добавления в кампанию")

    add_leads_to_campaign_v2(campaign_id, leads)
    result = {
        "campaignId": campaign_id,
        "leadsCount": len(leads),
        "csvPath": csv_path,
        "pushedAt": datetime.now().isoformat(),
    }
    log.info(f"✅ {len(leads)} лидов добавлено в кампанию {campaign_id}")
    return result


def rerun_from_snapshot(snapshot_campaign_id: int) -> dict:
    from campaign_utils import filter_conversations_by_snapshot, parse_json_snapshot
    from db import get_campaigns, get_conversations, record_campaign_leads, record_campaign_run

    campaigns = get_campaigns()
    matching = campaigns[campaigns["campaign_id"] == snapshot_campaign_id]
    if matching.empty:
        raise ValueError(f"Campaign snapshot not found: {snapshot_campaign_id}")

    snapshot = matching.iloc[0]
    filters_snapshot = parse_json_snapshot(snapshot["filters_snapshot"])
    sequence_snapshot = parse_json_snapshot(snapshot["sequence_snapshot"])
    senders = json.loads(snapshot["senders"])

    conversations = get_conversations({"sender_ids": senders})
    filtered = filter_conversations_by_snapshot(conversations, filters_snapshot)
    if filtered.empty:
        raise ValueError(f"Snapshot {snapshot_campaign_id} produced 0 leads from local DB")

    tmp_path = f"rerun_snapshot_{snapshot_campaign_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    filtered.to_csv(tmp_path, index=False, encoding="utf-8-sig")

    campaign_name = f"{snapshot['campaign_name']} rerun {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    list_name = f"{snapshot['list_name']} rerun {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    try:
        result = run_pipeline_custom(
            csv_path=tmp_path,
            campaign_name=campaign_name,
            list_name=list_name,
            msg1=sequence_snapshot.get("msg1", ""),
            msg1_fb=sequence_snapshot.get("msg1_fb", ""),
            msg2=sequence_snapshot.get("msg2", ""),
            msg2_fb=sequence_snapshot.get("msg2_fb", ""),
            msg3=sequence_snapshot.get("msg3", ""),
            msg3_fb=sequence_snapshot.get("msg3_fb", ""),
            timezone=sequence_snapshot.get("timezone", SCHEDULE_TIMEZONE),
            start_time=sequence_snapshot.get("start_time", SCHEDULE_START),
            end_time=sequence_snapshot.get("end_time", SCHEDULE_END),
            exclude_contacted=True,
            exclude_other_acc=False,
            exclude_sender=False,
            account_ids=senders,
        )
        record_campaign_run(result, filters_snapshot, sequence_snapshot, senders)
        record_campaign_leads(
            int(result["campaignId"]),
            filtered.get("lead_linkedin_url", pd.Series(dtype=str)).dropna().astype(str).tolist(),
            created_at=result.get("createdAt"),
        )
        return result
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


# ─────────────────────────────────────────────
#  Entry point
# ─────────────────────────────────────────────

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="HeyReach Campaign Pipeline")
    parser.add_argument("--csv", default=CSV_PATH, help="Путь к CSV")
    parser.add_argument("--push-only", type=int, default=0, metavar="CAMPAIGN_ID",
                        help="Пушнуть лидов в активную кампанию (шаг 8)")
    parser.add_argument("--rerun-from-snapshot", type=int, default=0, metavar="CAMPAIGN_ID",
                        help="Создать новую кампанию из сохранённого snapshot фильтров/sequence")
    parser.add_argument("--campaign-name", default=None, help="Название кампании")
    parser.add_argument("--list-name",     default=None, help="Название списка")
    args = parser.parse_args()

    if args.campaign_name:
        CAMPAIGN_NAME = args.campaign_name
    if args.list_name:
        LIST_NAME = args.list_name

    try:
        if args.rerun_from_snapshot:
            rerun_from_snapshot(args.rerun_from_snapshot)
        elif args.push_only:
            push_new_leads(args.push_only, args.csv)
        else:
            run_pipeline(args.csv)
    except ConfigError as e:
        log.error(f"Config error: {e}")
        sys.exit(1)
