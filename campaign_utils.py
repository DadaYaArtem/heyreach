from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pandas as pd

from filter_utils import position_tokens_mask


def validate_sequence_fallbacks(messages: dict[str, str]) -> list[str]:
    errors = []
    for msg_key, fallback_key in [("msg1", "msg1_fb"), ("msg2", "msg2_fb"), ("msg3", "msg3_fb")]:
        message = messages.get(msg_key, "") or ""
        fallback = messages.get(fallback_key, "") or ""
        if "{FIRST_NAME}" in message and not fallback.strip():
            errors.append(f"{fallback_key} is required when {msg_key} contains {{FIRST_NAME}}")
    return errors


def filter_conversations_by_snapshot(df: pd.DataFrame, filters_snapshot: dict[str, Any]) -> pd.DataFrame:
    filtered = df.copy()

    countries = filters_snapshot.get("countries") or []
    if countries and "country_code" in filtered.columns:
        filtered = filtered[filtered["country_code"].isin(countries)]

    date_range = filters_snapshot.get("date_range")
    if date_range and len(date_range) == 2 and "last_message_at" in filtered.columns:
        dates = pd.to_datetime(filtered["last_message_at"], errors="coerce")
        start = pd.Timestamp(date_range[0])
        end = pd.Timestamp(date_range[1]) + timedelta(days=1)
        filtered = filtered[dates.notna() & (dates >= start) & (dates < end)]

    tokens = filters_snapshot.get("position_tokens") or []
    if tokens and "lead_position" in filtered.columns:
        positions = filtered["lead_position"].fillna("").astype(str).str.strip().str.lower()
        filtered = filtered[position_tokens_mask(positions, tokens)]

    if not filters_snapshot.get("include_missing_location", True) and "lead_location" in filtered.columns:
        filtered = filtered[filtered["lead_location"].notna() & (filtered["lead_location"] != "")]

    if not filters_snapshot.get("include_missing_position", True) and "lead_position" in filtered.columns:
        filtered = filtered[filtered["lead_position"].notna() & (filtered["lead_position"] != "")]

    return filtered


def parse_json_snapshot(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    return json.loads(raw)
