# CLAUDE.md

> Контекстный файл для Claude Code. Читай это первым при работе с репо.

## Что это за проект

**HeyReach Lead Filter & Campaign Pipeline** — внутренний инструмент Innovation Department в Interexy. Цель — быстро запускать LinkedIn-рассылки на людей, которые **уже приняли коннект** (то есть на тёплую базу из inbox), но по новому поводу: новости, регулирование, новый кейс. Раньше на сборку и фильтрацию таких списков уходили дни — теперь должно занимать минуты.

Типичный сценарий: «появилась новость про DACH energy → давай ремаркетинг по всем DACH-конектам, у кого позиция CEO/CTO/Head of Energy».

## Архитектура (текущая)

```
┌──────────────────────┐
│ Streamlit UI (app.py)│   ←— основная точка входа
└──────────┬───────────┘
           │
   ┌───────┴────────┐
   ▼                ▼
┌──────────┐   ┌──────────────────────┐
│HeyReach  │   │ Pipeline             │
│API       │   │ (list_and_campaign_  │
│fetch     │   │  creation.py)        │
│(inline в │   │ - CreateEmptyList    │
│ app.py)  │   │ - AddLeadsToList     │
└────┬─────┘   │ - CreateCampaign     │
     │         │ - UpdateSequence     │
     ▼         │ - UpdateSchedule     │
┌──────────────┘──────────────────────┘
│ DataFrame (in st.session_state)
│
▼
┌────────────────────────────────────┐
│ location_normalizer.py             │
│ raw "Greater Sydney Area" →        │
│ country_code=AU, region=NSW, ...   │
│ + JSON cache (local + GeoNames)    │
└────────────────────────────────────┘
```

**Хранилища**:
- `leads.db` — SQLite-хранилище conversations, `account_sync_state`, `campaigns`, `campaign_leads`, `sequence_templates`. API-данные, dedup history, шаблоны и история кампаний переживают перезагрузку вкладки.
- `st.session_state` — текущий UI-state и рабочий DataFrame для отображения/фильтрации. Данные из API можно восстановить из `leads.db`.
- `local_location_cache.json`, `geonames_cache.json` — кэш нормализаций. На диске.
- `pipeline_result.json` — результат **последнего** запуска. Перезаписывается.
- `normalization_stats.json` — статы нормализации.

## Стек

- Python 3.10+
- Streamlit (UI)
- pandas (фильтрация / трансформации)
- requests (HeyReach + GeoNames)
- toml (конфиг)
- tqdm (прогресс при нормализации)
- sqlite3 (stdlib, persistent storage)

Никаких ORM и очередей. Всё синхронно; persistent storage — локальный SQLite `leads.db`.

## Файлы

| Файл | Роль | Состояние |
|---|---|---|
| `app.py` | Streamlit UI: source-selector, фильтры, hierarchical geography, sequence templates, запуск pipeline, Campaigns History | Активный, **962 строки** — пора дробить |
| `list_and_campaign_creation.py` | HeyReach API client + run_pipeline / run_pipeline_custom + campaign stats helpers + rerun-from-snapshot CLI | Активный |
| `location_normalizer.py` | Словари + GeoNames API + кэш. CLI и `normalize_locations_df()` | Активный |
| `db.py` | SQLite schema + conversations + account sync state + campaigns history | Активный |
| `leads_to_csv.py` | Standalone CSV-экспорт | Не подключен к app.py, legacy |
| `heyreach_automation.py` | Какой-то старый скрипт | Не подключен к app.py, legacy |
| `filter_utils.py` | Тестируемая логика фильтров: парсинг position tokens, OR-mask, counters | Активный |
| `region_utils.py` | Иерархия регионов/стран и helper-функции для geo selector | Активный |
| `campaign_utils.py` | Валидация sequence fallback и фильтрация conversations по campaign snapshot | Активный |
| `tests/test_filter_utils.py` | unittest-регрессии для Phase 1 position filter | Активный |
| `tests/test_db.py` | unittest-регрессии для Phase 2 SQLite persistence | Активный |
| `tests/test_campaign_api_helpers.py` | unittest-регрессии для Phase 3 campaign status/stat parsing | Активный |
| `tests/test_region_utils.py` | unittest-регрессии для Phase 4 geo hierarchy | Активный |
| `tests/test_campaign_utils.py` | unittest-регрессии для Phase 5 sequence validation / snapshot filtering | Активный |
| `requirements.txt` | Зависимости | Активный |

## Конфигурация

Код читает в порядке приоритета:
1. `.streamlit/secrets.toml` (для Streamlit Cloud деплоя)
2. `config.toml` (локалка)

Структура:
```toml
heyreach_api_key = "xxx"
geonames_username = ""  # optional; empty = local dictionaries only, no GeoNames API

[[linkedin_accounts]]
id = 12345
name = "Artem Morozov"

[[linkedin_accounts]]
id = 67890
name = "Katerina Baranova"
```

README синхронизирован с актуальным TOML-форматом (`config.toml` / `.streamlit/secrets.toml`). `config.toml.example` содержит шаблон без реальных ключей.

## HeyReach API (что используем)

Base: `https://api.heyreach.io/api/public`

