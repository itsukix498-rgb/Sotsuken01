"""データセットのメタデータについて、AIの答えと正解（research/metadata_truth.py）を列ごとに比べる。

比べ方（研究資料/メタデータ_正解の形と比べ方.md の案）
    記号の集合（教えている内容・学習者の段階・学習の方法・国・大陸・集め方）
        完全一致：集合が同じ／一部一致：重なりがある。適合率・再現率は、記号1つずつを数える
        学習者の段階は、K-12 を小中高（E・M・H）のどれとも一致とみなす「ゆるい比べ方」も出す
        教えている内容は、番号の上2桁（大分類）が合えば一致とみなす「大まかな比べ方」も出す
    記号1つ（授業の環境）… 同じなら一致
    数（学習者の数）… 差が10%以内なら一致（2倍以内も参考に数える）
    年の範囲（集めた年）… 始めと終わりが同じなら一致、期間が重なれば一部一致

正解が不明（None）のものは一致率の計算から外し、「AIも『分からない』と答えたか」を別に数える。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from research.metadata_truth import DatasetMeta

SET_FIELDS = ("topic", "level", "method", "country", "continent", "instrument")
FIELDS = ("topic", "level", "environment", "method", "country", "continent", "students", "years", "instrument")
FIELD_LABELS = {
    "topic": "教えている内容", "level": "学習者の段階", "environment": "授業の環境", "method": "学習の方法",
    "country": "国", "continent": "大陸", "students": "学習者の数", "years": "集めた年", "instrument": "集め方",
}
K12 = {"E", "M", "H", "K-12"}

EXACT, PARTIAL, MISS = "一致", "一部一致", "不一致"


def _lenient_level(codes: set[str]) -> set[str]:
    """学習者の段階のゆるい比べ方：小中高（E・M・H・K-12）をまとめて K-12 とみなす。"""
    return {"K-12" if c in K12 or c == "PK-12" else c for c in codes}


def _broad_topic(codes: set[str]) -> set[str]:
    """教えている内容の大まかな比べ方：番号の上2桁（大分類）にそろえる。"""
    return {c if c == "V" else c[:2] for c in codes}


@dataclass
class FieldResult:
    status: str | None  # 一致 / 一部一致 / 不一致 / None（正解が不明）
    tp: int = 0  # 正解にもAIにもある記号の数（記号の集合の列だけ）
    fp: int = 0  # AIだけにある記号の数
    fn: int = 0  # 正解だけにある記号の数
    ai_unknown: bool = False  # AIが「分からない」と答えたか


def compare_sets(truth: set[str] | None, pred: set[str] | None) -> FieldResult:
    ai_unknown = not pred
    if truth is None:
        return FieldResult(None, ai_unknown=ai_unknown)
    pred = pred or set()
    tp, fp, fn = len(truth & pred), len(pred - truth), len(truth - pred)
    status = EXACT if truth == pred else PARTIAL if tp else MISS
    return FieldResult(status, tp, fp, fn, ai_unknown)


def compare_single(truth: str | None, pred: str | None) -> FieldResult:
    if truth is None:
        return FieldResult(None, ai_unknown=not pred)
    return FieldResult(EXACT if pred == truth else MISS, ai_unknown=not pred)


def compare_number(truth: int | None, pred: int | None, tolerance: float = 0.10) -> FieldResult:
    """差が tolerance（初期値10%）以内なら一致、2倍以内なら一部一致。"""
    if truth is None:
        return FieldResult(None, ai_unknown=pred is None)
    if pred is None or pred <= 0 or truth <= 0:
        return FieldResult(MISS, ai_unknown=pred is None)
    if abs(pred - truth) <= tolerance * truth:
        return FieldResult(EXACT)
    return FieldResult(PARTIAL if 0.5 <= pred / truth <= 2 else MISS)


def compare_years(truth: tuple[int, int] | None, pred: tuple[int, int] | None) -> FieldResult:
    if truth is None:
        return FieldResult(None, ai_unknown=pred is None)
    if pred is None:
        return FieldResult(MISS, ai_unknown=True)
    if pred == truth:
        return FieldResult(EXACT)
    overlap = pred[0] <= truth[1] and truth[0] <= pred[1]
    return FieldResult(PARTIAL if overlap else MISS)


def compare(truth: DatasetMeta, pred: DatasetMeta) -> dict[str, FieldResult]:
    """1つのデータセットについて、列ごとの比べた結果を返す（ゆるい比べ方・大まかな比べ方も含む）。"""
    out = {f: compare_sets(getattr(truth, f), getattr(pred, f)) for f in SET_FIELDS}
    out["environment"] = compare_single(truth.environment, pred.environment)
    out["students"] = compare_number(truth.students, pred.students)
    out["years"] = compare_years(truth.years, pred.years)
    out["level_lenient"] = compare_sets(_lenient_level(truth.level) if truth.level else None,
                                        _lenient_level(pred.level) if pred.level else None)
    out["topic_broad"] = compare_sets(_broad_topic(truth.topic) if truth.topic else None,
                                      _broad_topic(pred.topic) if pred.topic else None)
    return out


@dataclass
class FieldSummary:
    known: int = 0  # 正解が分かっているデータセットの数
    exact: int = 0
    partial: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0
    unknown_truth: int = 0  # 正解が不明のデータセットの数
    unknown_ai_said_unknown: int = 0  # そのうち、AIも「分からない」と答えた数
    statuses: list[str] = field(default_factory=list)

    def add(self, r: FieldResult) -> None:
        if r.status is None:
            self.unknown_truth += 1
            self.unknown_ai_said_unknown += int(r.ai_unknown)
            return
        self.known += 1
        self.exact += int(r.status == EXACT)
        self.partial += int(r.status == PARTIAL)
        self.tp, self.fp, self.fn = self.tp + r.tp, self.fp + r.fp, self.fn + r.fn
        self.statuses.append(r.status)

    @property
    def exact_rate(self) -> float | None:
        return self.exact / self.known if self.known else None

    @property
    def any_match_rate(self) -> float | None:
        """一致＋一部一致の割合。"""
        return (self.exact + self.partial) / self.known if self.known else None

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None

    def as_row(self) -> dict:
        pct = lambda x: None if x is None else round(x, 3)  # noqa: E731
        return {"正解が分かる数": self.known, "一致": self.exact, "一部一致": self.partial,
                "一致率": pct(self.exact_rate), "一致＋一部一致の割合": pct(self.any_match_rate),
                "適合率": pct(self.precision), "再現率": pct(self.recall),
                "正解が不明の数": self.unknown_truth, "そのうちAIも不明と答えた": self.unknown_ai_said_unknown}
