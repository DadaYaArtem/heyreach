import streamlit as st
import pandas as pd
import io
import tempfile
import os
from datetime import datetime, timedelta
import sys
sys.path.append('/home/qudef/data_100/interexy-intership/heyreach-data-filtraition')
from location_normalizer import normalize_locations_df
from list_and_campaign_creation import run_pipeline_custom, load_linkedin_accounts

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

st.title("📊 Lead Data Filter & Export")
st.markdown("Загрузите CSV, настройте фильтры и скачайте отфильтрованные данные.")

# 1️⃣ Загрузка файла
uploaded_file = st.file_uploader("📤 Загрузите CSV-файл", type=["csv"])
if uploaded_file is None:
    st.info("👆 Ожидание файла...")
    st.stop()

# 2️⃣ Чтение и предобработка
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

if st.session_state.get("normalized") and st.session_state.get("normalized_df") is not None:
    df = st.session_state["normalized_df"]
else:
    try:
        df = pd.read_csv(io.BytesIO(uploaded_bytes), dtype=str)
    except Exception as e:
        st.error(f"❌ Ошибка чтения CSV: {e}")
        st.stop()
    df.columns = df.columns.str.strip()

# Проверяем, нормализованы ли данные
normalized_cols = {"country_code", "country_name", "region", "city", "location_status"}
is_normalized = normalized_cols.issubset(set(df.columns))

if not is_normalized:
    st.warning("⚠️ Данные не нормализованы. Рекомендуется нормализовать локации для корректной фильтрации.")
    if st.button("🔧 Нормализовать локации", type="primary"):
        with st.spinner("Нормализация локаций... Это может занять время."):
            normalized_df = normalize_locations_df(df)
            st.session_state["normalized_df"] = normalized_df
            st.session_state["normalized"] = True
            df = normalized_df
            is_normalized = True
        st.success("✅ Нормализация завершена!")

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

if st.sidebar.button("🔄 Сбросить всё", type="secondary"):
    st.rerun()

# 3️⃣ Фильтр по позициям (если колонка есть)
position_filters = []
selected_categories = []
if has_position_col:
    st.sidebar.subheader("👔 Фильтр по позициям")
    
    # Категории позиций
    for category_name, keywords in POSITION_CATEGORIES.items():
        if st.sidebar.checkbox(category_name):
            selected_categories.append(keywords)
    
    # Или ручной выбор позиций
    if all_positions_in_data:
        st.sidebar.subheader("🔎 Или выберите позиции вручную")
        manual_positions = st.sidebar.multiselect(
            "Позиции",
            options=all_positions_in_data,
            default=[]
        )
        if manual_positions:
            position_filters.extend(manual_positions)
    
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
    if selected_categories or position_filters:
        position_mask = pd.Series(False, index=filtered_df.index)

        # Фильтр по категориям
        for keywords in selected_categories:
            category_mask = filtered_df["lead_position"].str.contains(
                "|".join(keywords), case=False, na=False
            )
            position_mask |= category_mask

        # Фильтр по ручным позициям
        if position_filters:
            manual_mask = filtered_df["lead_position"].isin(position_filters)
            position_mask |= manual_mask

        # Включаем лидов без позиции, если нужно
        if include_missing_position:
            position_mask |= filtered_df["lead_position"].isna()
    else:
        # Нет выбранных категорий/позиции: либо все, либо только заполненные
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
    file_name="filtered_leads_full.csv",
    mime="text/csv",
    type="primary"
)

# 7️⃣ Настройки HeyReach Pipeline
st.header("🚀 HeyReach Campaign Pipeline")

with st.expander("⚙️ Настройки Sequence (сообщения)", expanded=True):
    col1, col2 = st.columns(2)
    with col1:
        msg1 = st.text_area("MSG 1", value="Hi {FIRST_NAME}, I came across your profile and would love to connect!", height=80)
        msg1_fb = st.text_area("MSG 1 Fallback", value="Hi there, I came across your profile and would love to connect!", height=80)
        msg2 = st.text_area("MSG 2", value="Hi {FIRST_NAME}, thanks for connecting! Would love to explore how we might work together.", height=80)
        msg2_fb = st.text_area("MSG 2 Fallback", value="Hi there, thanks for connecting! Would love to explore how we might work together.", height=80)
    with col2:
        msg3 = st.text_area("MSG 3", value="Hi {FIRST_NAME}, just following up in case my last message got buried!", height=80)
        msg3_fb = st.text_area("MSG 3 Fallback", value="Hi there, just following up in case my last message got buried!", height=80)

with st.expander("📅 Настройки Schedule", expanded=False):
    col1, col2, col3 = st.columns(3)
    with col1:
        timezone = st.selectbox("Timezone", ["Europe/Amsterdam", "UTC", "America/New_York", "Asia/Tokyo"], index=0)
    with col2:
        start_time = st.time_input("Start Time", value=datetime.strptime("09:00", "%H:%M").time())
    with col3:
        end_time = st.time_input("End Time", value=datetime.strptime("18:00", "%H:%M").time())

accounts = load_linkedin_accounts()
account_option_labels = [f"{acc['name']} ({acc['id']})" if acc.get('name') else str(acc['id']) for acc in accounts]
account_label_to_id = {label: acc['id'] for label, acc in zip(account_option_labels, accounts)}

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
        st.warning("⚠️ LINKEDIN_ACCOUNTS не удалось загрузить из .env или он пуст.")
        selected_account_ids = []

    exclude_contacted = st.checkbox("Exclude contacted from other campaigns", value=True)
    exclude_other_acc = st.checkbox("Exclude has other acc conversations", value=False)
    exclude_sender = st.checkbox("Exclude contacted from sender in other campaign", value=False)

if st.button("🚀 Запустить HeyReach Pipeline", type="primary"):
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