| Endpoint | Где | Назначение |
|---|---|---|
| `POST /inbox/GetConversationsV2` | app.py | Тянем conversations по аккаунту |
| `POST /list/CreateEmptyList` | list_and_campaign_creation.py | Создаём USER_LIST |
| `GET /list/GetById` | list_and_campaign_creation.py | Статус списка / leadStats |
| `POST /list/AddLeadsToList` | list_and_campaign_creation.py | Грузим лидов батчами по 100 |
| `POST /campaign/Create` | list_and_campaign_creation.py | Создаём кампанию |
| `POST /campaign/UpdateSettings` | list_and_campaign_creation.py | excludeContacted и т.п. |
| `POST /campaign/UpdateSequence` | list_and_campaign_creation.py | Цепочка сообщений |
| `POST /campaign/UpdateSchedule` | list_and_campaign_creation.py | Окно отправки |
| `POST /campaign/AddLeadsToCampaignV2` | list_and_campaign_creation.py | Добавление в активную кампанию |
| `GET /campaign/GetById` | list_and_campaign_creation.py | Campaign status/progressStats для Campaigns History |

Limits: 300 req/min. Код делает `time.sleep(60 / 300) = 0.2s` между запросами при выгрузке inbox.

Документация: https://documentation.heyreach.io/

## GeoNames API

- Endpoint: `https://secure.geonames.org/searchJSON`
- Username: `"qudef"` (хардкод — личный аккаунт, **issue в плане**)
- Limits: ~2k req/hour, ~30k/day на free tier

## Ключевые data structures

### `conversations` (raw из HeyReach)
```python
{
  "id": "conv-uuid",
  "correspondentProfile": {
    "profileUrl": "...", "firstName": "...", "lastName": "...",
    "position": "...", "location": "Greater Sydney Area",
    "companyName": "...", "headline": "...", "emailAddress": "..."
  },
  "lastMessageAt": "2025-...",
  "lastMessageText": "...",
  "lastMessageSender": "ME" | "THEM",
  "totalMessages": 5,
  "messages": [...]
}
```

### `normalized_df` (что фильтруется в UI)
Колонки:
- Из HeyReach: `sender_id`, `sender_name`, `lead_linkedin_url`, `lead_first_name`, `lead_last_name`, `lead_position`, `lead_location`, `lead_company`, `lead_headline`, `lead_email`, `conversation_id`, `last_message_at`, `last_message_text`, `last_message_sender`, `total_messages`, `messages_text`
- От нормализации: `country_code` (ISO-2), `country_name`, `region`, `city`, `location_status` (local_dict / geo_api / unknown / empty)

### `lead` (формат для HeyReach AddLeadsToList)
```python
{
  "profileUrl": "https://www.linkedin.com/in/.../",  # обязательно с www. и /
  "firstName": "...", "lastName": "...",
  "position": "...", "companyName": "...", "emailAddress": "...",
  "location": "City, Region, Country"
}
```

URL должен быть **именно** `https://www.linkedin.com/in/<slug>/` — иначе HeyReach отклоняет. См. `normalize_linkedin_url()`.

## Договорённости по коду

- **Язык**: код и docstrings — английский, UI-строки и комментарии-объяснения — русский. Так уже сложилось, не ломаем.
- **Логирование**: используем модуль `logging` (см. `log` в list_and_campaign_creation), а не `print`. Исключение — `location_normalizer.py`, который print'ит для CLI-режима (ОК).
- **Streamlit**: не кладём тяжёлые объекты в `st.session_state` без TTL — память Streamlit не резиновая. Большие DataFrame — да, но один.
- **Никакого asyncio**. Всё синхронно. HeyReach API синхронный, переписывать ради 1.5х экономии не стоит.
- **Тесты**: есть минимальные `unittest`-тесты для `filter_utils.py`, `db.py`, campaign API helpers, `region_utils.py` и `campaign_utils.py`. Запуск: `python -m unittest discover -s tests`.

## Что НЕ ломать

- Формат записи в `pipeline_result.json` — может читаться внешними скриптами / интернами.
- Схему `leads.db` и имена колонок таблиц `conversations`, `account_sync_state`, `campaigns`, `campaign_leads`, `sequence_templates` — UI и тесты рассчитывают на этот контракт.
- Структуру `config.toml` — на ней завязан Streamlit Cloud деплой.
- Имена колонок в нормализованном df (`country_code`, `country_name`, `region`, `city`, `location_status`) — на них завязан `row_to_lead()`.
- Контракт `run_pipeline_custom()` — это публичная функция, на ней висит UI.

## Known issues (без них не разберёшься)

1. `heyreach_automation.py` — legacy-скрипт, не подключён к UI и всё ещё живёт в `.env`-подходе. Не считать его частью основного Streamlit pipeline без отдельной ревизии.
2. `app.py` вырос почти до 1k строк. Следующий крупный PR лучше начать с разбиения UI на модули.
3. Покрытие тестами всё ещё точечное. Для критичных фиксов добавляй регрессии в `tests/`.

## Команды

```bash
# Установка
pip install -r requirements.txt

# Запуск UI
streamlit run app.py

# Standalone normalization
python location_normalizer.py heyreach_export.csv -o normalized.csv

# Standalone pipeline (без UI, по готовому CSV)
python list_and_campaign_creation.py --csv filtered_leads.csv \
  --campaign-name "Test campaign" --list-name "Test list"

# Re-run from stored campaign snapshot
python list_and_campaign_creation.py --rerun-from-snapshot 123456
```

## Референсы

- HeyReach API docs: https://documentation.heyreach.io/
- GeoNames docs: https://www.geonames.org/export/web-services.html
- Соседний репо команды (Innovation Dept lead-gen): https://github.com/DadaYaArtem/lead-gen
