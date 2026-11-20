"""データセットのメタデータ（正解の読み込み・比べ方・LLMに渡す材料・答えの形の確認）のテスト。値はすべて架空のもの。"""

import json

from research.meta_judge import MetaPrompt, load_meta_prompt, to_meta, validate_meta
from research.metadata_eval import EXACT, MISS, PARTIAL, FieldSummary, compare, compare_number, compare_sets, compare_years
from research.metadata_input import build_metadata_input
from research.metadata_truth import (
    COLUMNS,
    DatasetMeta,
    meta_from_row,
    parse_codes,
    parse_countries,
    parse_int,
    parse_topic,
    parse_years,
)


# --- 正解の読み込み -------------------------------------------------------------------

def test_parse_codes_and_unknown():
    assert parse_codes("M, H") == {"M", "H"}
    assert parse_codes("K-12") == {"K-12"}
    assert parse_codes("?") is None
    assert parse_codes(None) is None
    assert parse_codes("-") is None


def test_parse_topic():
    assert parse_topic("054,") == {"054"}
    assert parse_topic("05, 071, 031") == {"05", "071", "031"}
    assert parse_topic("V") == {"V"}
    assert parse_topic("?") is None


def test_parse_countries():
    assert parse_countries("USA") == {"usa"}
    assert parse_countries("United States, UK") == {"usa", "uk"}
    assert parse_countries("various") == {"various"}


def test_parse_int_and_years():
    assert parse_int("12,345") == 12345
    assert parse_int("~300") == 300
    assert parse_int("?") is None
    assert parse_years("2019-2022") == (2019, 2022)
    assert parse_years("2018") == (2018, 2018)
    assert parse_years("2019-") == (2019, 2019)
    assert parse_years("?") is None


def test_meta_from_row():
    row = {COLUMNS["topic"]: "054,", COLUMNS["level"]: "M, H", COLUMNS["environment"]: "F",
           COLUMNS["method"]: "T", COLUMNS["country"]: "USA", COLUMNS["continent"]: "North America",
           COLUMNS["students"]: "1,200", COLUMNS["years"]: "2019-2020", COLUMNS["instrument"]: "L",
           COLUMNS["rows"]: "50000", COLUMNS["filetype"]: "CSV", COLUMNS["dictionary"]: "Y"}
    m = meta_from_row("Fake Logs", row)
    assert m.topic == {"054"} and m.level == {"M", "H"} and m.environment == "F"
    assert m.country == {"usa"} and m.continent == {"north america"}
    assert m.students == 1200 and m.years == (2019, 2020) and m.dictionary == "Y"


# --- 比べ方 ------------------------------------------------------------------------------

def test_compare_sets():
    assert compare_sets({"M", "H"}, {"M", "H"}).status == EXACT
    r = compare_sets({"M", "H"}, {"M"})
    assert (r.status, r.tp, r.fp, r.fn) == (PARTIAL, 1, 0, 1)
    assert compare_sets({"U"}, {"M"}).status == MISS
    # 正解が不明なら比べない。AIも分からないと答えたかを記録する
    r = compare_sets(None, None)
    assert r.status is None and r.ai_unknown


def test_compare_number_and_years():
    assert compare_number(1000, 1050).status == EXACT
    assert compare_number(1000, 1600).status == PARTIAL
    assert compare_number(1000, 5000).status == MISS
    assert compare_number(1000, None).status == MISS
    assert compare_years((2019, 2022), (2019, 2022)).status == EXACT
    assert compare_years((2019, 2022), (2020, 2020)).status == PARTIAL
    assert compare_years((2019, 2022), (2010, 2011)).status == MISS


def test_lenient_level_and_broad_topic():
    truth = DatasetMeta("x", level={"K-12"}, topic={"054"})
    pred = DatasetMeta("x", level={"M"}, topic={"05"})
    r = compare(truth, pred)
    assert r["level"].status == MISS and r["level_lenient"].status == EXACT
    assert r["topic"].status == MISS and r["topic_broad"].status == EXACT


def test_field_summary():
    s = FieldSummary()
    for r in (compare_sets({"M"}, {"M"}), compare_sets({"U"}, {"M"}), compare_sets(None, None)):
        s.add(r)
    row = s.as_row()
    assert row["正解が分かる数"] == 2 and row["一致"] == 1 and row["一致率"] == 0.5
    assert row["正解が不明の数"] == 1 and row["そのうちAIも不明と答えた"] == 1


# --- LLMに渡す材料 -----------------------------------------------------------------------

PAGES = [
    "Introduction. We study learning in middle school mathematics. Prior work is reviewed here.",
    "Data. The Fraction Logs data set contains responses of 812 seventh-grade students who used a tutoring "
    "system in 14 schools in the United States during 2018. The weather was nice. Each record is one attempt.",
    "References\n[1] A. Author. Some paper. 2017.",
]


def test_build_metadata_input_picks_relevant_sentences():
    item = build_metadata_input("Fake paper", PAGES, ["Fraction Logs"])
    joined = " ".join(item.sentences)
    assert "812 seventh-grade students" in joined
    assert "The weather was nice." not in joined
    assert "Some paper" not in joined  # 参考文献の章は使わない
    assert item.ids == ["D1"] and "D1: Fraction Logs" in item.render_datasets()


def test_meta_prompt_renders():
    prompt = load_meta_prompt("meta_v1")
    assert isinstance(prompt, MetaPrompt)
    item = build_metadata_input("Fake paper", PAGES, ["Fraction Logs"])
    text = prompt.render_user(item)
    assert "Fake paper" in text and "D1: Fraction Logs" in text and "{{" not in text


# --- 答えの形の確認と変換 --------------------------------------------------------------------

GOOD = {"datasets": [{"id": "D1", "topic": ["054"], "level": ["M"], "environment": "F", "method": ["T"],
                      "country": ["United States"], "continent": ["North America"], "students": 812,
                      "years": "2018", "instrument": ["L"], "evidence": ["sentence"]}]}


def test_validate_meta():
    item = build_metadata_input("Fake paper", PAGES, ["Fraction Logs"])
    assert validate_meta(GOOD, item) == []
    bad = json.loads(json.dumps(GOOD))
    bad["datasets"][0]["level"] = ["grade 7"]
    bad["datasets"][0]["students"] = "812"
    problems = validate_meta(bad, item)
    assert any("level" in p for p in problems) and any("students" in p for p in problems)
    assert validate_meta({"datasets": []}, item)  # id が足りない


def test_to_meta():
    m = to_meta("Fraction Logs", GOOD["datasets"][0])
    assert m.country == {"usa"} and m.continent == {"north america"}
    assert m.level == {"M"} and m.years == (2018, 2018) and m.students == 812
