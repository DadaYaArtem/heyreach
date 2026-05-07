from __future__ import annotations


REGION_HIERARCHY: dict[str, dict[str, list[str]]] = {
    "Europe": {
        "DACH": ["DE", "AT", "CH"],
        "Nordics": ["SE", "NO", "DK", "FI", "IS"],
        "Benelux": ["BE", "NL", "LU"],
        "Iberia": ["ES", "PT"],
        "France": ["FR"],
        "Italy & Greece": ["IT", "GR"],
        "UK & Ireland": ["GB", "IE"],
        "Baltics": ["EE", "LV", "LT"],
        "Eastern Europe (EU)": ["PL", "CZ", "SK", "HU", "RO", "BG", "HR", "SI"],
        "Eastern Europe (non-EU)": ["UA", "MD", "RS", "AL", "MK", "BA", "ME", "XK"],
        "Mediterranean Islands": ["CY", "MT"],
    },
    "MENA": {
        "GCC": ["AE", "SA", "QA", "BH", "KW", "OM"],
        "Levant": ["IL", "JO", "LB"],
        "North Africa": ["EG", "MA", "TN", "DZ"],
        "Turkey": ["TR"],
    },
    "Asia-Pacific": {
        "ANZ": ["AU", "NZ"],
        "East Asia (Developed)": ["JP", "KR", "TW", "HK", "SG"],
        "China": ["CN"],
        "SEA": ["MY", "TH", "VN", "PH", "ID"],
        "South Asia": ["IN", "PK", "BD", "LK"],
    },
    "Americas": {
        "USA": ["US"],
        "Canada": ["CA"],
        "LATAM": ["BR", "MX", "AR", "CL", "CO", "PE", "UY"],
    },
    "Sub-Saharan Africa": {
        "South Africa": ["ZA"],
        "West Africa": ["NG", "GH", "CI", "SN"],
        "East Africa": ["KE", "TZ", "UG", "RW", "ET"],
    },
}

EU_27 = {
    "AT",
    "BE",
    "BG",
    "HR",
    "CY",
    "CZ",
    "DK",
    "EE",
    "FI",
    "FR",
    "DE",
    "GR",
    "HU",
    "IE",
    "IT",
    "LV",
    "LT",
    "LU",
    "MT",
    "NL",
    "PL",
    "PT",
    "RO",
    "SK",
    "SI",
    "ES",
    "SE",
}


def countries_for_macro(macro_region: str) -> set[str]:
    subregions = REGION_HIERARCHY.get(macro_region, {})
    return {code for codes in subregions.values() for code in codes}


def countries_for_subregion(macro_region: str, subregion: str) -> set[str]:
    return set(REGION_HIERARCHY.get(macro_region, {}).get(subregion, []))


def all_hierarchy_countries() -> set[str]:
    return {code for macro in REGION_HIERARCHY for code in countries_for_macro(macro)}


def merge_country_selections(*groups: list[str] | set[str] | tuple[str, ...]) -> list[str]:
    return sorted({code for group in groups for code in group})
