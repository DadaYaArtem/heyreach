# PLAN.md

> План фиксов для HeyReach Lead Filter. Фазы упорядочены по приоритету: сначала то, что чинит инструмент, потом то, что его расширяет.
>
> Прочитай **CLAUDE.md** перед началом работы. Каждая фаза → отдельный PR. Перед мержем — `streamlit run app.py` и smoke test.

---

## Phase 0 — Critical fixes (1–2 часа)

Без этого репозиторий не запустится на чужой машине.

### 0.1 Убрать хардкод пути
**Файл**: `app.py:13`
**Сейчас**:
```python
sys.path.append('/home/qudef/data_100/interexy-intership/heyreach-data-filtraition')
```
**Стало**: удалить строку целиком — модули лежат рядом с `app.py`, импорт работает без `sys.path`-хака.

### 0.2 Удалить мёртвый код в list_and_campaign_creation.py
В конце файла после `def run_pipeline_custom(...)` и его `finally` блока есть строки:
```python
leads = load_leads_from_csv(csv_path)
add_leads_to_campaign_v2(campaign_id, leads)
log.info(f"✅ {len(leads)} лидов добавлено в кампанию {campaign_id}")
```
`csv_path` и `campaign_id` тут не определены. Удалить эти три строки.

### 0.3 Починить или удалить `push_new_leads`
В `__main__` есть:
```python
if args.push_only:
    push_new_leads(args.push_only, args.csv)
```
Функции `push_new_leads` нет. Варианты:
- **A (быстрее)**: убрать ветку `--push-only` и сам аргумент.
- **B (правильнее)**: реализовать через `add_leads_to_campaign_v2(args.push_only, load_leads_from_csv(args.csv))`.

Делай B — может быть полезно.

### 0.4 Lazy load config
**Файл**: `list_and_campaign_creation.py`
**Сейчас**:
```python
API_KEY, LINKEDIN_ACCOUNTS, ACCOUNT_IDS = load_config()
```
выполняется на импорте → `sys.exit(1)` на битом конфиге убивает Streamlit без понятной ошибки.

**Стало**: завернуть в функцию, вызывать когда нужно. Внутри `_post`/`_get` использовать `get_api_key()` вместо глобального `API_KEY`. Пусть Streamlit поймает исключение и покажет красный баннер вместо краша.

### 0.5 Не мутировать входной df в `normalize_locations_df`
**Файл**: `location_normalizer.py`, функция `normalize_locations_df`
**Сейчас** функция меняет переданный df через `df.at[idx, field] = ...`.
**Стало**: первой строкой `df = df.copy()`.

### 0.6 Синхронизировать README с реальным конфигом
README показывает `.env` с `HEYREACH_API_KEY` и `LINKEDIN_ACCOUNTS` JSON. Код читает `config.toml` / `.streamlit/secrets.toml`. Обновить README на актуальный TOML-формат с примером.

**Acceptance**: `git clone` + `pip install -r requirements.txt` + `cp config.toml.example config.toml` (заполнить) + `streamlit run app.py` запускает UI без ImportError.

---

## Phase 1 — Multi-keyword position filter (4–6 часов)

**Что хочет Артём**: фильтр по `lead_position`, где можно указать несколько токенов и получить OR (CEO **или** CTO), без подвязки к широкой категории "Executive".

### 1.1 Заменить single-string input на token chips
**Файл**: `app.py`, секция «🔎 Поиск по позициям»
**Сейчас**: `st.text_input` — одна строка, `str.contains` буквально.
**Стало**: убрать text_input, заменить на:
- `st.text_input` для добавления токена + кнопка "Add" → пишет в `st.session_state["position_tokens"]: list[str]`
- ИЛИ проще: `st.text_input` + парсинг по запятой/пайпу (`ceo, cto | head of engineering`)

Я бы взял парсинг по запятой/пайпу — UX простой, без лишних кнопок.

