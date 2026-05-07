#!/usr/bin/env python3
"""
normalize_locations.py v2.1
Нормализует messy LinkedIn локации из HeyReach экспорта.
Использует расширенные локальные словари + GeoNames API fallback с умной предобработкой.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Set
from tqdm import tqdm
import requests
import pandas as pd

# ================= CONFIG =================
GEO_CACHE_FILE = "geonames_cache.json"
LOCAL_CACHE_FILE = "local_location_cache.json"
GEO_API_URL = "https://secure.geonames.org/searchJSON"
REQUEST_TIMEOUT = 10
GEO_REQUEST_DELAY = 0.05  # seconds between API calls

# Стоп-слова для очистки запроса к GeoNames
GEO_QUERY_CLEANUP = [
    r'\bgreater\s+', r'\barea\b', r'\bmetropolitan\b', r'\bregion\b',
    r'\bmetro\b', r'\bcounty\b', r'\bstate\b', r'\bprovince\b',
    r'\bdistrict\b', r'\bzone\b', r'\bvicinity\b'
]

# Допустимые featureCode для городов (P = populated place)
VALID_FEATURE_CODES = {'PPL', 'PPLA', 'PPLA2', 'PPLA3', 'PPLA4', 'PPLC', 'PPLF', 'PPLG', 'PPLL', 'PPLR', 'PPLS', 'PPLW', 'PPLX'}

# Минимальное население для "серьёзного" города (можно снизить для мелких населённых пунктов)
MIN_POPULATION = 1000
# ==========================================

# 🌍 РАСШИРЕННЫЕ СЛОВАРИ (оставляем без изменений, только добавляем пару городов)
COUNTRIES: Dict[str, str] = {
    "united states": "US", "usa": "US", "us": "US", "america": "US", "north america": "US",
    "united kingdom": "GB", "uk": "GB", "great britain": "GB", "england": "GB", "scotland": "GB",
    "australia": "AU", "canada": "CA", "germany": "DE", "france": "FR", "italy": "IT",
    "spain": "ES", "netherlands": "NL", "belgium": "BE", "switzerland": "CH", "austria": "AT",
    "poland": "PL", "czech republic": "CZ", "czechia": "CZ", "hungary": "HU", "romania": "RO",
    "portugal": "PT", "ireland": "IE", "sweden": "SE", "norway": "NO", "denmark": "DK",
    "finland": "FI", "greece": "GR", "turkey": "TR", "israel": "IL", "uae": "AE",
    "united arab emirates": "AE", "emirates": "AE", "dubai": "AE", "abu dhabi": "AE",
    "saudi arabia": "SA", "ksa": "SA", "qatar": "QA", "bahrain": "BH", "kuwait": "KW",
    "india": "IN", "china": "CN", "japan": "JP", "south korea": "KR", "singapore": "SG",
    "malaysia": "MY", "thailand": "TH", "vietnam": "VN", "philippines": "PH", "indonesia": "ID",
    "new zealand": "NZ", "nz": "NZ", "brazil": "BR", "mexico": "MX", "argentina": "AR",
    "chile": "CL", "colombia": "CO", "peru": "PE", "south africa": "ZA", "nigeria": "NG",
    "kenya": "KE", "egypt": "EG", "morocco": "MA", "russia": "RU", "ukraine": "UA",
    "deutschland": "DE", "france métropolitaine": "FR", "polska": "PL", "italia": "IT",
    "españa": "ES", "espagne": "ES", "portugual": "PT", "nederland": "NL", "sverige": "SE",
    "norge": "NO", "danmark": "DK", "suomi": "FI", "éire": "IE", "österreich": "AT",
    "schweiz": "CH", "türkiye": "TR", "israil": "IL", "ישראל": "IL", "الإمارات": "AE",
    "المملكة العربية السعودية": "SA", "قطر": "QA", "البحرين": "BH", "الكويت": "KW",
    "भारत": "IN", "indien": "DE", "chine": "FR", "japón": "ES", "corea del sur": "ES",
    "brasil": "PT", "méxico": "MX", "argentina": "ES", "chile": "ES", "colombia": "ES",
    "perú": "ES", "sudáfrica": "ES", "nigéria": "FR", "kenya": "FR", "égypte": "FR",
    "россия": "RU", "україна": "UA", "belarus": "BY", "kazakhstan": "KZ", "uzbekistan": "UZ"
}

REGIONS: Dict[str, Tuple[str, str]] = {
    "nsw": ("AU", "New South Wales"), "new south wales": ("AU", "New South Wales"),
    "vic": ("AU", "Victoria"), "victoria": ("AU", "Victoria"),
    "qld": ("AU", "Queensland"), "queensland": ("AU", "Queensland"),
    "wa": ("AU", "Western Australia"), "western australia": ("AU", "Western Australia"),
    "sa": ("AU", "South Australia"), "south australia": ("AU", "South Australia"),
    "tas": ("AU", "Tasmania"), "tasmania": ("AU", "Tasmania"),
    "act": ("AU", "Australian Capital Territory"), "nt": ("AU", "Northern Territory"),
    "ca": ("US", "California"), "california": ("US", "California"),
    "ny": ("US", "New York"), "new york": ("US", "New York"),
    "tx": ("US", "Texas"), "texas": ("US", "Texas"),
    "fl": ("US", "Florida"), "florida": ("US", "Florida"),
    "il": ("US", "Illinois"), "illinois": ("US", "Illinois"),
    "pa": ("US", "Pennsylvania"), "pennsylvania": ("US", "Pennsylvania"),
    "oh": ("US", "Ohio"), "ohio": ("US", "Ohio"),
    "wa_state": ("US", "Washington"), "washington": ("US", "Washington"),
    "on": ("CA", "Ontario"), "ontario": ("CA", "Ontario"),
    "qc": ("CA", "Quebec"), "quebec": ("CA", "Quebec"),
    "bc": ("CA", "British Columbia"), "british columbia": ("CA", "British Columbia"),
    "ab": ("CA", "Alberta"), "alberta": ("CA", "Alberta"),
    "england": ("GB", "England"), "scotland": ("GB", "Scotland"),
    "wales": ("GB", "Wales"), "northern ireland": ("GB", "Northern Ireland"),
    "london": ("GB", "Greater London"),
    "dubai": ("AE", "Dubai"), "abu dhabi": ("AE", "Abu Dhabi"),
    "sharjah": ("AE", "Sharjah"), "ajman": ("AE", "Ajman"),
    "r ras al khaimah": ("AE", "Ras Al Khaimah"),
    "bayern": ("DE", "Bavaria"), "bavaria": ("DE", "Bavaria"),
    "nrw": ("DE", "North Rhine-Westphalia"), "berlin": ("DE", "Berlin"),
    "hamburg": ("DE", "Hamburg"), "baden-württemberg": ("DE", "Baden-Württemberg"),
    "mazowieckie": ("PL", "Masovian Voivodeship"), "wielkopolskie": ("PL", "Greater Poland"),
    "małopolskie": ("PL", "Lesser Poland"), "dolnośląskie": ("PL", "Lower Silesian"),
    "śląskie": ("PL", "Silesian"), "pomorskie": ("PL", "Pomeranian"),
    "łódzkie": ("PL", "Łódź Voivodeship"), "lubelskie": ("PL", "Lublin"),
}

CITY_COUNTRY_MAP: Dict[str, str] = {
    "sydney": "AU", "melbourne": "AU", "brisbane": "AU", "perth": "AU",
    "adelaide": "AU", "canberra": "AU", "gold coast": "AU", "newcastle": "AU",
    "wollongong": "AU", "hobart": "AU", "darwin": "AU", "townsville": "AU",
    "cairns": "AU", "geelong": "AU", "ballarat": "AU", "bendigo": "AU",
    "new york city": "US", "los angeles": "US", "chicago": "US", "houston": "US",
    "phoenix": "US", "philadelphia": "US", "san antonio": "US", "san diego": "US",
    "dallas": "US", "austin": "US", "san francisco": "US", "seattle": "US",
    "denver": "US", "washington dc": "US", "boston": "US", "miami": "US",
    "london": "GB", "manchester": "GB", "birmingham": "GB", "leeds": "GB",
    "glasgow": "GB", "liverpool": "GB", "bristol": "GB", "edinburgh": "GB",
    "dubai": "AE", "abu dhabi": "AE", "sharjah": "AE", "ajman": "AE",
    "warsaw": "PL", "krakow": "PL", "lodz": "PL", "wroclaw": "PL",
    "poznan": "PL", "gdansk": "PL", "szczecin": "PL", "bydgoszcz": "PL",
    "toronto": "CA", "montreal": "CA", "vancouver": "CA", "calgary": "CA",
    "ottawa": "CA", "edmonton": "CA", "winnipeg": "CA", "quebec city": "CA",
    "berlin": "DE", "munich": "DE", "hamburg": "DE", "cologne": "DE",
    "frankfurt": "DE", "stuttgart": "DE", "düsseldorf": "DE", "dortmund": "DE",
    "paris": "FR", "lyon": "FR", "marseille": "FR", "nice": "FR",
    "madrid": "ES", "barcelona": "ES", "valencia": "ES", "seville": "ES",
    "rome": "IT", "milan": "IT", "naples": "IT", "turin": "IT",
    "amsterdam": "NL", "rotterdam": "NL", "the hague": "NL", "utrecht": "NL",
    "zurich": "CH", "geneva": "CH", "basel": "CH", "bern": "CH",
    "vienna": "AT", "prague": "CZ", "budapest": "HU", "bucharest": "RO",
    "lisbon": "PT", "porto": "PT", "dublin": "IE", "stockholm": "SE",
    "oslo": "NO", "copenhagen": "DK", "helsinki": "FI", "athens": "GR",
    "istanbul": "TR", "ankara": "TR", "tel aviv": "IL", "jerusalem": "IL",
    "mumbai": "IN", "delhi": "IN", "bangalore": "IN", "hyderabad": "IN",
    "chennai": "IN", "kolkata": "IN", "pune": "IN", "ahmedabad": "IN",
    "shanghai": "CN", "beijing": "CN", "shenzhen": "CN", "guangzhou": "CN",
    "tokyo": "JP", "osaka": "JP", "kyoto": "JP", "yokohama": "JP",
    "seoul": "KR", "busan": "KR", "singapore": "SG", "kuala lumpur": "MY",
    "bangkok": "TH", "hanoi": "VN", "ho chi minh city": "VN", "manila": "PH",
    "jakarta": "ID", "auckland": "NZ", "wellington": "NZ", "christchurch": "NZ",
    "sao paulo": "BR", "rio de janeiro": "BR", "brasilia": "BR", "mexico city": "MX",
    "buenos aires": "AR", "bogota": "CO", "lima": "PE", "santiago": "CL",
    "cairo": "EG", "lagos": "NG", "nairobi": "KE", "johannesburg": "ZA",
    "cape town": "ZA", "casablanca": "MA",
    "moscow": "RU", "st petersburg": "RU", "kyiv": "UA", "minsk": "BY",
    "almaty": "KZ", "tashkent": "UZ",
    # Добавляем города из "Greater X Area"
    "brisbane area": "AU", "newcastle area": "AU", "sydney area": "AU",
    "adelaide area": "AU", "perth area": "AU", "canberra area": "AU",
    "tampa bay": "US", "chennai area": "IN", "leipzig area": "DE",
    "cologne bonn": "DE", "zurich area": "CH", "derby area": "GB",
    "paris region": "FR", "munich area": "DE"
}

# Набор токенов, которые точно не являются городами
SKIP_TOKENS = set(COUNTRIES.keys()) | set(REGIONS.keys()) | {"area", "metro", "greater", "and", "the"}


class LocationNormalizer:
    def __init__(self, geonames_username: Optional[str] = None):
        self.geonames_username = geonames_username
        self.local_cache = self._load_cache(LOCAL_CACHE_FILE)
        self.geo_cache = self._load_cache(GEO_CACHE_FILE)
        self.stats = {"local_match": 0, "geo_match": 0, "unknown": 0, "errors": 0}

    def _load_cache(self, path: str) -> Dict:
        p = Path(path)
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_caches(self):
        for cache, path in [(self.local_cache, LOCAL_CACHE_FILE), (self.geo_cache, GEO_CACHE_FILE)]:
            Path(path).write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")

    def _tokenize(self, text: str) -> List[str]:
        if not isinstance(text, str):
            return []
        text = re.sub(r"[^a-zA-Z0-9\s,./\-]", "", text)
        tokens = re.split(r"[,\./\-]+", text)
        return [t.strip().lower() for t in tokens if t.strip()]

    def _clean_geo_query(self, query: str) -> str:
        """Удаляем стоп-слова из запроса к GeoNames"""
        if not isinstance(query, str):
            return ""
        cleaned = query.lower()
        for pattern in GEO_QUERY_CLEANUP:
            cleaned = re.sub(pattern, ' ', cleaned, flags=re.I)
        return re.sub(r'\s+', ' ', cleaned).strip()

    def _is_valid_geo_result(self, result: Dict) -> bool:
        """Проверяем, что результат — реальный город, а не аэропорт/церковь/исторический объект"""
        feature_code = result.get('featureCode', '')
        feature_class = result.get('featureClass', '')
        population = int(result.get('population', 0) or 0)
        name = result.get('name', '').lower()
        
        # Отсекаем явно неподходящие объекты
        if feature_class != 'P':  # Только populated places
            return False
        if feature_code and feature_code not in VALID_FEATURE_CODES:
            return False
        # Исключаем аэропорты, станции, церкви и т.п. по названию
        skip_keywords = {'airport', 'station', 'church', 'mission', 'school', 'historical', 'park', 'museum'}
        if any(kw in name for kw in skip_keywords):
            return False
        # Для мелких населённых пунктов можно снизить порог, но лучше требовать мин. население
        if population < MIN_POPULATION:
            return False
        return True

    def normalize_local(self, raw: str) -> Optional[Dict]:
        if not isinstance(raw, str):
            return None
        tokens = self._tokenize(raw)
        if not tokens:
            return None

        country_code, country_name, region, city = "", "", "", ""
        full_lower = raw.lower().strip()
        
        if full_lower in COUNTRIES:
            code = COUNTRIES[full_lower]
            return {"country_code": code, "country_name": full_lower.title(), "region": "", "city": ""}

        # Scan backwards for country
        for token in reversed(tokens):
            if country_code: break
            if token in COUNTRIES:
                country_code = COUNTRIES[token]
                country_name = token.title()
            elif token in CITY_COUNTRY_MAP:
                country_code = CITY_COUNTRY_MAP[token]
                city = token.title()
                country_name = next((k for k, v in COUNTRIES.items() if v == country_code), country_code).title()

        # Scan for regions
        for token in tokens:
            if token in REGIONS:
                code, rname = REGIONS[token]
                if not country_code or country_code == code:
                    region = rname
                    if not country_code:
                        country_code = code
                        country_name = next((k for k, v in COUNTRIES.items() if v == code), code).title()

        # Extract city if not found
        if not city:
            for token in tokens:
                if token in SKIP_TOKENS:
                    continue
                if len(token) > 2 and (not country_code or CITY_COUNTRY_MAP.get(token) == country_code):
                    city = token.title()
                    break

        # Handle "Greater X Area"
        match = re.search(r"greater\s+([\w\s]+?)\s+area", raw, re.I)
        if match and not city:
            city = match.group(1).strip().title()

        if not country_code:
            return None
            
        return {"country_code": country_code, "country_name": country_name, "region": region, "city": city}

    def normalize_geo(self, raw: str) -> Dict:
        """Минималистичный запрос к GeoNames без сложной валидации"""
        if not self.geonames_username or not isinstance(raw, str):
            return {"country_code": "", "country_name": "", "region": "", "city": ""}

        cache_key = raw.lower().strip()
        if cache_key in self.geo_cache:
            return self.geo_cache[cache_key]

        try:
            # Простой запрос: берём первый результат, без фильтров
            url = (f"{GEO_API_URL}?q={requests.utils.quote(raw)}"
                f"&maxRows=1&username={self.geonames_username}&lang=en")
            
            resp = requests.get(url, timeout=REQUEST_TIMEOUT)
            
            # 🔍 Логируем детали при ошибках
            if resp.status_code != 200:
                print(f"\n⚠️ GeoNames HTTP {resp.status_code} for '{raw}': {resp.text[:150]}")
                if resp.status_code == 401:
                    print("💡 Проверьте: аккаунт активирован на geonames.org/manageaccount ?")
                time.sleep(1)
                return {"country_code": "", "country_name": "", "region": "", "city": ""}
            
            data = resp.json()
            
            if data.get("totalResultsCount", 0) > 0:
                top = data["geonames"][0]
                res = {
                    "country_code": top.get("countryCode", ""),
                    "country_name": top.get("countryName", ""),
                    "region": top.get("adminName1", ""),
                    "city": top.get("name", top.get("adminName2", ""))
                }
                self.geo_cache[cache_key] = res
                return res
            else:
                # Ничего не найдено — пробуем упрощённый запрос (убираем "Greater", "Area" и т.п.)
                simplified = re.sub(r'\b(greater|area|metropolitan|region|metro)\b', '', raw, flags=re.I).strip()
                if simplified and simplified != raw:
                    return self.normalize_geo(simplified)  # рекурсивный вызов с упрощённым запросом
                    
        except Exception as e:
            print(f"\n⚠️ GeoNames error for '{raw}': {type(e).__name__}: {e}")
            time.sleep(1)
            
        # Кэшируем пустой результат, чтобы не запрашивать повторно
        self.geo_cache[cache_key] = {"country_code": "", "country_name": "", "region": "", "city": ""}
        return self.geo_cache[cache_key]

    def normalize(self, raw: str) -> Dict:
        if not raw or not isinstance(raw, str) or not raw.strip():
            return {"country_code": "", "country_name": "", "region": "", "city": "", "status": "empty"}
            
        raw_clean = raw.strip()
        cache_key = raw_clean.lower()
        
        if cache_key in self.local_cache:
            self.stats["local_match"] += 1
            return {**self.local_cache[cache_key], "status": "local_cache"}
            
        res = self.normalize_local(raw_clean)
        if res:
            self.local_cache[cache_key] = res
            self.stats["local_match"] += 1
            return {**res, "status": "local_dict"}
            
        if self.geonames_username:
            time.sleep(GEO_REQUEST_DELAY)
            res = self.normalize_geo(raw_clean)
            self.local_cache[cache_key] = res
            self.stats["geo_match"] += 1
            return {**res, "status": "geo_api" if res["country_code"] else "unknown"}
            
        self.stats["unknown"] += 1
        return {"country_code": "", "country_name": "", "region": "", "city": "", "status": "unknown"}

    def save_stats(self):
        Path("normalization_stats.json").write_text(json.dumps(self.stats, indent=2), encoding="utf-8")


def normalize_locations_df(df: pd.DataFrame, location_col: str = "lead_location", geonames_username: str = "") -> pd.DataFrame:
    """Нормализует локации в DataFrame"""
    df = df.copy()
    normalizer = LocationNormalizer(geonames_username=geonames_username)
    
    norm_fields = ["country_code", "country_name", "region", "city", "location_status"]
    
    # Добавляем новые колонки если их нет
    for field in norm_fields:
        if field not in df.columns:
            df[field] = ""
    
    print(f"📊 Processing {len(df)} rows...")
    for idx, row in tqdm(df.iterrows(), desc="Normalizing", unit="row"):
        raw_loc = row.get(location_col, "")
        norm = normalizer.normalize(raw_loc)
        
        for field in norm_fields:
            df.at[idx, field] = norm.get(field, "")
    
    normalizer.save_stats()
    normalizer._save_caches()
    
    print("\n✅ Normalization DONE!")
    print(f"📊 Stats: {normalizer.stats}")
    return df


def main():
    parser = argparse.ArgumentParser(description="Normalize locations in HeyReach export")
    parser.add_argument("input_csv", help="Path to heyreach_export.csv")
    parser.add_argument("-o", "--output", default="heyreach_locations_normalized_alex.csv", help="Output CSV path")
    parser.add_argument("-c", "--col", default="lead_location", help="Column name containing raw locations")
    # 🔧 Исправлена опечатка: было "qude", стало "qudef"
    parser.add_argument("-u", "--geonames-username", default="", help="GeoNames API username")
    args = parser.parse_args()

    input_path = Path(args.input_csv)
    if not input_path.exists():
        raise SystemExit(f"❌ File not found: {input_path}")

    print(f"📖 Reading {input_path.name}...")
    with input_path.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames)
        rows = list(reader)

    if args.col not in fieldnames:
        print(f"⚠️ Column '{args.col}' not found. Available: {fieldnames}")
        args.col = input("🔍 Enter correct location column name: ").strip()
        if args.col not in fieldnames:
            raise SystemExit("❌ Invalid column name")

    print(f"🔧 Initializing normalizer (GeoNames: {'ON' if args.geonames_username else 'OFF'})...")
    normalizer = LocationNormalizer(geonames_username=args.geonames_username)

    norm_fields = ["country_code", "country_name", "region", "city", "location_status"]
    output_fields = fieldnames + norm_fields

    print(f"📊 Processing {len(rows)} rows...")
    with Path(args.output).open("w", encoding="utf-8-sig", newline="") as out_f:
        writer = csv.DictWriter(out_f, fieldnames=output_fields)
        writer.writeheader()

        for row in tqdm(rows, desc="Normalizing", unit="row"):
            raw_loc = row.get(args.col, "")
            norm = normalizer.normalize(raw_loc)
            
            for field in norm_fields:
                row[field] = norm.get(field, "")
            
            writer.writerow(row)

    normalizer.save_stats()
    normalizer._save_caches()
    
    print("\n✅ DONE!")
    print(f"📁 Output: {args.output}")
    print(f"📊 Stats: {normalizer.stats}")
    print(f"💡 Tip: Filter with `df[df['country_code']=='AE']` for UAE leads")


if __name__ == "__main__":
    main()
