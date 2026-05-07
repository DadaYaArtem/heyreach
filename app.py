import streamlit as st
import pandas as pd
import io
import tempfile
import os
import json
import requests
import time
from datetime import datetime, timedelta
from location_normalizer import normalize_locations_df
from list_and_campaign_creation import (
    get_api_key,
    get_campaign_stats,
    get_geonames_username,
    load_linkedin_accounts,
    run_pipeline_custom,
)
from campaign_utils import validate_sequence_fallbacks
from filter_utils import count_position_token_matches, parse_position_tokens, position_tokens_mask
from region_utils import REGION_HIERARCHY, countries_for_macro, countries_for_subregion, merge_country_selections
from db import (
    get_campaigns,
    get_conversations,
    get_last_synced_at,
    get_recent_campaign_lead_urls,
    get_sequence_template,
    get_sequence_templates,
    init_db,
    record_campaign_leads,
    record_campaign_run,
    save_sequence_template,
    update_campaign_stats,
    update_sync_state,
    upsert_conversations,
)

# ================= CONFIG =================
st.set_page_config(page_title="🎯 Lead Filter Dashboard", layout="wide")

DISPLAY_COLS = [
    "sender_name", "lead_linkedin_url", "lead_first_name", 
    "lead_last_name", "last_message_text", "country_code", "country_name", "region", "city", "lead_position"
]

POSITION_CATEGORIES = {
    "👑 Executive/C-Suite": [
        "ceo", "cto", "cfo", "coo", "chief", "director", "executive", "president", "vp", "vice president",
        "geschäftsführer", "geschaeftsfuehrer", "vorstand", "prezes", "dyrektor zarządzający", "dyrektor zarzadzajacy",
    ],
    "⚙️ Engineering/Tech": ["engineer", "developer", "architect", "programmer", "coder", "software", "tech", "it"],
    "🎯 Leadership": ["lead", "head", "manager", "senior", "principal", "staff"],
    "📊 Analyst/Research": ["analyst", "researcher", "scientist", "data", "business analyst"],
    "🚀 Founder/Co-founder": ["founder", "co-founder", "entrepreneur"],
    "📈 Sales/Marketing": ["sales", "marketing", "product", "growth", "business development"],
}
LINKEDIN_ACCOUNTS = load_linkedin_accounts()
init_db()
# ==========================================

# API settings for data extraction
BASE_URL = "https://api.heyreach.io/api/public"
CONVERSATIONS_ENDPOINT = "inbox/GetConversationsV2"
RATE_LIMIT_PER_MIN = 300
PAGE_LIMIT = 100
MAX_PAGES = 500

def fetch_conversations_for_account_sync(
    account_id: int,
    account_name: str,
    progress_bar=None,
    status_text=None,
    last_seen_at: str | None = None,
):
    """Synchronous version of conversation fetching for Streamlit"""
    try:
        api_key = get_api_key()
    except Exception as e:
        st.error(f"Ошибка загрузки config.toml / .streamlit/secrets.toml: {e}")
        return []

    headers = {
        "X-API-KEY": api_key,
        "Content-Type": "application/json",
    }

    all_conversations = []
    seen_conv_ids = set()
    offset = 0
    page = 0

    if status_text:
        status_text.text(f"Извлечение данных для аккаунта: {account_name}")

    while page < MAX_PAGES:
        # Rate limiting
        time.sleep(60 / RATE_LIMIT_PER_MIN)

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

        try:
            response = requests.post(
                f"{BASE_URL}/{CONVERSATIONS_ENDPOINT}",
                headers=headers,
                json=payload,
                timeout=30
            )
            response.raise_for_status()
            data = response.json()

            items = data.get("items", [])

            if not items:
                break

            reached_cached_history = False

            # Deduplicate by conversation_id
            for item in items:
                last_message_at = item.get("lastMessageAt")
                if last_seen_at and last_message_at and last_message_at <= last_seen_at:
                    reached_cached_history = True
                    continue

                conv_id = item.get("id")
                if conv_id and conv_id not in seen_conv_ids:
                    seen_conv_ids.add(conv_id)
                    all_conversations.append(item)

            if reached_cached_history or len(items) < PAGE_LIMIT:
                break

            offset += PAGE_LIMIT
            page += 1

            if progress_bar and page % 5 == 0:
                progress_bar.progress(min(page / 50, 1.0))  # Estimate progress

        except Exception as e:
            st.error(f"Ошибка при извлечении данных для {account_name}: {e}")
            break

    return all_conversations

def format_messages(messages):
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

