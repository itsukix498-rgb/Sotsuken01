"""メタデータの判定を同じ設定で何回かくり返したとき、答えがどれくらい変わるかを数える。

入力は scripts/run_metadata.py が保存した details.csv（1回分＝1つの表）。
1行は「論文・正解のデータセット・列」の組で、AIの答え（ai）と、正解と比べた結果（status）を持つ。

数えるもの（列ごと）
    答えが毎回同じ割合 … すべての回に出てくる組のうち、AIの答え（ai）が毎回同じだったものの割合
    回ごとの一致率     … 正解が分かる組のうち、status が「一致」だったものの割合（回ごと）。その最小と最大
元の論文を渡せたかどうか（has_original）で分けた集計も出せる。
"""

from __future__ import annotations

import pandas as pd

KEY = ["row_id", "truth_dataset", "field"]
UNKNOWN_TRUTH = "正解が不明"
EXACT = "一致"


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    """比べやすいように、空の答えを "" にそろえ、同じ組が2行あれば先の1行だけ残す。"""
    df = df.copy()
    df["ai"] = df["ai"].fillna("").astype(str).str.strip()
    return df.drop_duplicates(subset=KEY, keep="first")


def merge_runs(runs: list[pd.DataFrame]) -> pd.DataFrame:
    """回ごとの details を、組（論文・正解のデータセット・列）で横に並べる。すべての回にある組だけを残す。"""
    if len(runs) < 2:
        raise ValueError("くらべるには2回分以上の結果が必要です")
    merged = None
    for i, df in enumerate(runs, start=1):
        part = _normalize(df)[KEY + ["venue", "has_original", "ai", "status"]].rename(
            columns={"ai": f"ai_{i}", "status": f"status_{i}"})
        if merged is None:
            merged = part
        else:
            merged = merged.merge(part.drop(columns=["venue", "has_original"]), on=KEY, how="inner")
    n = len(runs)
    merged["same_answer"] = merged[[f"ai_{i}" for i in range(1, n + 1)]].nunique(axis=1) == 1
    # 正解が不明の組は、一致率には使わない（答えが同じかどうかだけ数える）
    merged["truth_known"] = merged["status_1"] != UNKNOWN_TRUTH
    return merged


def agreement_by_field(merged: pd.DataFrame, n_runs: int) -> pd.DataFrame:
    """列ごとに、答えが毎回同じだった割合と、回ごとの一致率を表にする。"""
    rows = []
    for field, g in merged.groupby("field", sort=False):
        known = g[g["truth_known"]]
        rates = [(known[f"status_{i}"] == EXACT).mean() if len(known) else None for i in range(1, n_runs + 1)]
        valid = [r for r in rates if r is not None]
        rows.append({
            "列": field, "比べた組": len(g), "答えが毎回同じ": int(g["same_answer"].sum()),
            "答えが毎回同じ割合": round(g["same_answer"].mean(), 3),
            "正解が分かる組": len(known),
            **{f"{i}回目の一致率": None if r is None else round(r, 3) for i, r in enumerate(rates, start=1)},
            "一致率の最小": round(min(valid), 3) if valid else None,
            "一致率の最大": round(max(valid), 3) if valid else None,
        })
    return pd.DataFrame(rows)


def agreement_by_original(merged: pd.DataFrame) -> pd.DataFrame:
    """元の論文を渡せたデータセットと、渡せなかったデータセットで、答えが毎回同じだった割合を比べる。"""
    rows = []
    for has_original, g in merged.groupby("has_original"):
        rows.append({"元の論文": "あり" if bool(has_original) else "なし",
                     "データセット": g[["row_id", "truth_dataset"]].drop_duplicates().shape[0],
                     "比べた組": len(g), "答えが毎回同じ割合": round(g["same_answer"].mean(), 3)})
    return pd.DataFrame(rows)
