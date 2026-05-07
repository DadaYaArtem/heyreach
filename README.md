# HeyReach Lead Filter

## Setup

```bash
pip install -r requirements.txt
cp config.toml.example config.toml
```

Fill `config.toml`:

```toml
heyreach_api_key = "your_heyreach_api_key"
geonames_username = "" # optional; empty disables GeoNames API fallback

[[linkedin_accounts]]
id = 11111
name = "John Doe"

[[linkedin_accounts]]
id = 22222
name = "Jane Doe"
```

Streamlit Cloud can use the same TOML structure in `.streamlit/secrets.toml`.

API-fetched conversations and campaign history are cached in local SQLite storage: `leads.db`.
The Campaigns History section stores filter/sequence snapshots after each UI pipeline run and can refresh live status/progress stats from HeyReach.
The geography sidebar uses a hierarchical region selector backed by `region_utils.py`.
Sequence templates and recent campaign lead URLs are stored in `leads.db` for reuse and deduplication.

## Run UI

```bash
streamlit run app.py
```

## Standalone Commands

```bash
python location_normalizer.py heyreach_export.csv -o normalized.csv

python list_and_campaign_creation.py --csv filtered_leads.csv \
  --campaign-name "Test campaign" --list-name "Test list"

python list_and_campaign_creation.py --rerun-from-snapshot 123456
```

## Checks

```bash
python -m unittest discover -s tests
python -m py_compile app.py db.py filter_utils.py region_utils.py campaign_utils.py list_and_campaign_creation.py location_normalizer.py leads_to_csv.py heyreach_automation.py tests/test_db.py tests/test_filter_utils.py tests/test_campaign_api_helpers.py tests/test_region_utils.py tests/test_campaign_utils.py
```
