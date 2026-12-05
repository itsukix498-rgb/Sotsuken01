"""データセットのメタデータを LLM で判定し、先生のデータセット（正解）と列ごとに比べる。

流れ（論文ごと）
    1. 段階3の判定（judge_v3。保存した答えを使い、LLMは呼ばない）で、AIが挙げたデータセットの名前を得る
    2. 論文の本文から、メタデータの手がかりになる文を選び（research/metadata_input.py）、
       データセットの名前と一緒に LLM に渡して、メタデータを答えさせる（prompts/meta_v1.md）
    3. AIが挙げたデータセットを正解のデータセットと結び付け（名前・URL）、メタデータを列ごとに比べる

使い方
    # 調整用（初期値）。まず5本で試す
    python scripts/run_metadata.py --limit 5
    # 調整用すべて
    python scripts/run_metadata.py
    # 評価用は、最終評価のときだけ
    python scripts/run_metadata.py --split test --final
    # 答えのばらつきを測る：同じ設定でもう一度判定する（1・2 回目のくり返し）。比べるのは scripts/compare_meta_repeats.py
    python scripts/run_metadata.py --prompt meta_v3 --repeat 1

出力（results/ は GitHub に上げない）
    results/meta_eval_<プロンプトの版>_<調整用|評価用>_<日付>[_repeat<番号>]/
        summary.json   … 列ごとの一致率など
        by_field.csv   … 列ごとの結果（全体）
        by_venue.csv   … 列ごとの結果（会議ごと）
        details.csv    … データセットごと・列ごとの正解とAIの答え（手元で確かめる用。論文名を含む）
    画面には、件数と割合だけを表示する
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from research.evaluate import match_datasets  # noqa: E402
from research.fulltext import load_cached  # noqa: E402
from research.ground_truth import build_truth, name_key  # noqa: E402
from research.judge import STATUS_OK, Judge, load_prompt  # noqa: E402
from research.llm import get_provider  # noqa: E402
from research.llm.base import DailyLimitReached  # noqa: E402
from research.llm_input import build_llm_input  # noqa: E402
from research.meta_judge import load_meta_prompt, to_meta, validate_meta  # noqa: E402
from research.metadata_eval import FIELD_LABELS, FIELDS, FieldSummary, compare  # noqa: E402
from research.dataset_origin import MAX_ORIGINAL_SENTENCES, find_original  # noqa: E402
from research.dataset_pages import PageFetcher  # noqa: E402
from research.fulltext import get_fulltext  # noqa: E402
from research.semantic_scholar import SemanticScholarClient, SemanticScholarError  # noqa: E402
from research.metadata_input import attach_pages, build_metadata_input  # noqa: E402
from research.metadata_truth import load_metadata  # noqa: E402
from research.paper_urls import extract_from_pages  # noqa: E402
from research.pipeline import DATA, select_targets  # noqa: E402
from research.split import DEV, TEST  # noqa: E402
from scripts.run_llm_judge import load_env  # noqa: E402

REPORT_FIELDS = list(FIELDS) + ["level_lenient", "topic_broad"]
LABELS = {**FIELD_LABELS, "level_lenient": "学習者の段階（小中高をまとめる）", "topic_broad": "教えている内容（大分類）"}


def _value(v):
    if isinstance(v, set):
        return ", ".join(sorted(v))
    if isinstance(v, tuple):
        return f"{v[0]}-{v[1]}" if v[0] != v[1] else str(v[0])
    return "" if v is None else v


def output_dir_name(prompt: str, split_label: str, when: datetime, repeat: int = 0) -> str:
    """結果のフォルダ名。くり返し（repeat 1・2）は、1回目の結果を上書きしないように番号を付ける。"""
    name = f"meta_eval_{prompt}_{split_label}_{when:%Y%m%d}"
    return f"{name}_repeat{repeat}" if repeat else name


def find_originals(s2: SemanticScholarClient, paper, ai_datasets: list[dict], ids: list[str], counts) -> list:
    """AIが挙げたデータセットごとに、元の論文を参考文献から探し、その本文から手がかりの文を選ぶ。"""
    pid = paper.get("s2_paper_id")
    pid = pid if isinstance(pid, str) and pid else None
    try:
        if pid is None:
            match = s2.match_title(paper["title"])
            pid = (match or {}).get("paperId")
        references = s2.get_references(pid) if pid else []
    except SemanticScholarError:
        # 混雑などで取得できなかった論文は「元の論文なし」として先に進む（取得できた分は保存されているので、やり直せば続きから）
        counts["references_error"] += 1
        return []
    counts["papers_with_references"] += bool(references)
    originals = []
    for i, d in zip(ids, ai_datasets):
        original = find_original(d.get("name", ""), references, exclude_ids=(pid,) if pid else ())
        if original is None:
            continue
        counts["original_found"] += 1
        text = get_fulltext(original, cache_dir=DATA / "cache" / "text")
        if not text.text:
            counts["original_no_text"] += 1
            continue
        counts["original_text"] += 1
        sentences = build_metadata_input(original.get("title") or "", text.page_texts, [d.get("name", "")]).sentences
        originals.append((i, original.get("title") or "", sentences[:MAX_ORIGINAL_SENTENCES]))
    return originals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="データセットのメタデータを LLM で判定し、正解と比べる")
    parser.add_argument("--provider", default="gemini", choices=["gemini", "ollama"])
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument("--dataset-prompt", default="judge_v3", help="データセットを挙げる判定のプロンプト（保存した答えを使う）")
    parser.add_argument("--prompt", default="meta_v1", help="メタデータを答えさせるプロンプト")
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--final", action="store_true", help="評価用（最終評価）を使ってよいときだけ付ける")
    parser.add_argument("--limit", type=int, help="AIがデータセットを挙げた論文のうち、先頭の何本だけ試すか")
    parser.add_argument("--repeat", type=int, default=0,
                        help="ばらつきを測るための何回目の判定か（0＝ふつう、1・2＝同じ設定でもう一度判定する）。"
                             "くり返すのはメタデータの判定だけで、データセットの名前は1回目の答えのまま")
    args = parser.parse_args(argv)
    if args.split == "test" and not args.final:
        parser.error("評価用の論文は、最終評価のときだけ使います。--final を付けてください")

    load_env()
    provider = get_provider(args.provider, args.model)
    dataset_judge = Judge(provider, load_prompt(args.dataset_prompt), cache_dir=DATA / "cache" / "llm", cache_only=True)
    meta_prompt = load_meta_prompt(args.prompt)
    # データセットの名前（dataset_judge）はくり返さず、同じデータセットについてメタデータの答えだけを比べる
    meta_judge = Judge(provider, meta_prompt, cache_dir=DATA / "cache" / "llm", validator=validate_meta,
                       repeat=args.repeat)
    # プロンプトにデータセットのページを差し込む場所があれば（meta_v2 から）、ページを取得する
    fetcher = PageFetcher(DATA / "cache" / "pages") if "{{pages}}" in meta_prompt.user_template else None
    # 元の論文を差し込む場所があれば（meta_v3 から）、Semantic Scholar で参考文献を調べる
    # 参考文献の一覧は重い問い合わせなので、ふだん（1.1秒）より間隔をあける
    s2 = (SemanticScholarClient(cache_dir=DATA / "cache" / "semantic_scholar", min_interval=3.0)
          if "{{originals}}" in meta_prompt.user_template else None)
    targets = select_targets(args.split)
    truth = build_truth(DATA / "teacher_dataset.xlsx", targets[["row_id", "role"]])
    meta_index = load_metadata(DATA / "teacher_dataset.xlsx")

    overall = {f: FieldSummary() for f in REPORT_FIELDS}
    by_venue: dict[str, dict[str, FieldSummary]] = defaultdict(lambda: {f: FieldSummary() for f in REPORT_FIELDS})
    details, counts = [], defaultdict(int)
    calls = invalid = 0
    for _, p in targets.iterrows():
        t = truth[p["row_id"]]
        counts["truth_datasets"] += len(t.datasets)
        cached = load_cached(p["pdf_url"], DATA / "cache" / "text")
        if cached is None:
            continue
        pages, links = cached
        j = dataset_judge.judge(build_llm_input(p["title"], pages, extract_from_pages(pages, links)))
        ai_datasets = (j.answer or {}).get("datasets") or [] if j.status == STATUS_OK else []
        if not ai_datasets:
            continue
        if args.limit and counts["papers"] >= args.limit:
            break
        counts["papers"] += 1
        counts["ai_datasets"] += len(ai_datasets)
        item = build_metadata_input(p["title"], pages, [d.get("name", "") for d in ai_datasets])
        if fetcher is not None:
            # meta_v2 から：AIが論文から挙げたデータセットのURLについて、ページ（README・説明文）を取得して付ける
            found_pages = []
            for i, d in zip(item.ids, ai_datasets):
                if not d.get("url"):
                    continue
                counts["datasets_with_url"] += 1
                page = fetcher.fetch(d["url"])
                if page.text:
                    counts[f"page_ok_{page.kind}"] += 1
                    found_pages.append((i, page.url, page.text))
                else:
                    counts["page_failed"] += 1
            attach_pages(item, found_pages)
        if s2 is not None:
            # meta_v3 から：参考文献から、データセットの元の論文を見つけ、その本文から手がかりの文を選んで付ける
            item.originals = find_originals(s2, p, ai_datasets, item.ids, counts)
        with_page = {i for i, _, _ in item.pages}
        with_original = {i for i, _, _ in item.originals}
        try:
            mj = meta_judge.judge(item)
        except DailyLimitReached as e:
            print(f"停止：{e}")
            break
        calls += 0 if mj.cached else mj.attempts
        if mj.status != STATUS_OK:
            invalid += 1
            continue
        answers = {d["id"]: d for d in mj.answer["datasets"]}
        named = [dict(d, _meta=answers.get(i, {}), _page=i in with_page, _original=i in with_original)
                 for d, i in zip(ai_datasets, item.ids)]
        pairs, _, _ = match_datasets(named, t)
        for truth_ds, pred in pairs:
            tm = meta_index.get(name_key(truth_ds.name))
            if tm is None:
                continue
            counts["compared"] += 1
            pm = to_meta(pred.get("name", ""), pred["_meta"])
            results = compare(tm, pm)
            for f in REPORT_FIELDS:
                overall[f].add(results[f])
                by_venue[p["venue"]][f].add(results[f])
                base = f.replace("_lenient", "").replace("_broad", "")
                details.append({"row_id": p["row_id"], "venue": p["venue"], "title": p["title"],
                                "truth_dataset": truth_ds.name, "ai_dataset": pred.get("name", ""),
                                "has_page": pred["_page"], "has_original": pred["_original"], "field": LABELS[f],
                                "truth": _value(getattr(tm, base)), "ai": _value(getattr(pm, base)),
                                "status": results[f].status or "正解が不明"})

    split_label = DEV if args.split == "dev" else TEST
    out = ROOT / "results" / output_dir_name(args.prompt, split_label, datetime.now(), args.repeat)
    out.mkdir(parents=True, exist_ok=True)
    rows = [{"列": LABELS[f], **overall[f].as_row()} for f in REPORT_FIELDS]
    pd.DataFrame(rows).to_csv(out / "by_field.csv", index=False, encoding="utf-8-sig")
    venue_rows = [{"会議": v, "列": LABELS[f], **s[f].as_row()} for v, s in sorted(by_venue.items()) for f in REPORT_FIELDS]
    pd.DataFrame(venue_rows).to_csv(out / "by_venue.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(details).to_csv(out / "details.csv", index=False, encoding="utf-8-sig")
    summary = {"作成日時": datetime.now().isoformat(timespec="seconds"), "分け方": split_label,
               "データセットの判定": args.dataset_prompt, "メタデータの判定": args.prompt, "model": args.model,
               "くり返しの番号": args.repeat,
               "AIがデータセットを挙げた論文": counts["papers"], "AIが挙げたデータセット": counts["ai_datasets"],
               "正解のデータセット（対象の論文すべて）": counts["truth_datasets"],
               "正解と結び付いて比べたデータセット": counts["compared"], "判定不能": invalid,
               "今回LLMを呼んだ回数": calls,
               "データセットのページ": {k: v for k, v in counts.items() if k.startswith(("page_", "datasets_with_url"))},
               "元の論文": {k: v for k, v in counts.items()
                         if k.startswith(("original_", "papers_with_references", "references_error"))},
               "列ごと": {LABELS[f]: overall[f].as_row() for f in REPORT_FIELDS}}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"{args.prompt}（{split_label}）：AIがデータセットを挙げた論文 {counts['papers']} 本、"
          f"挙げたデータセット {counts['ai_datasets']} 件、正解と結び付いて比べたデータセット {counts['compared']} 件、"
          f"判定不能 {invalid} 本、LLMを呼んだ回数 {calls}")
    if fetcher is not None:
        print("データセットのページ:", summary["データセットのページ"], f"（ページへの問い合わせ {fetcher.requests} 回）")
    if s2 is not None:
        print("元の論文:", summary["元の論文"], f"（Semantic Scholar への問い合わせ {s2.requests_sent} 回）")
    print(pd.DataFrame(rows).to_string(index=False))
    print(f"保存しました：{out.relative_to(ROOT)}（details.csv は論文名と値を含むので、手元で開いて確かめてください）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
