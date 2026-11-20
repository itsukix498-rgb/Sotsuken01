"""データセットの「元の論文」（そのデータセットを紹介した論文）を見つけ、本文からメタデータの手がかりを取り出す（meta_v3 用）。

公開データセット（ASSISTments など）を使った論文には、データの国・人数・集めた年が書かれていないことが多い。
それらは、データセットを紹介した元の論文に書かれていることが多い。そこで、

    1. Semantic Scholar で、論文の参考文献の一覧と「引用している文」を取得する
    2. 引用している文にデータセットの名前が出てくる参考文献（または、題名に名前を含む参考文献）を、元の論文とみなす
    3. 元の論文の本文（オープンアクセスのPDF）を取得し、メタデータの手がかりになる文を選ぶ

データセットの名前は、AIが論文から挙げたものを使う（先生のデータセットの名前は使わない）。
"""

from __future__ import annotations

import re

from research.ground_truth import name_key

# データセットの名前として一般的すぎるもの（これらは参考文献と結び付けない）
GENERIC_WORDS = {"data", "dataset", "datasets", "set", "the", "study", "studys", "our", "logs", "log", "interaction",
                 "student", "students", "learner", "learners", "corpus", "public", "survey", "responses", "records"}
MAX_ORIGINAL_SENTENCES = 20  # 元の論文から渡す文の上限


def is_specific_name(name: str) -> bool:
    """参考文献と結び付けてよい、具体的なデータセットの名前か（「the study's data set」などは除く）。"""
    words = [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if len(w) > 1]  # 「study's」の s などは除く
    specific = [w for w in words if w not in GENERIC_WORDS]
    return len(name_key(name)) >= 4 and bool(specific)


def find_original(name: str, references: list[dict], exclude_ids: tuple[str, ...] = ()) -> dict | None:
    """データセットの名前から、元の論文らしい参考文献（Semantic Scholar の論文情報）を選ぶ。見つからなければ None。

    点数：引用している文に名前が出てくる回数 × 2、題名に名前を含めば +3。一番点数の高いものを選ぶ。
    """
    if not is_specific_name(name):
        return None
    key = name_key(name)
    best, best_score = None, 0
    for ref in references:
        paper = ref.get("citedPaper") or {}
        if not paper.get("paperId") or paper["paperId"] in exclude_ids:
            continue
        score = 2 * sum(1 for c in ref.get("contexts") or [] if key in name_key(c))
        if key in name_key(paper.get("title") or ""):
            score += 3
        if score > best_score:
            best, best_score = paper, score
    return best