### 1.2 Поменять логику фильтра на OR по списку токенов
**Сейчас**:
```python
if position_search:
    search_mask = filtered_df["lead_position"].str.contains(position_search, case=False, na=False)
    position_mask |= search_mask
```
**Стало**:
```python
tokens = [t.strip().lower() for t in position_search.split(",") if t.strip()]
if tokens:
    pattern = "|".join(re.escape(t) for t in tokens)
    search_mask = filtered_df["lead_position"].str.contains(pattern, case=False, na=False, regex=True)
    position_mask |= search_mask
```
`re.escape` — потому что иначе пользователь вводит `c++` или `c#` и регекс ломается.

### 1.3 Counter рядом с инпутом
**Сейчас**: считается `matching_positions` для одной строки. Сделать так же, но для каждого токена показать счётчик:
```
ceo → 142 совпадений
cto → 89 совпадений
head of engineering → 23
```
Через `st.sidebar.caption` или маленькую таблицу.

### 1.4 Сохранять список токенов в session_state
Чтобы не сбрасывался между перезапусками фильтров. Ключ: `st.session_state["position_tokens"]`.

**Acceptance**:
- Ввод `ceo, cto, head of product` находит лидов, в чьей позиции есть **любое** из этих трёх.
- Ввод `c++` не падает.
- Counter показывает сколько лидов подходят под каждый токен отдельно.

---

## Phase 2 — Persistent storage (8–12 часов)

**Что хочет Артём**: чтобы выгруженные/нормализованные лиды не пропадали при перезагрузке вкладки и не нужно было ходить за ними в HeyReach API заново.

### 2.1 Выбрать БД
**Решение**: SQLite (`leads.db` рядом с `app.py`).
- Не нужен сервер
- Streamlit Cloud поддерживает persistent storage
- Файл можно бэкапить руками
- Если потом понадобится — миграция на Postgres простая

Не делай Postgres/MySQL/Mongo — overkill. Не делай pickle — нельзя запросить.

### 2.2 Схема
```sql
-- conversations: сырые данные из HeyReach inbox
CREATE TABLE conversations (
    conversation_id TEXT PRIMARY KEY,
    sender_id INTEGER NOT NULL,
    sender_name TEXT,
    lead_linkedin_url TEXT,
    lead_first_name TEXT,
    lead_last_name TEXT,
    lead_position TEXT,
    lead_location TEXT,             -- raw, до нормализации
    lead_company TEXT,
    lead_headline TEXT,
    lead_email TEXT,
    last_message_at TIMESTAMP,
    last_message_text TEXT,
    last_message_sender TEXT,
    total_messages INTEGER,
    messages_text TEXT,
    -- нормализованное:
    country_code TEXT,
    country_name TEXT,
    region TEXT,
    city TEXT,
    location_status TEXT,
    -- метаданные:
    fetched_at TIMESTAMP NOT NULL,
    normalized_at TIMESTAMP
);
CREATE INDEX idx_conv_sender ON conversations(sender_id);
CREATE INDEX idx_conv_country ON conversations(country_code);
CREATE INDEX idx_conv_last_msg ON conversations(last_message_at);

-- account_sync_state: для инкрементальной выгрузки
CREATE TABLE account_sync_state (
    account_id INTEGER PRIMARY KEY,
    account_name TEXT,
    last_fetched_at TIMESTAMP,
    last_message_at_seen TIMESTAMP   -- чтобы фетчить только новое
);

-- campaigns: история запусков (см. Phase 3)
-- (создаётся в Phase 3)
```

### 2.3 Модуль `db.py`
Создать `db.py` с функциями:
- `init_db()` — создаёт таблицы при первом запуске
- `upsert_conversations(rows: list[dict]) -> int` — INSERT OR REPLACE
- `get_conversations(filters: dict) -> pd.DataFrame` — для UI, с WHERE-фильтрами по country/sender/date
- `get_last_synced_at(account_id: int) -> datetime | None`
- `update_sync_state(account_id, last_fetched_at, last_message_at_seen)`

Оборачивать каждый вызов в `with sqlite3.connect("leads.db") as conn:` — никаких глобальных коннекшнов.

