import re

import pandas as pd


def parse_position_tokens(raw_search: str) -> list[str]:
    """Split a comma/pipe separated position search into normalized tokens."""
    if not raw_search:
        return []

    tokens = []
    seen = set()
    for token in re.split(r"[,|]", raw_search):
        normalized = token.strip().lower()
        if normalized and normalized not in seen:
            tokens.append(normalized)
            seen.add(normalized)

    return tokens


def build_position_pattern(tokens: list[str]) -> str:
    return "|".join(re.escape(token) for token in tokens)


def position_tokens_mask(series: pd.Series, tokens: list[str]) -> pd.Series:
    if not tokens:
        return pd.Series(False, index=series.index)

    return series.str.contains(
        build_position_pattern(tokens),
        case=False,
        na=False,
        regex=True,
    )


def count_position_token_matches(series: pd.Series, tokens: list[str]) -> dict[str, int]:
    return {
        token: int(series.str.contains(re.escape(token), case=False, na=False, regex=True).sum())
        for token in tokens
    }
