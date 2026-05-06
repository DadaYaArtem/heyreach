import streamlit as st
import pandas as pd
import io
import tempfile
import os
import json
import requests
import time
from datetime import datetime, timedelta
import sys
sys.path.append('/home/qudef/data_100/interexy-intership/heyreach-data-filtraition')
from location_normalizer import normalize_locations_df
from list_and_campaign_creation import run_pipeline_custom, load_linkedin_accounts, LINKEDIN_ACCOUNTS, API_KEY

# ================= CONFIG =================
st.set_page_config(page_title="🎯 Lead Filter Dashboard", layout="wide")

DISPLAY_COLS = [
    "sender_name", "lead_linkedin_url", "lead_first_name", 
    "lead_last_name", "last_message_text", "country_code", "country_name", "region", "city", "lead_position"
]

REGION_MAP = {
    "🇪🇺 EU (All 27)": [
        "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", 
        "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU", "MT", "NL", 
        "PL", "PT", "RO", "SK", "SI", "ES", "SE"
    ],
    "🇬🇧 UK & Ireland": ["GB", "IE"],
    "🌍 Middle East": ["AE", "SA", "QA", "BH", "KW", "OM", "IL", "EG", "JO", "LB"],
    "🇺🇸 US": ["US"],
    "🌏 AU & Rich Asia": ["AU", "NZ", "SG", "HK", "JP", "KR", "TW", "MY"],
    "🏔️ DACH": ["DE", "AT", "CH"],
    "🌲 Nordics": ["SE", "NO", "DK", "FI", "IS"],
    "🇵🇱 Poland": ["PL"],
}

POSITION_CATEGORIES = {
    "👑 Executive/C-Suite": ["ceo", "cto", "cfo", "coo", "chief", "director", "executive", "president", "vp", "vice president"],
    "⚙️ Engineering/Tech": ["engineer", "developer", "architect", "programmer", "coder", "software", "tech", "it"],
    "🎯 Leadership": ["lead", "head", "manager", "senior", "principal", "staff"],
    "📊 Analyst/Research": ["analyst", "researcher", "scientist", "data", "business analyst"],
    "🚀 Founder/Co-founder": ["founder", "co-founder", "entrepreneur"],
    "📈 Sales/Marketing": ["sales", "marketing", "product", "growth", "business development"],
}
# ==========================================

# API settings for data extraction
BASE_URL = "https://api.heyreach.io/api/public"
CONVERSATIONS_ENDPOINT = "inbox/GetConversationsV2"
RATE_LIMIT_PER_MIN = 300
PAGE_LIMIT = 100
MAX_PAGES = 500

def fetch_conversations_for_account_sync(account_id: int, account_name: str, progress_bar=None, status_text=None):
    """Synchronous version of conversation fetching for Streamlit"""
    headers = {
        "X-API-KEY": API_KEY,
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

            # Deduplicate by conversation_id
            for item in items:
                conv_id = item.get("id")
                if conv_id and conv_id not in seen_conv_ids:
                    seen_conv_ids.add(conv_id)
                    all_conversations.append(item)

            if len(items) < PAGE_LIMIT:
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
    else:
        st.error("❌ Не удалось загрузить аккаунты из config.toml")
        st.stop()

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
                conversations = fetch_conversations_for_account_sync(
                    account_id=account['id'],
                    account_name=account.get('name', str(account['id'])),
                    progress_bar=progress_bar,
                    status_text=status_text
                )

                if conversations:
                    df_temp = conversations_to_dataframe(conversations, account)
                    all_dataframes.append(df_temp)
                    total_conversations += len(conversations)
                    status_text.text(f"Извлечено {total_conversations} conversations...")

            if all_dataframes:
                df = pd.concat(all_dataframes, ignore_index=True)
                st.session_state["extracted_df"] = df
                st.session_state["extraction_timestamp"] = datetime.now()
                st.success(f"✅ Извлечено {total_conversations} conversations из {len(selected_accounts)} аккаунтов!")
            else:
                st.error("Не удалось извлечь данные. Проверьте API ключ и аккаунты.")
                st.stop()

        progress_bar.empty()
        status_text.empty()

    # Проверяем, есть ли извлеченные данные
    if "extracted_df" not in st.session_state:
        st.info("👆 Выберите аккаунты и нажмите 'Извлечь данные лидов' для начала работы.")
        st.stop()

    df = st.session_state["extracted_df"]

# 3️⃣ Предобработка данных (общая для обоих режимов)

# Проверяем, нормализованы ли данные
normalized_cols = {"country_code", "country_name", "region", "city", "location_status"}
is_normalized = normalized_cols.issubset(set(df.columns))

if is_normalized:
    # Проверяем актуальность нормализации для API режима
    if data_source == "🌐 Извлечь из HeyReach API":
        extraction_timestamp = st.session_state.get("extraction_timestamp")
        normalized_timestamp = st.session_state.get("normalized_timestamp")
        if not (normalized_timestamp and extraction_timestamp and normalized_timestamp >= extraction_timestamp):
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
            normalized_df = normalize_locations_df(df)
            st.session_state["normalized_df"] = normalized_df
            st.session_state["normalized"] = True
            st.session_state["normalized_timestamp"] = datetime.now()
            df = normalized_df
            is_normalized = True
        st.success("✅ Нормализация завершена!")
        st.rerun()

if not is_normalized:
    st.stop()

required_cols = {"country_code", "last_message_at"}
missing_cols = required_cols - set(df.columns)
if missing_cols:
    st.error(f"❌ Отсутствуют колонки: {', '.join(missing_cols)}")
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
st.sidebar.subheader("🌍 Быстрый выбор по регионам")
checked_regions = [name for name in REGION_MAP if st.sidebar.checkbox(name)]

if checked_regions:
    final_countries = list({code for name in checked_regions for code in REGION_MAP[name]})
else:
    st.sidebar.subheader("🔎 Или выберите страны вручную")
    if all_countries_in_data:
        final_countries = st.sidebar.multiselect(
            "Country Codes",
            options=all_countries_in_data,
            default=all_countries_in_data
        )
    else:
        final_countries = []
        st.sidebar.warning("⚠️ В файле нет валидных country_code")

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
        "Введите текст для поиска в позициях:",
        placeholder="например: engineer, manager, director",
        help="Будут найдены позиции, содержащие введенный текст (регистронезависимо)"
    ).strip()

    # Показываем подсказку о найденных позициях
    if position_search:
        matching_positions = df["lead_position"].str.contains(position_search, case=False, na=False).sum()
        st.sidebar.caption(f"📊 Найдено позиций: {matching_positions}")

    # Включить лидов без позиции
    include_missing_position = st.sidebar.checkbox("Включить лидов без позиции", value=True)