def conversations_to_dataframe(conversations, sender_account):
    """Convert conversations to pandas DataFrame"""
    rows = []
    for conv in conversations:
        profile = conv.get("correspondentProfile") or {}

        row = {
            # Sender info
            "sender_id": sender_account.get("id", ""),
            "sender_name": sender_account.get("name", ""),

            # Lead profile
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
        rows.append(row)

    return pd.DataFrame(rows)


def render_campaign_history():
    st.header("📊 Campaigns History")
    campaigns_df = get_campaigns()

    if campaigns_df.empty:
        st.info("История кампаний пока пустая. Запущенные через этот UI кампании появятся здесь.")
        return

    if st.button("🔄 Refresh stats"):
        refreshed = 0
        with st.spinner("Обновление campaign stats из HeyReach..."):
            for campaign_id in campaigns_df["campaign_id"].dropna().astype(int).tolist():
                try:
                    stats = get_campaign_stats(campaign_id)
                    update_campaign_stats(
                        campaign_id=campaign_id,
                        status=stats.get("status"),
                        stats=stats,
                        raw_stats=stats.get("raw") or {},
                    )
                    refreshed += 1
                except Exception as e:
                    st.warning(f"Не удалось обновить campaign {campaign_id}: {e}")
        st.success(f"Обновлено кампаний: {refreshed}")
        st.rerun()

    campaigns_df = get_campaigns()
    display_campaign_cols = [
        "campaign_id",
        "campaign_name",
        "created_at",
        "leads_count",
        "status",
        "sent_count",
        "accepted_count",
        "replied_count",
        "total_users",
        "users_pending",
        "users_in_progress",
        "users_finished",
        "users_failed",
        "last_synced_at",
    ]
    visible_campaign_cols = [col for col in display_campaign_cols if col in campaigns_df.columns]
    st.dataframe(campaigns_df[visible_campaign_cols], width="stretch", hide_index=True)

    chart_df = campaigns_df.copy()
    chart_df["acceptance_rate"] = (
        chart_df["accepted_count"].fillna(0) / chart_df["leads_count"].replace(0, pd.NA)
    ).fillna(0)
    chart_df["reply_rate"] = (
        chart_df["replied_count"].fillna(0) / chart_df["accepted_count"].replace(0, pd.NA)
    ).fillna(0)
    if chart_df[["acceptance_rate", "reply_rate"]].to_numpy().sum() > 0:
        st.bar_chart(
            chart_df.set_index("campaign_name")[["acceptance_rate", "reply_rate"]],
            width="stretch",
        )

    campaign_options = {
        f"{row.campaign_name} ({int(row.campaign_id)})": int(row.campaign_id)
        for row in campaigns_df.itertuples()
    }
    selected_campaign_label = st.selectbox("Campaign details", list(campaign_options.keys()))
    selected_campaign_id = campaign_options[selected_campaign_label]
    selected_campaign = campaigns_df[campaigns_df["campaign_id"] == selected_campaign_id].iloc[0]

    detail_col1, detail_col2 = st.columns(2)
    with detail_col1:
        st.subheader("Filters snapshot")
        st.json(json.loads(selected_campaign["filters_snapshot"]))
    with detail_col2:
        st.subheader("Sequence snapshot")
        st.json(json.loads(selected_campaign["sequence_snapshot"]))

    if selected_campaign.get("raw_stats_json"):
        with st.expander("Raw stats JSON", expanded=False):
            st.json(json.loads(selected_campaign["raw_stats_json"]))

    st.link_button(
        "Open in HeyReach",
        f"https://app.heyreach.io/campaigns/{selected_campaign_id}",
    )

st.title("📊 Lead Data Filter & Export")
st.markdown("Выберите способ получения данных лидов, настройте фильтры и запустите кампании.")

# 1️⃣ Выбор режима работы
st.header("🔍 Выбор источника данных")

data_source = st.radio(
    "Как получить данные лидов?",
    ["📥 Загрузить CSV файл", "🌐 Извлечь из HeyReach API"],
    index=1,  # По умолчанию выбрать API
    help="CSV - загрузите готовый файл с данными\nAPI - извлеките свежие данные из аккаунтов HeyReach"
)

if data_source == "📥 Загрузить CSV файл":
    # Режим загрузки CSV
    uploaded_file = st.file_uploader("📤 Загрузите CSV-файл", type=["csv"])
    if uploaded_file is None:
        st.info("👆 Выберите CSV файл для загрузки...")
        render_campaign_history()
        st.stop()

    # Обработка загруженного CSV
    uploaded_file_name = uploaded_file.name
    uploaded_bytes = uploaded_file.getvalue()

    if (
        st.session_state.get("uploaded_file_name") != uploaded_file_name
        or st.session_state.get("uploaded_file_bytes") != uploaded_bytes
    ):
        st.session_state["uploaded_file_name"] = uploaded_file_name
        st.session_state["uploaded_file_bytes"] = uploaded_bytes
        st.session_state["normalized"] = False
        st.session_state["normalized_df"] = None
        # Очистить данные API режима
        if "extracted_df" in st.session_state:
            del st.session_state["extracted_df"]
        if "extraction_timestamp" in st.session_state:
            del st.session_state["extraction_timestamp"]

    if st.session_state.get("normalized") and st.session_state.get("normalized_df") is not None:
        df = st.session_state["normalized_df"]
    else:
        try:
            df = pd.read_csv(io.BytesIO(uploaded_bytes), dtype=str)
        except Exception as e:
            st.error(f"❌ Ошибка чтения CSV: {e}")
            st.stop()
        df.columns = df.columns.str.strip()

else:  # Режим API
    # 1️⃣ Выбор аккаунтов для извлечения данных
    account_option_labels = [f"{acc['name']} ({acc['id']})" if acc.get('name') else str(acc['id']) for acc in LINKEDIN_ACCOUNTS]
    account_label_to_account = {label: acc for label, acc in zip(account_option_labels, LINKEDIN_ACCOUNTS)}

    if account_option_labels:
        selected_labels = st.multiselect(
            "Выберите LinkedIn аккаунты для извлечения conversations:",
            options=account_option_labels,
            default=account_option_labels[:1],  # Select first by default
            help="Данные будут извлечены из HeyReach API для выбранных аккаунтов"
        )
        selected_accounts = [account_label_to_account[label] for label in selected_labels]
        selected_account_ids_for_data = [acc["id"] for acc in selected_accounts]
    else:
        st.error("❌ Не удалось загрузить аккаунты из config.toml")
        render_campaign_history()
        st.stop()

    if st.session_state.get("selected_api_account_ids") != selected_account_ids_for_data:
        for key in ["extracted_df", "extraction_timestamp", "normalized", "normalized_df", "normalized_timestamp"]:
            if key in st.session_state:
                del st.session_state[key]
        st.session_state["selected_api_account_ids"] = selected_account_ids_for_data

    stored_df = get_conversations({"sender_ids": selected_account_ids_for_data}) if selected_account_ids_for_data else pd.DataFrame()
    if not stored_df.empty:
        st.session_state["extracted_df"] = stored_df
        st.session_state.setdefault("extraction_timestamp", datetime.now())
        st.caption(f"💾 В локальной базе уже есть {len(stored_df)} conversations для выбранных аккаунтов.")

    force_full_sync = st.checkbox(
        "Полная пересинхронизация",
        value=False,
        help="Игнорировать last_message_at_seen и заново пройти историю выбранных аккаунтов.",
    )

    # 2️⃣ Извлечение данных
    if st.button("📥 Извлечь данные лидов", type="primary"):
        if not selected_accounts:
            st.error("Выберите хотя бы один аккаунт")
            st.stop()

        with st.spinner("Извлечение conversations из HeyReach... Это может занять несколько минут."):
            progress_bar = st.progress(0)
            status_text = st.empty()

            all_dataframes = []
            total_conversations = 0

            for i, account in enumerate(selected_accounts):
                account_name = account.get('name', str(account['id']))
                last_seen_at = None if force_full_sync else get_last_synced_at(account['id'])
                conversations = fetch_conversations_for_account_sync(
                    account_id=account['id'],
                    account_name=account_name,
                    progress_bar=progress_bar,
                    status_text=status_text,
                    last_seen_at=last_seen_at,
                )

                max_last_message_at = last_seen_at
                if conversations:
                    df_temp = conversations_to_dataframe(conversations, account)
                    all_dataframes.append(df_temp)
                    total_conversations += len(conversations)
                    fetched_dates = [conv.get("lastMessageAt") for conv in conversations if conv.get("lastMessageAt")]
                    if fetched_dates:
                        max_last_message_at = max([max_last_message_at, *fetched_dates] if max_last_message_at else fetched_dates)
                    status_text.text(f"Извлечено {total_conversations} conversations...")

                update_sync_state(
                    account_id=account['id'],
                    account_name=account_name,
                    last_fetched_at=datetime.now().isoformat(),
                    last_message_at_seen=max_last_message_at,
                )

            if all_dataframes:
                fetched_df = pd.concat(all_dataframes, ignore_index=True)
                upserted_count = upsert_conversations(fetched_df.to_dict("records"))
                df = get_conversations({"sender_ids": selected_account_ids_for_data})
                st.session_state["extracted_df"] = df
                st.session_state["extraction_timestamp"] = datetime.now()
                st.success(f"✅ Извлечено {total_conversations} conversations, сохранено/обновлено {upserted_count} строк в leads.db!")
            else:
                df = get_conversations({"sender_ids": selected_account_ids_for_data})
                if not df.empty:
                    st.session_state["extracted_df"] = df
                    st.session_state["extraction_timestamp"] = datetime.now()
                    st.success("✅ Новых conversations нет. Показываю сохранённые данные из leads.db.")
                else:
                    st.error("Не удалось извлечь данные. Проверьте API ключ и аккаунты.")
                    st.stop()

        progress_bar.empty()
        status_text.empty()

    # Проверяем, есть ли извлеченные данные
    if "extracted_df" not in st.session_state or st.session_state["extracted_df"].empty:
        st.info("👆 Выберите аккаунты и нажмите 'Извлечь данные лидов' для начала работы.")
        render_campaign_history()
        st.stop()

    df = st.session_state["extracted_df"]

# 3️⃣ Предобработка данных (общая для обоих режимов)

# Проверяем, нормализованы ли данные
normalized_cols = {"country_code", "country_name", "region", "city", "location_status"}
is_normalized = normalized_cols.issubset(set(df.columns))

if is_normalized:
    has_location_status = df["location_status"].fillna("").astype(str).str.strip().ne("").all()
    if not has_location_status:
        is_normalized = False

if is_normalized:
    # Проверяем актуальность нормализации для API режима
    if data_source == "🌐 Извлечь из HeyReach API":
        extraction_timestamp = st.session_state.get("extraction_timestamp")
        normalized_timestamp = st.session_state.get("normalized_timestamp")
        db_normalized = (
            "normalized_at" in df.columns
            and df["normalized_at"].fillna("").astype(str).str.strip().ne("").all()
        )
        if not (db_normalized or (normalized_timestamp and extraction_timestamp and normalized_timestamp >= extraction_timestamp)):
            is_normalized = False
            # Очищаем старую нормализацию
            if "normalized_df" in st.session_state:
                del st.session_state["normalized_df"]
            if "normalized_timestamp" in st.session_state:
                del st.session_state["normalized_timestamp"]

if not is_normalized:
    st.warning("⚠️ Данные не нормализованы. Рекомендуется нормализовать локации для корректной фильтрации.")
    if st.button("🔧 Нормализовать локации", type="primary"):
        with st.spinner("Нормализация локаций... Это может занять время."):
            normalized_df = normalize_locations_df(df, geonames_username=get_geonames_username())
            normalized_at = datetime.now().isoformat()
            if data_source == "🌐 Извлечь из HeyReach API":
                normalized_df["normalized_at"] = normalized_at
                upsert_conversations(normalized_df.to_dict("records"))
                normalized_df = get_conversations({"sender_ids": selected_account_ids_for_data})
            st.session_state["normalized_df"] = normalized_df
            st.session_state["normalized"] = True
            st.session_state["normalized_timestamp"] = datetime.fromisoformat(normalized_at)
            df = normalized_df
            is_normalized = True
        st.success("✅ Нормализация завершена!")
        st.rerun()

if not is_normalized:
    render_campaign_history()
    st.stop()

required_cols = {"country_code", "last_message_at"}
missing_cols = required_cols - set(df.columns)
if missing_cols:
    st.error(f"❌ Отсутствуют колонки: {', '.join(missing_cols)}")
    render_campaign_history()
    st.stop()

# Чистим country_code
df["country_code"] = df["country_code"].str.strip().str.upper()
# Парсим даты (ошибки -> NaT)
df["last_message_at"] = pd.to_datetime(df["last_message_at"], errors="coerce")

# Доступные страны в файле (только валидные 2-буквенные коды)
all_countries_in_data = sorted([c for c in df["country_code"].dropna().unique() if len(c) == 2])

# Проверяем наличие колонки lead_position
has_position_col = "lead_position" in df.columns
if has_position_col:
    df["lead_position"] = df["lead_position"].str.strip().str.lower()
    all_positions_in_data = sorted([p for p in df["lead_position"].dropna().unique() if p])
else:
    all_positions_in_data = []

# 3️⃣ Сайдбар: Фильтры
st.sidebar.header("🔍 Фильтры")

# 🌍 Регионы
st.sidebar.subheader("🌍 География")
selected_country_groups = []

for macro_region, subregions in REGION_HIERARCHY.items():
    with st.sidebar.expander(macro_region, expanded=False):
        if st.checkbox(
            f"Все: {macro_region}",
            key=f"geo_all_{macro_region}",
        ):
            selected_country_groups.append(countries_for_macro(macro_region))
        else:
            for subregion, codes in subregions.items():
                if st.checkbox(
                    f"{subregion} ({len(codes)})",
                    key=f"geo_sub_{macro_region}_{subregion}",
                ):
                    selected_country_groups.append(countries_for_subregion(macro_region, subregion))

        macro_countries = sorted(countries_for_macro(macro_region))
        picked = st.multiselect(
            "Страны",
            options=macro_countries,
            key=f"geo_pick_{macro_region}",
            help="Точечный выбор стран внутри этого макрорегиона.",
        )
        if picked:
            selected_country_groups.append(set(picked))

if selected_country_groups:
    final_countries = merge_country_selections(*selected_country_groups)
else:
    st.sidebar.subheader("🔎 Или выберите страны вручную")
    if all_countries_in_data:
        final_countries = st.sidebar.multiselect(
            "Country Codes",
            options=all_countries_in_data,
            default=all_countries_in_data,
            key="manual_country_codes",
        )
    else:
        final_countries = []
        st.sidebar.warning("⚠️ В файле нет валидных country_code")

st.sidebar.info(f"Выбрано стран: {len(final_countries)}")

# 📅 Дата
st.sidebar.subheader("📅 Дата последнего сообщения")
valid_dates = df["last_message_at"].dropna()
if len(valid_dates) > 0:
    min_date, max_date = valid_dates.min().date(), valid_dates.max().date()
    date_range = st.sidebar.date_input(
        "Диапазон",
        value=(min_date, max_date),
        min_value=min_date,
        max_value=max_date
    )
    date_filter_active = True
else:
    st.sidebar.warning("⚠️ Нет валидных дат")
    date_filter_active = False
    date_range = (None, None)

if st.sidebar.button("🔄 Сбросить фильтры", type="secondary"):
    # Clear filter-related session state but keep source data
    keys_to_clear = ['normalized', 'normalized_df', 'normalized_timestamp']
    # Add filter-related keys
    keys_to_clear.extend([k for k in st.session_state.keys() if k.startswith(('filter_', 'selected_'))])

    for key in keys_to_clear:
        if key in st.session_state:
            del st.session_state[key]
    st.rerun()

# Показываем информацию о данных
if data_source == "🌐 Извлечь из HeyReach API":
    extraction_time = st.session_state.get("extraction_timestamp")
    if extraction_time:
        # Статистика по аккаунтам
        account_stats = df.groupby('sender_name').size().reset_index(name='conversations')
        stats_text = " | ".join([f"{row['sender_name']}: {row['conversations']}" for _, row in account_stats.iterrows()])

        st.info(f"📅 Данные извлечены из API: {extraction_time.strftime('%Y-%m-%d %H:%M:%S')} | Всего лидов: {len(df)}")
        st.info(f"📊 По аккаунтам: {stats_text}")

        # Кнопка для повторного извлечения
        col1, col2 = st.columns([1, 4])
        with col1:
            if st.button("🔄 Извлечь заново", help="Повторно извлечь данные для выбранных аккаунтов"):
                # Clear old data
                for key in list(st.session_state.keys()):
                    if key in ['extracted_df', 'extraction_timestamp', 'normalized', 'normalized_df', 'normalized_timestamp']:
                        del st.session_state[key]
                st.rerun()
else:
    st.info(f"📁 Данные загружены из CSV файла | Всего лидов: {len(df)}")

# 3️⃣ Фильтр по позициям (если колонка есть)
position_search = ""
position_tokens = []
selected_categories = []
if has_position_col:
    st.sidebar.subheader("👔 Фильтр по позициям")

    # Категории позиций
    for category_name, keywords in POSITION_CATEGORIES.items():
        if st.sidebar.checkbox(category_name):
            selected_categories.append(keywords)

    # Поиск по тексту в позициях
    st.sidebar.subheader("🔎 Поиск по позициям")
    position_search = st.sidebar.text_input(
        "Введите позиции через запятую или |:",
        placeholder="например: ceo, cto | head of product",
        help="Будут найдены лиды, у которых позиция содержит любой из токенов.",
        key="position_search_raw",
    ).strip()
    position_tokens = parse_position_tokens(position_search)
    st.session_state["position_tokens"] = position_tokens

    # Показываем подсказку о найденных позициях
    if position_tokens:
        token_counts = count_position_token_matches(df["lead_position"], position_tokens)
        for token, count in token_counts.items():
            st.sidebar.caption(f"{token} → {count} совпадений")

    # Включить лидов без позиции
    include_missing_position = st.sidebar.checkbox("Включить лидов без позиции", value=True)
else:
    include_missing_position = True
    st.sidebar.info("⚠️ Колонка 'lead_position' не найдена в файле")

# 4️⃣ Фильтр по location
st.sidebar.subheader("📍 Фильтр по location")
include_missing_location = st.sidebar.checkbox("Включить лидов без location", value=True)
hide_unknown_locations = st.sidebar.checkbox("Скрывать location_status=unknown", value=False)
last_message_search = st.sidebar.text_input(
    "Поиск в последнем сообщении",
    placeholder="например: interested, not now",
).strip()

# 4️⃣ Применение фильтров
filtered_df = df.copy()

# 🌍 Фильтр по странам
if final_countries:
    filtered_df = filtered_df[filtered_df["country_code"].isin(final_countries)]

# 📅 Фильтр по датам (🔧 ИСПРАВЛЕНИЕ ТАЙМЗОН)
if date_filter_active and date_range[0] and date_range[1]:
    start_d = pd.Timestamp(date_range[0])
    end_d = pd.Timestamp(date_range[1]) + timedelta(days=1)  # +1 день для включения всего дня
    
    # Если колонка с таймзоной (UTC), делаем границы aware
    if filtered_df["last_message_at"].dt.tz is not None:
        start_d = start_d.tz_localize('UTC')
        end_d = end_d.tz_localize('UTC')
        
    mask_dates = (
        filtered_df["last_message_at"].notna() &
        (filtered_df["last_message_at"] >= start_d) &
        (filtered_df["last_message_at"] < end_d)
    )
    filtered_df = filtered_df[mask_dates]

# 👔 Фильтр по позициям
if has_position_col:
    if selected_categories or position_tokens:
        position_mask = pd.Series(False, index=filtered_df.index)

        # Фильтр по категориям
        for keywords in selected_categories:
            category_mask = filtered_df["lead_position"].str.contains(
                "|".join(keywords), case=False, na=False
            )
            position_mask |= category_mask

        # Фильтр по поисковому тексту
        if position_tokens:
            search_mask = position_tokens_mask(filtered_df["lead_position"], position_tokens)
            position_mask |= search_mask

        # Включаем лидов без позиции, если нужно
        if include_missing_position:
            position_mask |= filtered_df["lead_position"].isna()
    else:
        # Нет выбранных категорий/поиска: либо все, либо только заполненные
        if include_missing_position:
            position_mask = pd.Series(True, index=filtered_df.index)
        else:
            position_mask = filtered_df["lead_position"].notna()

    filtered_df = filtered_df[position_mask]

# 📍 Фильтр по location (если есть колонка)
if "lead_location" in filtered_df.columns:
    if not include_missing_location:
        filtered_df = filtered_df[filtered_df["lead_location"].notna() & (filtered_df["lead_location"] != "")]

if hide_unknown_locations and "location_status" in filtered_df.columns:
    filtered_df = filtered_df[filtered_df["location_status"].fillna("") != "unknown"]

if last_message_search and "last_message_text" in filtered_df.columns:
    filtered_df = filtered_df[
        filtered_df["last_message_text"].str.contains(last_message_search, case=False, na=False, regex=False)
    ]

# 5️⃣ Вывод результатов
st.divider()
col1, col2 = st.columns(2)
col1.metric("📦 Всего записей", f"{len(df):,}")
col2.metric("🎯 Отфильтровано", f"{len(filtered_df):,}")

if filtered_df.empty:
    st.warning("😕 Нет данных, соответствующих текущим фильтрам.")
    render_campaign_history()
    st.stop()

available_display = [c for c in DISPLAY_COLS if c in filtered_df.columns]
st.subheader("📋 Результаты фильтрации")
st.dataframe(
    filtered_df[available_display],
    width="stretch",
    hide_index=True,
    column_config={
        "lead_linkedin_url": st.column_config.LinkColumn("LinkedIn URL"),
        "last_message_text": st.column_config.TextColumn("Last Message", width="medium")
    }
)

# 6️⃣ Скачивание (ВСЕ столбцы)
csv_buffer = io.StringIO()
filtered_df.to_csv(csv_buffer, index=False, encoding="utf-8-sig")
st.download_button(
    label="⬇️ Скачать отфильтрованные данные (все столбцы)",
    data=csv_buffer.getvalue(),
    file_name=f"filtered_leads_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
    mime="text/csv",
    type="primary"
)

# 7️⃣ Настройки HeyReach Pipeline
st.header("🚀 HeyReach Campaign Pipeline")
st.markdown("Запустите кампанию на основе отфильтрованных данных лидов.")

with st.expander("⚙️ Настройки Sequence (сообщения)", expanded=True):
    templates_df = get_sequence_templates()
    template_names = templates_df["name"].tolist() if not templates_df.empty else []
    selected_template_name = st.selectbox("Загрузить шаблон", [""] + template_names)
    if st.button("Загрузить шаблон", disabled=not selected_template_name):
        template = get_sequence_template(selected_template_name)
        if template:
            st.session_state["seq_msg1"] = template.get("msg1", "") or ""
            st.session_state["seq_msg1_fb"] = template.get("msg1_fb", "") or ""
            st.session_state["seq_msg2"] = template.get("msg2", "") or ""
            st.session_state["seq_msg2_fb"] = template.get("msg2_fb", "") or ""
            st.session_state["seq_msg3"] = template.get("msg3", "") or ""
            st.session_state["seq_msg3_fb"] = template.get("msg3_fb", "") or ""
            st.rerun()

    for key in ["seq_msg1", "seq_msg1_fb", "seq_msg2", "seq_msg2_fb", "seq_msg3", "seq_msg3_fb"]:
        st.session_state.setdefault(key, "")

    col1, col2 = st.columns(2)
    with col1:
        msg1 = st.text_area("MSG 1", placeholder="Hi {FIRST_NAME}, I came across your profile and would love to connect!", height=80, key="seq_msg1")
        msg1_fb = st.text_area("MSG 1 Fallback", placeholder="Hi there, I came across your profile and would love to connect!", height=80, key="seq_msg1_fb")
        msg2 = st.text_area("MSG 2", placeholder="Hi {FIRST_NAME}, thanks for connecting! Would love to explore how we might work together.", height=80, key="seq_msg2")
        msg2_fb = st.text_area("MSG 2 Fallback", placeholder="Hi there, thanks for connecting! Would love to explore how we might work together.", height=80, key="seq_msg2_fb")
    with col2:
        msg3 = st.text_area("MSG 3", placeholder="Hi {FIRST_NAME}, just following up in case my last message got buried!", height=80, key="seq_msg3")
        msg3_fb = st.text_area("MSG 3 Fallback", placeholder="Hi there, just following up in case my last message got buried!", height=80, key="seq_msg3_fb")

    # Показываем превью sequence
    messages_count = sum(1 for msg in [msg1, msg2, msg3] if msg.strip())
    if messages_count > 0:
        st.caption(f"📝 Будет отправлено сообщений: {messages_count}")
    else:
        st.caption("⚠️ Заполните хотя бы одно сообщение")

    template_name_to_save = st.text_input("Сохранить как шаблон", placeholder="например: DACH energy")
    if st.button("Сохранить шаблон", disabled=not template_name_to_save.strip()):
        save_sequence_template(
            template_name_to_save,
            {
                "msg1": msg1,
                "msg1_fb": msg1_fb,
                "msg2": msg2,
                "msg2_fb": msg2_fb,
                "msg3": msg3,
                "msg3_fb": msg3_fb,
            },
        )
        st.success(f"Шаблон сохранён: {template_name_to_save.strip()}")
        st.rerun()

with st.expander("📅 Настройки Schedule", expanded=False):
    col1, col2, col3 = st.columns(3)
    with col1:
        timezone = st.selectbox("Timezone", ["Europe/Amsterdam", "UTC", "America/New_York", "Asia/Tokyo"], index=0)
    with col2:
        start_time = st.time_input("Start Time", value=datetime.strptime("09:00", "%H:%M").time())
    with col3:
        end_time = st.time_input("End Time", value=datetime.strptime("18:00", "%H:%M").time())

account_option_labels = [f"{acc['name']} ({acc['id']})" if acc.get('name') else str(acc['id']) for acc in LINKEDIN_ACCOUNTS]
account_label_to_id = {label: acc['id'] for label, acc in zip(account_option_labels, LINKEDIN_ACCOUNTS)}

with st.expander("🔧 Настройки Campaign", expanded=False):
    campaign_name = st.text_input("Campaign Name", value=f"Auto Campaign — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    list_name = st.text_input("List Name", value=f"Auto List — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    
    if account_option_labels:
        selected_labels = st.multiselect(
            "LinkedIn Senders для кампании",
            options=account_option_labels,
            default=account_option_labels,
            help="Выберите только те аккаунты, которые точно активны в HeyReach",
        )
        selected_account_ids = [account_label_to_id[label] for label in selected_labels]
    else:
        st.warning("⚠️ LINKEDIN_ACCOUNTS не удалось загрузить из config.toml.")
        selected_account_ids = []

    exclude_contacted = st.checkbox("Exclude contacted from other campaigns", value=True)
    exclude_other_acc = st.checkbox("Exclude has other acc conversations", value=False)
    exclude_sender = st.checkbox("Exclude contacted from sender in other campaign", value=False)
    dedup_window_days = st.number_input(
        "Dedup window, days",
        min_value=0,
        max_value=365,
        value=30,
        help="Перед запуском исключить LinkedIn URLs, которые уже были в кампаниях за последние N дней.",
    )

if st.button("🚀 Запустить HeyReach Pipeline", type="primary"):
    if filtered_df.empty:
        st.error("Нет данных для запуска кампании. Примените фильтры или извлеките данные заново.")
        st.stop()

    # Проверяем, что хотя бы одно сообщение заполнено
    if not any([msg1.strip(), msg2.strip(), msg3.strip()]):
        st.error("Необходимо заполнить хотя бы одно сообщение в Sequence.")
        st.stop()

    sequence_errors = validate_sequence_fallbacks(
        {
            "msg1": msg1,
            "msg1_fb": msg1_fb,
            "msg2": msg2,
            "msg2_fb": msg2_fb,
            "msg3": msg3,
            "msg3_fb": msg3_fb,
        }
    )
    if sequence_errors:
        for error in sequence_errors:
            st.error(error)
        st.stop()

    with st.spinner("Запуск HeyReach Pipeline..."):
        campaign_df = filtered_df.copy()
        if dedup_window_days and "lead_linkedin_url" in campaign_df.columns:
            recent_urls = get_recent_campaign_lead_urls(int(dedup_window_days))
            if recent_urls:
                before_dedup = len(campaign_df)
                campaign_df = campaign_df[~campaign_df["lead_linkedin_url"].isin(recent_urls)]
                removed = before_dedup - len(campaign_df)
                if removed:
                    st.info(f"Dedup: исключено {removed} лидов за последние {int(dedup_window_days)} дней.")

        if campaign_df.empty:
            st.error("После dedup не осталось лидов для запуска кампании.")
            st.stop()

        # Сохраняем filtered_df во временный файл
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False, encoding='utf-8-sig') as tmp:
            campaign_df.to_csv(tmp, index=False)
            tmp_path = tmp.name

        try:
            if not selected_account_ids:
                raise ValueError("Не выбраны действующие LinkedIn senders. Выберите аккаунты в разделе Campaign settings.")

            result = run_pipeline_custom(
                csv_path=tmp_path,
                campaign_name=campaign_name,
                list_name=list_name,
                msg1=msg1, msg1_fb=msg1_fb,
                msg2=msg2, msg2_fb=msg2_fb,
                msg3=msg3, msg3_fb=msg3_fb,
                timezone=timezone,
                start_time=start_time.strftime("%H:%M:%S"),
                end_time=end_time.strftime("%H:%M:%S"),
                exclude_contacted=exclude_contacted,
                exclude_other_acc=exclude_other_acc,
                exclude_sender=exclude_sender,
                account_ids=selected_account_ids,
            )
            filters_snapshot = {
                "countries": sorted(final_countries),
                "position_tokens": position_tokens,
                "date_range": [str(date_range[0]), str(date_range[1])] if date_filter_active else None,
                "include_missing_position": include_missing_position,
                "include_missing_location": include_missing_location,
                "hide_unknown_locations": hide_unknown_locations,
                "last_message_search": last_message_search,
                "dedup_window_days": int(dedup_window_days),
                "selected_categories": selected_categories,
            }
            sequence_snapshot = {
                "msg1": msg1,
                "msg1_fb": msg1_fb,
                "msg2": msg2,
                "msg2_fb": msg2_fb,
                "msg3": msg3,
                "msg3_fb": msg3_fb,
                "timezone": timezone,
                "start_time": start_time.strftime("%H:%M:%S"),
                "end_time": end_time.strftime("%H:%M:%S"),
            }
            record_campaign_run(
                result,
                filters_snapshot=filters_snapshot,
                sequence_snapshot=sequence_snapshot,
                senders=selected_account_ids,
            )
            record_campaign_leads(
                campaign_id=int(result["campaignId"]),
                lead_urls=campaign_df.get("lead_linkedin_url", pd.Series(dtype=str)).dropna().astype(str).tolist(),
                created_at=result.get("createdAt"),
            )
            st.success("✅ Pipeline завершен!")
            st.json(result)
        except Exception as e:
            st.error(f"❌ Ошибка: {e}")
        finally:
            os.unlink(tmp_path)


render_campaign_history()
