"""メタデータの判定を何回かくり返した結果を比べ、答えのばらつきを数える。LLMは呼ばない。

使い方（先に scripts/run_metadata.py を --repeat 1・2 でも実行しておく）
    python scripts/compare_meta_repeats.py results/meta_eval_meta_v3_調整用_20261120 \
        results/meta_eval_meta_v3_調整用_20261206_repeat1 results/meta_eval_meta_v3_調整用_20261206_repeat2

出力（results/ は GitHub に上げない）
    results/meta_repeat_<1回目のフォルダ名>/
        by_field.csv     … 列ごとの「答えが毎回同じ割合」と、回ごとの一致率
        by_original.csv  … 元の論文を渡せたかどうかで分けた「答えが毎回同じ割合」
        changed.csv      … 回によって答えが変わった組（手元で確かめる用。論文名は含まない）
    画面には、件数と割合だけを表示する
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from research.meta_repeat import agreement_by_field, agreement_by_original, merge_runs  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="メタデータの判定をくり返した結果を比べる")
    parser.add_argument("runs", nargs="+", help="run_metadata.py の結果のフォルダ（2つ以上。1つ目が1回目）")
    args = parser.parse_args(argv)
    dirs = [Path(d) for d in args.runs]
    if len(dirs) < 2:
        parser.error("2つ以上のフォルダを指定してください")
    runs = [pd.read_csv(d / "details.csv", encoding="utf-8-sig") for d in dirs]

    merged = merge_runs(runs)
    by_field = agreement_by_field(merged, len(runs))
    by_original = agreement_by_original(merged)

    out = ROOT / "results" / f"meta_repeat_{dirs[0].name}"
    out.mkdir(parents=True, exist_ok=True)
    by_field.to_csv(out / "by_field.csv", index=False, encoding="utf-8-sig")
    by_original.to_csv(out / "by_original.csv", index=False, encoding="utf-8-sig")
    cols = ["row_id", "venue", "has_original", "field"] + [c for c in merged.columns if c.startswith(("ai_", "status_"))]
    merged.loc[~merged["same_answer"], cols].to_csv(out / "changed.csv", index=False, encoding="utf-8-sig")

    datasets = merged[["row_id", "truth_dataset"]].drop_duplicates().shape[0]
    print(f"{len(runs)} 回分を比べました：データセット {datasets} 件、組 {len(merged)} 件、"
          f"答えが毎回同じ {merged['same_answer'].mean():.0%}")
    print(by_field.to_string(index=False))
    print(by_original.to_string(index=False))
    print(f"保存しました：{out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