### 2.4 Инкрементальная выгрузка
**Файл**: `app.py`, `fetch_conversations_for_account_sync`
**Сейчас**: всегда `offset=0`, тянет всю историю аккаунта.
**Стало**:
- Перед выгрузкой посмотреть `last_message_at_seen` для аккаунта.
- Тянуть всё как обычно, но останавливаться когда видим conversation с `lastMessageAt < last_message_at_seen` (HeyReach возвращает в обратном хронопорядке — проверь по docs).
- В конце записать максимальный `lastMessageAt` в `account_sync_state`.
- Кнопка «Полная пересинхронизация» в UI на случай если что-то поломалось.

### 2.5 Переписать UI на работу с БД
**Файл**: `app.py`
- При открытии страницы — `df = db.get_conversations(filters)` вместо чтения из session_state.
- Кнопка "Извлечь данные лидов" → `upsert_conversations(...)` + `st.rerun()`.
- Нормализованный df теперь не нужен в session_state — нормализация пишется в БД сразу.

### 2.6 Миграция кэша нормализаций в БД (опционально)
`local_location_cache.json` имеет смысл оставить как есть — он маленький и читается быстро. Но если хочется — таблица `location_cache(raw_location PK, country_code, ...)` тоже OK.

**Acceptance**:
- Перезагрузил вкладку → данные на месте, фетч не нужен.
- Повторный нажим "Извлечь данные" по аккаунту с 5k conversations занимает <30 сек (только новые), а не 15 минут.
- Нормализация локаций кэшируется на уровне БД (или JSON, как было) и не зовёт GeoNames повторно.

---

## Phase 3 — Campaign analytics (6–10 часов)

**Что хочет Артём**: видеть какие кампании были запущены через сервис, в каком они состоянии, сколько ответов.

### 3.1 Таблица `campaigns`
```sql
CREATE TABLE campaigns (
    campaign_id INTEGER PRIMARY KEY,        -- из HeyReach
    list_id INTEGER NOT NULL,
    campaign_name TEXT NOT NULL,
    list_name TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL,
    created_by TEXT,                         -- имя из st.session_state, опц.
    leads_count INTEGER NOT NULL,
    -- срез фильтров на момент запуска (JSON):
    filters_snapshot TEXT NOT NULL,
    -- срез sequence (JSON):
    sequence_snapshot TEXT NOT NULL,
    senders TEXT NOT NULL,                   -- JSON list[int]
    -- live статусы (обновляются по кнопке):
    last_synced_at TIMESTAMP,
    status TEXT,                             -- DRAFT/SCHEDULED/ACTIVE/COMPLETED/PAUSED
    sent_count INTEGER,
    accepted_count INTEGER,
    replied_count INTEGER,
    raw_stats_json TEXT
);
```

### 3.2 Запись в `campaigns` после `run_pipeline_custom`
**Файл**: `app.py`, после `result = run_pipeline_custom(...)`.
Сохранить snapshot фильтров (`final_countries`, `position_tokens`, date range) и sequence (msg1..msg3). Это критично для воспроизводимости — через месяц поймёшь что туда полетело.

### 3.3 HeyReach campaign status endpoints
В коде их пока нет — нужно реализовать. Документация: https://documentation.heyreach.io/

Минимум:
- `GET /campaign/GetById?campaignId=N` — общая инфа + статус
- `GET /campaign/GetByIdV2?campaignId=N` или `/campaign/GetStats` — метрики (sent / accepted / replied). Уточнить по docs.

Создать в `list_and_campaign_creation.py`:
```python
def get_campaign_status(campaign_id: int) -> dict: ...
def get_campaign_stats(campaign_id: int) -> dict: ...
```

### 3.4 UI: страница "📊 Campaigns history"
Новый таб (`st.tabs`) или отдельная секция в самом низу `app.py`.

Содержимое:
- Таблица всех кампаний из `campaigns` (campaign_name, created_at, leads_count, status, sent, accepted, replied)
- Кнопка "🔄 Refresh stats" — итерируется по кампаниям ACTIVE/SCHEDULED, дёргает `get_campaign_stats`, обновляет в БД
- Клик на строку → детальный просмотр snapshot'ов (фильтры, sequence)
- Кнопка-ссылка "Open in HeyReach" — `https://app.heyreach.io/campaigns/{campaign_id}` (уточнить URL формат)

