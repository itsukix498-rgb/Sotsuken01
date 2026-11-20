"""データセットのメタデータを判定するとき、LLMに渡す材料を作る。

論文の全文は渡さず、次の文だけを渡す（参考文献の章より前の本文から）。
    ・データセットの名前を含む文
    ・メタデータの手がかりになる言い回しを含む文
      （参加者・学習者の段階・授業や学習の方法・国・人数・集めた年・データの集め方 など）
手がかりの多い文を優先して、最大 MAX_META_SENTENCES 文まで、本文に出てきた順に並べる。

データセットの名前は、AI（段階3の判定）が論文から挙げたものを使う。先生のデータセットの名前は使わない。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from research.llm_input import find_references_start

MAX_META_SENTENCES = 40  # 渡す文の上限
MAX_SENTENCE_CHARS = 400  # 1文の長さの上限

COUNTRIES = (
    "United States|USA|U\\.S\\.|America|Canada|Mexico|Brazil|Chile|Colombia|Peru|Argentina|Ecuador|Uruguay|"
    "United Kingdom|UK|England|Scotland|Ireland|Germany|France|Spain|Portugal|Italy|Netherlands|Belgium|"
    "Switzerland|Austria|Sweden|Norway|Finland|Denmark|Estonia|Poland|Czech|Greece|Turkey|Israel|Russia|"
    "China|Japan|Korea|Taiwan|Hong Kong|Singapore|India|Pakistan|Bangladesh|Indonesia|Malaysia|Philippines|"
    "Vietnam|Thailand|Saudi Arabia|United Arab Emirates|Qatar|Egypt|Nigeria|Kenya|Ghana|South Africa|"
    "Australia|New Zealand"
)
# 手がかりの種類ごとの言い回し（1つの文がいくつの種類に当てはまるかで、優先度を決める）
META_PATTERNS = {
    "participants": r"\b(participants?|students?|learners?|pupils?|teachers?|instructors?|users?|respondents?|children)\b",
    "level": r"\b(grades? \d+|\d+(st|nd|rd|th)[- ]grade(rs)?|K-?12|kindergarten|(elementary|primary|middle|secondary|high)[- ]school|"
             r"undergraduates?|graduate students?|universit(y|ies)|colleges?|freshm[ae]n|professionals?|employees|workers)\b",
    "setting": r"\b(courses?|MOOCs?|online|blended|classrooms?|in-class|lab(oratory)? (study|experiment)|experiments?|"
               r"tutor(ing)? systems?|ITS|platforms?|LMS|Moodle|Canvas|Blackboard|lectures?|videos?|homework|"
               r"exercises?|assignments?|quiz(zes)?|exams?|tests?|questionnaires?|surveys?|essays?|writing)\b",
    "country": rf"\b({COUNTRIES})\b",
    "size": r"(\b[nN]\s*=\s*\d|\b\d[\d,]*\s+(students|participants|learners|users|pupils|children|teachers|records|rows|"
            r"interactions|responses|logs|events|submissions|essays|questions|items|attempts|sessions|courses|schools))",
    "years": r"\b(19|20)\d{2}\b",
    "collection": r"\b(log(s|ged|ging)?|clickstream|trace data|interaction data|collected|gathered|recorded|scraped|crawled|"
                  r"API|simulat\w*|transcri\w*|sensors?|eye[- ]track\w*|EEG|physiological)\b",
    "dataset": r"\bdata ?sets?\b",
}
_REGEXES = {k: re.compile(v, re.IGNORECASE) for k, v in META_PATTERNS.items()}
_REGEXES["country"] = re.compile(META_PATTERNS["country"])  # 国名は大文字で始まるものだけ（"us" などの誤りを避ける）


MAX_PAGES_TOTAL_CHARS = 15000  # データセットのページの文章を、全部でこの文字数まで渡す


@dataclass
class MetaInput:
    title: str
    datasets: list[str] = field(default_factory=list)  # メタデータを答えてほしいデータセットの名前（AIが論文から挙げたもの）
    sentences: list[str] = field(default_factory=list)
    # データセットのページの文章（meta_v2 から）：(データセットの番号, URL, 文章)
    pages: list[tuple[str, str, str]] = field(default_factory=list)
    # データセットの元の論文から選んだ文（meta_v3 から）：(データセットの番号, 元の論文の題名, [文])
    originals: list[tuple[str, str, list[str]]] = field(default_factory=list)

    def render_originals(self) -> str:
        if not self.originals:
            return "(no original papers available)"
        return "\n\n".join(f"[{i}] {title}\n" + "\n".join(f"- {s}" for s in sents)
                           for i, title, sents in self.originals)

    @property
    def ids(self) -> list[str]:
        return [f"D{i}" for i in range(1, len(self.datasets) + 1)]

    def render_datasets(self) -> str:
        return "\n".join(f"{i}: {name}" for i, name in zip(self.ids, self.datasets)) or "(none)"

    def render_sentences(self) -> str:
        return "\n".join(f"- {s}" for s in self.sentences) or "(no relevant sentences found)"

    def render_pages(self) -> str:
        if not self.pages:
            return "(no data set pages available)"
        return "\n\n".join(f"[{i}] {url}\n{text}" for i, url, text in self.pages)


def attach_pages(item: MetaInput, pages: list[tuple[str, str, str]], limit: int = MAX_PAGES_TOTAL_CHARS) -> MetaInput:
    """データセットのページの文章を付ける。全部で limit 文字を超えないよう、1ページあたりの長さをそろえて切る。"""
    pages = [(i, url, text.strip()) for i, url, text in pages if text and text.strip()]
    if pages:
        each = max(800, limit // len(pages))
        item.pages = [(i, url, text[:each]) for i, url, text in pages]
    return item


def _split_sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", text).strip()
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])", flat) if len(s) >= 20]


def sentence_score(sentence: str, dataset_names: list[str]) -> int:
    """手がかりの多さ。データセットの名前を含む文は特に優先する。"""
    score = sum(1 for r in _REGEXES.values() if r.search(sentence))
    lower = sentence.lower()
    if any(n and len(n) >= 3 and n.lower() in lower for n in dataset_names):
        score += 3
    return score


def build_metadata_input(title: str, page_texts: list[str], dataset_names: list[str]) -> MetaInput:
    full_text = "\n\n".join(page_texts)
    body = full_text[:find_references_start(full_text)]
    sentences = _split_sentences(body)
    scored = [(sentence_score(s, dataset_names), i, s) for i, s in enumerate(sentences)]
    # 手がかりが2種類以上ある文（またはデータセットの名前を含む文）を、優先度の高い順に選び、本文の順に戻す
    picked = sorted([t for t in scored if t[0] >= 2], key=lambda t: (-t[0], t[1]))[:MAX_META_SENTENCES]
    picked.sort(key=lambda t: t[1])
    return MetaInput(title=title, datasets=list(dataset_names),
                     sentences=[s[:MAX_SENTENCE_CHARS] for _, _, s in picked])