else:
    include_missing_position = True
    st.sidebar.info("⚠️ Колонка 'lead_position' не найдена в файле")

# 4️⃣ Фильтр по location
st.sidebar.subheader("📍 Фильтр по location")
include_missing_location = st.sidebar.checkbox("Включить лидов без location", value=True)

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
    if selected_categories or position_search:
        position_mask = pd.Series(False, index=filtered_df.index)

        # Фильтр по категориям
        for keywords in selected_categories:
            category_mask = filtered_df["lead_position"].str.contains(
                "|".join(keywords), case=False, na=False
            )
            position_mask |= category_mask

        # Фильтр по поисковому тексту
        if position_search:
            search_mask = filtered_df["lead_position"].str.contains(
                position_search, case=False, na=False
            )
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

# 5️⃣ Вывод результатов
st.divider()
col1, col2 = st.columns(2)
col1.metric("📦 Всего записей", f"{len(df):,}")
col2.metric("🎯 Отфильтровано", f"{len(filtered_df):,}")

if filtered_df.empty:
    st.warning("😕 Нет данных, соответствующих текущим фильтрам.")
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
    col1, col2 = st.columns(2)
    with col1:
        msg1 = st.text_area("MSG 1", value="", placeholder="Hi {FIRST_NAME}, I came across your profile and would love to connect!", height=80)
        msg1_fb = st.text_area("MSG 1 Fallback", value="", placeholder="Hi there, I came across your profile and would love to connect!", height=80)
        msg2 = st.text_area("MSG 2", value="", placeholder="Hi {FIRST_NAME}, thanks for connecting! Would love to explore how we might work together.", height=80)
        msg2_fb = st.text_area("MSG 2 Fallback", value="", placeholder="Hi there, thanks for connecting! Would love to explore how we might work together.", height=80)
    with col2:
        msg3 = st.text_area("MSG 3", value="", placeholder="Hi {FIRST_NAME}, just following up in case my last message got buried!", height=80)
        msg3_fb = st.text_area("MSG 3 Fallback", value="", placeholder="Hi there, just following up in case my last message got buried!", height=80)

    # Показываем превью sequence
    messages_count = sum(1 for msg in [msg1, msg2, msg3] if msg.strip())
    if messages_count > 0:
        st.caption(f"📝 Будет отправлено сообщений: {messages_count}")
    else:
        st.caption("⚠️ Заполните хотя бы одно сообщение")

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

if st.button("🚀 Запустить HeyReach Pipeline", type="primary"):
    if filtered_df.empty:
        st.error("Нет данных для запуска кампании. Примените фильтры или извлеките данные заново.")
        st.stop()

    # Проверяем, что хотя бы одно сообщение заполнено
    if not any([msg1.strip(), msg2.strip(), msg3.strip()]):
        st.error("Необходимо заполнить хотя бы одно сообщение в Sequence.")
        st.stop()

    with st.spinner("Запуск HeyReach Pipeline..."):
        # Сохраняем filtered_df во временный файл
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False, encoding='utf-8-sig') as tmp:
            filtered_df.to_csv(tmp, index=False)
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
            st.success("✅ Pipeline завершен!")
            st.json(result)
        except Exception as e:
            st.error(f"❌ Ошибка: {e}")
        finally:
            os.unlink(tmp_path)