### 3.5 Базовая визуализация
Один график: `accepted_count / leads_count` и `replied_count / accepted_count` (acceptance rate / reply rate) по кампаниям. `st.bar_chart` хватит.

**Acceptance**:
- После запуска кампании она появляется в Campaigns history.
- Refresh подтягивает актуальные sent/accepted/replied из HeyReach.
- Можно открыть кампанию запущенную месяц назад и понять с какими фильтрами она была сделана.

---

## Phase 4 — Hierarchical region selector (4–6 часов)

**Что хочет Артём**: выбирать регион → видеть страны → можно взять весь регион ИЛИ галочками отдельные страны. Можно комбинировать регионы.

### 4.1 Расширить `REGION_MAP` до иерархии
**Файл**: `app.py`
**Сейчас**: `dict[str, list[str]]` — плоский.
**Стало**: 2-уровневая структура с метаинфой по странам:

```python
REGION_HIERARCHY = {
    "🇪🇺 Europe": {
        "DACH": ["DE", "AT", "CH"],
        "Nordics": ["SE", "NO", "DK", "FI", "IS"],
        "Benelux": ["BE", "NL", "LU"],
        "Iberia": ["ES", "PT"],
        "Italy & Greece": ["IT", "GR"],
        "France": ["FR"],
        "UK & Ireland": ["GB", "IE"],
        "Eastern Europe (EU)": ["PL", "CZ", "SK", "HU", "RO", "BG", "HR", "SI", "EE", "LV", "LT"],
        "Eastern Europe (non-EU)": ["UA", "MD", "RS", "AL", "MK", "BA", "ME", "XK"],
        "Baltics": ["EE", "LV", "LT"],  # пересечение OK
    },
    "🌍 MENA": {
        "GCC": ["AE", "SA", "QA", "BH", "KW", "OM"],
        "Levant": ["IL", "JO", "LB"],
        "North Africa": ["EG", "MA", "TN", "DZ"],
        "Turkey": ["TR"],
    },
    "🌏 Asia-Pacific": {
        "ANZ": ["AU", "NZ"],
        "East Asia (Developed)": ["JP", "KR", "TW", "HK", "SG"],
        "China": ["CN"],
        "SEA": ["MY", "TH", "VN", "PH", "ID"],
        "South Asia": ["IN", "PK", "BD", "LK"],
    },
    "🌎 Americas": {
        "USA": ["US"],
        "Canada": ["CA"],
        "LATAM": ["BR", "MX", "AR", "CL", "CO", "PE", "UY"],
    },
    "🌍 Sub-Saharan Africa": {
        "South Africa": ["ZA"],
        "West Africa": ["NG", "GH", "CI", "SN"],
        "East Africa": ["KE", "TZ", "UG", "RW", "ET"],
    },
}
```

(Размечать со здравым смыслом — границы регионов всегда спорные. Это база, потом подкрутишь.)

### 4.2 Новый UI-селектор
В сайдбаре, секция «🌍 География».

Вариант A (проще): nested expanders.
```python
final_countries = set()
for macro_region, sub_regions in REGION_HIERARCHY.items():
    with st.sidebar.expander(macro_region, expanded=False):
        # чекбокс "выбрать всё в макрорегионе"
        if st.checkbox(f"Все: {macro_region}", key=f"all_{macro_region}"):
            for codes in sub_regions.values():
                final_countries.update(codes)
            continue
        for sub_name, codes in sub_regions.items():
            col1, col2 = st.columns([3, 1])
            with col1:
                if st.checkbox(sub_name, key=f"sub_{sub_name}"):
                    final_countries.update(codes)
            with col2:
                st.caption(f"{len(codes)}")
        # отдельные страны внутри expander
        with st.expander("По странам", expanded=False):
            countries_in_macro = {c for codes in sub_regions.values() for c in codes}
            picked = st.multiselect("Cherry-pick", sorted(countries_in_macro), key=f"cp_{macro_region}")
            final_countries.update(picked)
```

Вариант B (красивее): построить tree через `streamlit-tree-select` (внешний пакет). Не делай — лишняя зависимость.

