"""メタデータの判定をくり返したときのばらつきの数え方のテスト。値はすべて架空のもの。"""

from datetime import datetime

import pandas as pd
import pytest

from research.meta_repeat import agreement_by_field, agreement_by_original, merge_runs
from scripts.run_metadata import output_dir_name


def _run(rows):
    """(row_id, 正解のデータセット, 列, AIの答え, 比べた結果, 元の論文あり) の並びから details の表を作る。"""
    return pd.DataFrame([{"row_id": r, "venue": "EDM", "title": "架空の論文", "truth_dataset": d, "ai_dataset": d,
                          "has_page": False, "has_original": o, "field": f, "truth": "", "ai": a, "status": s}
                         for r, d, f, a, s, o in rows])


def test_同じ答えと変わった答えを数える():
    r1 = _run([("p1", "DataA", "国", "Japan", "一致", True),
               ("p1", "DataA", "学習者の数", "", "不一致", True),
               ("p2", "DataB", "国", "Spain", "不一致", False)])
    r2 = _run([("p1", "DataA", "国", "Japan", "一致", True),
               ("p1", "DataA", "学習者の数", "120", "一致", True),
               ("p2", "DataB", "国", "Spain", "不一致", False)])
    merged = merge_runs([r1, r2])
    assert merged["same_answer"].tolist() == [True, False, True]

    by_field = agreement_by_field(merged, 2).set_index("列")
    assert by_field.loc["国", "答えが毎回同じ割合"] == 1.0
    assert by_field.loc["国", "1回目の一致率"] == 0.5
    assert by_field.loc["学習者の数", "1回目の一致率"] == 0.0
    assert by_field.loc["学習者の数", "2回目の一致率"] == 1.0
    assert by_field.loc["学習者の数", "一致率の最小"] == 0.0
    assert by_field.loc["学習者の数", "一致率の最大"] == 1.0


def test_空の答えはそろえて比べる():
    r1 = _run([("p1", "DataA", "集めた年", None, "不一致", False)])
    r2 = _run([("p1", "DataA", "集めた年", "", "不一致", False)])
    assert merge_runs([r1, r2])["same_answer"].all()


def test_正解が不明の組は一致率に入れない():
    r1 = _run([("p1", "DataA", "国", "Japan", "正解が不明", False), ("p2", "DataB", "国", "Spain", "一致", False)])
    r2 = _run([("p1", "DataA", "国", "Japan", "正解が不明", False), ("p2", "DataB", "国", "Spain", "一致", False)])
    row = agreement_by_field(merge_runs([r1, r2]), 2).iloc[0]
    assert row["比べた組"] == 2 and row["正解が分かる組"] == 1 and row["1回目の一致率"] == 1.0


def test_すべての回にある組だけを比べる():
    r1 = _run([("p1", "DataA", "国", "Japan", "一致", False), ("p2", "DataB", "国", "Spain", "一致", False)])
    r2 = _run([("p1", "DataA", "国", "Japan", "一致", False)])
    assert len(merge_runs([r1, r2])) == 1


def test_元の論文のありなしで分ける():
    r1 = _run([("p1", "DataA", "国", "Japan", "一致", True), ("p2", "DataB", "国", "Spain", "一致", False)])
    r2 = _run([("p1", "DataA", "国", "Japan", "一致", True), ("p2", "DataB", "国", "Italy", "不一致", False)])
    table = agreement_by_original(merge_runs([r1, r2])).set_index("元の論文")
    assert table.loc["あり", "答えが毎回同じ割合"] == 1.0
    assert table.loc["なし", "答えが毎回同じ割合"] == 0.0


def test_1回分だけでは比べられない():
    with pytest.raises(ValueError):
        merge_runs([_run([("p1", "DataA", "国", "Japan", "一致", False)])])


def test_くり返しの結果は別のフォルダに保存する():
    when = datetime(2026, 1, 2)
    assert output_dir_name("meta_v3", "調整用", when) == "meta_eval_meta_v3_調整用_20260102"
    assert output_dir_name("meta_v3", "調整用", when, repeat=1) == "meta_eval_meta_v3_調整用_20260102_repeat1"
