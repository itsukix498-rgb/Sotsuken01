"""データセットのメタデータの正解を、先生のデータセット（Selected datasets シート）から読む。

シートでは、多くの値が記号（コード）で書かれている（3行目に記号の意味がある）。
答え合わせがしやすいよう、列ごとに次の形に直す。

    記号の集合   … 教えている内容（ISCED の番号）、学習者の段階、学習の方法、集め方、国、大陸、ファイルの種類
    記号1つ      … 授業の環境、説明書があるか
    数           … 学習者の数、データの件数
    年の範囲     … 集めた年（始めの年, 終わりの年）

「?」「-」「N/A」や空欄は「不明」（None）にする。先生も分からなかったもの。

この表は手元で答え合わせに使うだけで、外部（LLMなど）には送らない。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from research.ground_truth import DS_ALT, DS_NAME, _read_sheet, name_key

# Selected datasets シートの列名（2行目）
COLUMNS = {
    "topic": "Teaching topic related to the data set",
    "level": "Level of students who are represented in the data set or whom the data set is aimed for",
    "environment": "Teaching environment for the data set collection",
    "method": "Learning context or teaching method applied during the data collection",
    "country": "Country/-ies where the data set originated",
    "continent": "Continent(s) where the data set originated",
    "students": "Number of students (or other participants / unique user IDs)",
    "rows": "Number of data points (rows, records)",
    "years": "Year(s) when data were collected",
    "filetype": "Data file type",
    "instrument": "Data collection instrument",
    "dictionary": "Does the data set have a data dictionary (e.g., documentation, readme file) that is clearly apparent?",
}
UNKNOWN = {"", "?", "-", "n/a", "na", "unknown", "unclear", "none", "null"}

# 国名の書き方をそろえる（よく出る別名だけ）
COUNTRY_ALIASES = {
    "usa": "usa", "us": "usa", "u.s.": "usa", "u.s.a.": "usa", "united states": "usa",
    "united states of america": "usa", "america": "usa",
    "uk": "uk", "u.k.": "uk", "united kingdom": "uk", "england": "uk", "great britain": "uk", "britain": "uk",
    "south korea": "south korea", "korea": "south korea", "republic of korea": "south korea",
    "various": "various", "multiple": "various", "worldwide": "various", "international": "various",
}


def _is_unknown(value) -> bool:
    return value is None or (isinstance(value, float) and value != value) or str(value).strip().lower() in UNKNOWN


def parse_codes(value, upper: bool = True) -> set[str] | None:
    """「M, H」のような記号の並びを集合にする。不明なら None。"""
    if _is_unknown(value):
        return None
    parts = re.split(r"[,;/\n]| and ", str(value))
    codes = {p.strip().strip(".").upper() if upper else p.strip().strip(".") for p in parts}
    codes = {c for c in codes if c and c.lower() not in UNKNOWN}
    return codes or None


def parse_topic(value) -> set[str] | None:
    """教えている内容（ISCED の番号、または V＝さまざま）。「054,」「05, 071, 031」などを番号の集合にする。"""
    if _is_unknown(value):
        return None
    codes = set(re.findall(r"\b\d{2,4}\b", str(value)))
    if re.search(r"(?i)\bV\b|various", str(value)):
        codes.add("V")
    return codes or None


def normalize_country(name: str) -> str:
    n = re.sub(r"\s+", " ", name.strip().strip(".").lower())
    return COUNTRY_ALIASES.get(n, n)


def parse_countries(value) -> set[str] | None:
    codes = parse_codes(value, upper=False)
    return {normalize_country(c) for c in codes} if codes else None


def parse_continents(value) -> set[str] | None:
    codes = parse_codes(value, upper=False)
    return {re.sub(r"\s+", " ", c.lower()) for c in codes} if codes else None


def parse_int(value) -> int | None:
    """「12,345」「~300」「1 234」などから整数を取り出す。不明なら None。"""
    if _is_unknown(value):
        return None
    text = str(value)
    m = re.search(r"\d[\d,\s.]*", text)
    if not m:
        return None
    digits = re.sub(r"[,\s]", "", m.group(0))
    digits = digits.split(".")[0] if re.fullmatch(r"\d+\.\d+", digits) else digits.replace(".", "")
    return int(digits) if digits else None


def parse_years(value) -> tuple[int, int] | None:
    """「2019-2022」→(2019, 2022)、「2019」→(2019, 2019)。不明なら None。"""
    if _is_unknown(value):
        return None
    years = [int(y) for y in re.findall(r"(?:19|20)\d{2}", str(value))]
    if not years:
        return None
    return min(years), max(years)


@dataclass
class DatasetMeta:
    name: str
    topic: set[str] | None = None
    level: set[str] | None = None
    environment: str | None = None
    method: set[str] | None = None
    country: set[str] | None = None
    continent: set[str] | None = None
    students: int | None = None
    rows: int | None = None
    years: tuple[int, int] | None = None
    filetype: set[str] | None = None
    instrument: set[str] | None = None
    dictionary: str | None = None


def meta_from_row(name: str, row) -> DatasetMeta:
    """シートの1行（列名で引ける辞書や Series）から、整えたメタデータを作る。"""
    env = parse_codes(row.get(COLUMNS["environment"]))
    dic = parse_codes(row.get(COLUMNS["dictionary"]))
    return DatasetMeta(
        name=name,
        topic=parse_topic(row.get(COLUMNS["topic"])),
        level=parse_codes(row.get(COLUMNS["level"])),
        environment=sorted(env)[0] if env else None,
        method=parse_codes(row.get(COLUMNS["method"])),
        country=parse_countries(row.get(COLUMNS["country"])),
        continent=parse_continents(row.get(COLUMNS["continent"])),
        students=parse_int(row.get(COLUMNS["students"])),
        rows=parse_int(row.get(COLUMNS["rows"])),
        years=parse_years(row.get(COLUMNS["years"])),
        filetype=parse_codes(row.get(COLUMNS["filetype"])),
        instrument=parse_codes(row.get(COLUMNS["instrument"])),
        dictionary=sorted(dic)[0] if dic else None,
    )


def load_metadata(xlsx: str | Path) -> dict[str, DatasetMeta]:
    """Selected datasets を読み、データセットの名前と別名の両方から引ける辞書にする（ground_truth.load_datasets と同じ引き方）。"""
    df = _read_sheet(Path(xlsx), "Selected datasets")
    index: dict[str, DatasetMeta] = {}
    for _, r in df.iterrows():
        name = "" if _is_unknown(r.get(DS_NAME)) else str(r[DS_NAME]).strip()
        if not name:
            continue
        meta = meta_from_row(name, r)
        index.setdefault(name_key(name), meta)
        alt = r.get(DS_ALT)
        for a in re.split(r"[;,]", "" if _is_unknown(alt) else str(alt)):
            if name_key(a):
                index.setdefault(name_key(a), meta)
    return index