Делай вариант A.

### 4.3 Backward compat
В session_state могут быть старые ключи фильтров. На старте фазы — почистить лишние, чтобы не было KeyError.

### 4.4 Превью выбора
Над фильтрами вывести: `st.sidebar.info(f"Выбрано стран: {len(final_countries)}")` — чтобы видеть сразу, не упёрся ли в пустой выбор.

**Acceptance**:
- Можно выбрать "DACH" + "Eastern Europe (EU)" + конкретно "FR" одним проходом по сайдбару.
- Все 27 стран EU доступны (через 4–5 регионов).
- Доступны LATAM, Africa, SEA, South Asia, Eastern Europe non-EU.
- Контр-пример: выбрал "DACH" → final_countries == {"DE","AT","CH"}.

---

## Phase 5 — Quality of life (по необходимости)

Это nice-to-have. Делай только если попросят / если сам упрёшься.

### 5.1 Sequence templates
Таблица `sequence_templates(name PK, msg1, msg1_fb, msg2, msg2_fb, msg3, msg3_fb, created_at)`.
В UI — dropdown "Загрузить шаблон" + кнопка "Сохранить как шаблон".

### 5.2 Валидация sequence перед запуском
Если в `msg1` / `msg2` / `msg3` есть `{FIRST_NAME}` — fallback должен быть непустой. Если нет — `st.error()` и не отправлять.

### 5.3 Фильтр по `location_status`
Чекбокс "Скрывать нераспознанные локации (location_status=unknown)". По умолчанию выключен.

### 5.4 Фильтр по тексту последнего сообщения
`st.text_input` → `last_message_text.str.contains`. Полезно для срезов "ответил positively / negatively".

### 5.5 GeoNames username из конфига
Убрать хардкод `"qudef"`. Поле `geonames_username` в `config.toml`. Если пусто — fallback только на локальные словари (без API).

### 5.6 Экспорт в HeyReach без UI (CLI re-run)
Команда `python list_and_campaign_creation.py --rerun-from-snapshot CAMPAIGN_ID` — берёт snapshot фильтров из БД, заново выгружает лидов под текущий фильтр, делает новую кампанию. Для повторов «через месяц прогнать ту же ICP-выборку».

### 5.7 Дедупликация по контактам
Перед `AddLeadsToList` — пройтись по БД `campaigns`, найти все `lead_linkedin_url`, которые уже шли в кампаниях за последние N дней, исключить из текущего списка. Параметр `dedup_window_days = 30` в UI.

### 5.8 Локализованные позиции
Расширить `POSITION_CATEGORIES` немецкими/польскими эквивалентами:
```python
"👑 Executive/C-Suite": [
    "ceo", "cto", "cfo", ..., 
    "geschäftsführer", "vorstand",       # DE
    "prezes", "dyrektor zarządzający",   # PL
    ...
]
```
Список собирать аккуратно — лучше через консультацию с native-speaker лидгенерами.

### 5.9 Тесты
Минимум:
- `tests/test_normalize_linkedin_url.py` — edge-кейсы URL
- `tests/test_location_normalizer.py` — проверка локальных словарей без API
- `tests/test_filters.py` — multi-keyword position filter

`pip install pytest`, добавить в `requirements-dev.txt`.

---

## Порядок работы

1. Phase 0 → один PR, мерж сразу.
2. Phase 1 → отдельный PR.
3. Phase 2 → большой PR (или 2: схема + рефакторинг UI).
4. Phase 3 — после Phase 2 (использует ту же БД).
5. Phase 4 — независимая, можно параллельно с 3.
6. Phase 5 — выбираешь что нужно, делаешь по 1 пункту в PR.

## Перед каждым PR

- [ ] `streamlit run app.py` запускается без ошибок
- [ ] Полный e2e: select accounts → fetch → normalize → filter → запуск pipeline (на dev-аккаунте HeyReach!)
- [ ] Не забыл `git add config.toml.example`, **не закоммитил `config.toml` с реальным API key**
- [ ] Обновил CLAUDE.md если поменялись Known issues / стек / договорённости
- [ ] Обновил README.md если изменился setup
