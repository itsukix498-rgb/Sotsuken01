"""データセットのメタデータを LLM に判定させるための部品（プロンプトの読み込み・答えの形の確認・正解と同じ形への変換）。

判定そのもの（LLMを呼ぶ・答えの形が違えばやり直させる・答えを保存する）は research/judge.py の Judge を使う。
"""

from __future__ import annotations

import re

from research.judge import Prompt, load_prompt
from research.metadata_input import MetaInput
from research.metadata_truth import DatasetMeta, normalize_country, parse_years

LEVELS = {"E", "M", "H", "K-12", "PK-12", "U", "P", "V"}
ENVIRONMENTS = {"F", "I", "L", "N"}
METHODS = {"L", "M", "T", "P", "Q", "E", "W"}
INSTRUMENTS = {"L", "S", "Q", "T", "W", "M", "B"}
CONTINENTS = {"north america", "south america", "europe", "africa", "asia", "australia and oceania", "worldwide"}
TOPIC_PATTERN = re.compile(r"^(V|\d{2,4})$")


class MetaPrompt(Prompt):
    """メタデータ判定用のプロンプト。論文ごとの問題文に、データセットの一覧と本文の文を差し込む。"""

    def render_user(self, item: MetaInput) -> str:  # type: ignore[override]
        values = {
            "title": item.title,
            "datasets": item.render_datasets(),
            "sentences": item.render_sentences(),
            "pages": item.render_pages(),
            "originals": item.render_originals(),
            "ids": ", ".join(item.ids) or "(none)",
        }
        text = self.user_template
        for key, value in values.items():
            text = text.replace("{{" + key + "}}", value)
        return text


def load_meta_prompt(version: str = "meta_v1") -> MetaPrompt:
    p = load_prompt(version)
    return MetaPrompt(version=p.version, system=p.system, user_template=p.user_template)


def _codes_ok(value, allowed: set[str] | None = None, pattern: re.Pattern | None = None) -> bool:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return False
    if allowed is not None:
        return all(v.strip().upper() in allowed for v in value)
    if pattern is not None:
        return all(pattern.match(v.strip().upper()) for v in value)
    return True


def validate_meta(answer, item: MetaInput) -> list[str]:
    """答えが決められた形かを確かめ、違う点を英語の短い文で返す（空なら合格）。"""
    if not isinstance(answer, dict) or not isinstance(answer.get("datasets"), list):
        return ['The answer must be a JSON object with a "datasets" list.']
    problems = []
    items = answer["datasets"]
    ids = [d.get("id") for d in items if isinstance(d, dict)]
    if sorted(ids) != sorted(item.ids):
        problems.append(f'"datasets" must contain exactly these ids, each once: {", ".join(item.ids) or "(none)"}.')
    for i, d in enumerate(items):
        if not isinstance(d, dict):
            problems.append(f"datasets[{i}] must be an object.")
            continue
        if not _codes_ok(d.get("topic", []), pattern=TOPIC_PATTERN):
            problems.append(f'datasets[{i}].topic must be a list of ISCED codes (2-4 digits) or ["V"].')
        if not _codes_ok(d.get("level", []), LEVELS):
            problems.append(f'datasets[{i}].level must be a list of: {", ".join(sorted(LEVELS))}.')
        env = d.get("environment")
        if env is not None and (not isinstance(env, str) or env.strip().upper() not in ENVIRONMENTS):
            problems.append(f'datasets[{i}].environment must be one of F, I, L, N, or null.')
        if not _codes_ok(d.get("method", []), METHODS):
            problems.append(f'datasets[{i}].method must be a list of: {", ".join(sorted(METHODS))}.')
        if not _codes_ok(d.get("instrument", []), INSTRUMENTS):
            problems.append(f'datasets[{i}].instrument must be a list of: {", ".join(sorted(INSTRUMENTS))}.')
        if not _codes_ok(d.get("country", [])):
            problems.append(f"datasets[{i}].country must be a list of country names.")
        cont = d.get("continent", [])
        if not isinstance(cont, list) or not all(isinstance(c, str) and c.strip().lower() in CONTINENTS for c in cont):
            problems.append(f'datasets[{i}].continent must be a list of: {", ".join(sorted(CONTINENTS))}.')
        students = d.get("students")
        if students is not None and not (isinstance(students, int) and not isinstance(students, bool)):
            problems.append(f"datasets[{i}].students must be an integer or null.")
        years = d.get("years")
        if years is not None and not (isinstance(years, str) and re.fullmatch(r"\d{4}(-\d{4})?", years.strip())):
            problems.append(f'datasets[{i}].years must be "YYYY", "YYYY-YYYY", or null.')
        if not isinstance(d.get("evidence", []), list):
            problems.append(f"datasets[{i}].evidence must be a list of sentences.")
    return problems


def to_meta(name: str, d: dict) -> DatasetMeta:
    """AIの答え（1つのデータセット）を、正解（research/metadata_truth.py）と同じ形に直す。"""
    upper = lambda xs: {x.strip().upper() for x in xs or [] if x.strip()} or None  # noqa: E731
    env = (d.get("environment") or "").strip().upper()
    return DatasetMeta(
        name=name,
        topic=upper(d.get("topic")),
        level=upper(d.get("level")),
        environment=env or None,
        method=upper(d.get("method")),
        country={normalize_country(c) for c in d.get("country") or [] if c.strip()} or None,
        continent={re.sub(r"\s+", " ", c.strip().lower()) for c in d.get("continent") or [] if c.strip()} or None,
        students=d.get("students") if isinstance(d.get("students"), int) else None,
        years=parse_years(d.get("years")),
        instrument=upper(d.get("instrument")),
    )
