#!/usr/bin/env python3
"""
用已發佈的十大分類彙總檔重建展示頁 demo/app.html（不需後端，雙擊即可打開）

讀取 JOB_OUTPUT_DIR/published_manifest.json 中通過品質檢查的資料集，只用
skills_*_group10.csv 與 *_stats.json（不需要大型 .db）。Airflow 每次執行最後會自動呼叫。

  python scripts/build_demo_page.py                     # 輸出到 demo/app.html
  python scripts/build_demo_page.py --output-dir <資料夾> --out <檔案>

資料集如何排在頁面上：
- 每個「縣市 × 月份 × 來源」一個分頁；1111 以「納入工作條件」版本為主
- 同縣市月份若也有 1111「只看工作內容」版本，就在「總體勞動市場觀察」顯示兩套比較
- 彙總檔列數 ≤ FULL_ROWS_LIMIT 時整份內嵌（可在頁面下載完整 CSV）；否則只內嵌前 SAMPLE_JOBS 個職缺
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TEMPLATE = REPO_ROOT / "demo" / "template.html"
DEFAULT_OUT = REPO_ROOT / "demo" / "app.html"
FULL_ROWS_LIMIT = 20000
SAMPLE_JOBS = 3000
COLS = ["ID", "資料月份", "104職位名稱", "縣市", "Skill_group10_code", "Skill_group10",
        "技能清單", "技能數", "AI技能數", "技能ID清單"]
RESEARCH_PAT = "分析師|研究員|研究人員|產業研究|產業分析|市場研究|研究專員"
FOCUS_TITLE = "產業研究分析師"
SOURCE_LABEL = {"1111": "1111 人力銀行", "104": "104 人力銀行"}


def _read_manifest(out_dir: Path) -> List[Dict[str, Any]]:
    mf = out_dir / "published_manifest.json"
    if not mf.exists():
        return []
    data = json.loads(mf.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else [data]
    res = []
    for e in items:
        if e.get("status") != "approved":
            continue
        for key in ("group10_csv_path", "group10_stats_path"):
            p = str(e.get(key) or "")
            if p and not os.path.exists(p) and (out_dir / Path(p).name).exists():
                e[key] = str(out_dir / Path(p).name)
        if e.get("group10_csv_path") and os.path.exists(e["group10_csv_path"]):
            res.append(e)
    return res


def _load(entry: Dict[str, Any]) -> tuple[pd.DataFrame, Dict[str, Any]]:
    df = pd.read_csv(entry["group10_csv_path"], encoding="utf-8-sig",
                     dtype={"ID": str, "資料月份": str, "技能ID清單": str})
    stats_p = entry.get("group10_stats_path")
    stats = json.loads(Path(stats_p).read_text(encoding="utf-8")) if stats_p and os.path.exists(stats_p) else {}
    return df, stats


def _gdist(df: pd.DataFrame, base_n: int, with_top: bool = False) -> List[Dict[str, Any]]:
    rows = []
    for (code, name), x in df.groupby(["Skill_group10_code", "Skill_group10"]):
        if pd.isna(code):
            continue
        r = dict(code=int(code), name=name, jobs=int(x.ID.nunique()),
                 share=round(x.ID.nunique() / base_n * 100, 1) if base_n else 0.0,
                 avg_in_group=round(float(x["技能數"].mean()), 2), skills=int(x["技能數"].sum()),
                 ai=int(pd.to_numeric(x["AI技能數"], errors="coerce").fillna(0).sum()))
        if with_top:
            cnt = collections.Counter(s for v in x["技能清單"].dropna() for s in str(v).split("｜"))
            r["top"] = [k for k, _ in cnt.most_common(5)]
        rows.append(r)
    return sorted(rows, key=lambda r: r["code"])


def _per_job(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby("ID").agg(title=("104職位名稱", "first"), groups=("Skill_group10", "size"),
                                skills=("技能數", "sum"),
                                ai=("AI技能數", lambda s: pd.to_numeric(s, errors="coerce").fillna(0).sum()))


def _pick_example(df: pd.DataFrame) -> Optional[str]:
    pj = _per_job(df)
    focus = pj[pj.title.str.contains(FOCUS_TITLE, na=False)]
    if len(focus):
        return focus.index[0]
    for cond in ((pj.ai > 0) & pj.groups.between(3, 5) & pj.skills.between(7, 16),
                 pj.groups.between(3, 5) & pj.skills.between(7, 16),
                 pj.groups >= 1):
        cand = pj[cond]
        if len(cand):
            research = cand[cand.title.str.contains(RESEARCH_PAT, na=False)]
            return (research if len(research) else cand).sort_values("ai", ascending=False).index[0]
    return None


def _observe(df: pd.DataFrame, stats: Dict[str, Any], desc_len: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    valid = int(stats.get("valid_jobs") or df.ID.nunique())
    pj = _per_job(df)
    with_skills = len(pj)
    research = pj[pj.title.str.contains(RESEARCH_PAT, na=False)]
    focus = pj[pj.title.str.contains(FOCUS_TITLE, na=False)]
    single_rows = []
    if len(focus):
        fid = focus.index[0]
        single_rows = df[df.ID == fid][["Skill_group10_code", "Skill_group10", "技能清單", "技能數", "AI技能數"]] \
            .fillna("").values.tolist()
    long_rows = int(stats.get("long_rows") or df["技能數"].sum())
    return dict(
        valid=valid, with_skills=with_skills, zero=valid - with_skills,
        zero_long=stats.get("zero_skill_long_desc"),
        avg_all=round(long_rows / valid, 2) if valid else 0,
        avg_with=round(float(pj.skills.mean()), 2) if with_skills else 0,
        avg_groups=round(len(df) / with_skills, 2) if with_skills else 0,
        ai_jobs=int(stats["ai_jobs"]) if stats.get("ai_jobs") is not None else int((pj.ai > 0).sum()),
        groups=_gdist(df, valid),
        research=dict(n=int(len(research)), avg=round(float(research.skills.mean()), 2) if len(research) else None,
                      avg_groups=round(float(research.groups.mean()), 2) if len(research) else None,
                      titles=research.title.tolist(), groups=_gdist(df[df.ID.isin(research.index)], max(len(research), 1))),
        single=dict(n=int(len(focus) > 0), label=FOCUS_TITLE,
                    skills=int(focus.skills.iloc[0]) if len(focus) else None, rows=single_rows),
    )


def build_data(out_dir: Path) -> Dict[str, Any]:
    entries = _read_manifest(out_dir)
    if not entries:
        raise FileNotFoundError(f"{out_dir} 沒有已發佈且含彙總 CSV 的資料集")
    by_key: Dict[tuple, Dict[str, Dict[str, Any]]] = collections.defaultdict(dict)
    for e in entries:
        src = e.get("source_schema") or "104"
        variant = e.get("variant") or src
        by_key[(src, e["city"], e["year_month"])][variant] = e

    data: Dict[str, Any] = {"columns": COLS, "cities": {}, "observe": {}, "order": []}
    lex_meta: Dict[str, Any] = {}
    for (src, city, ym), variants in sorted(by_key.items(), key=lambda kv: (kv[0][2], kv[0][0], kv[0][1]), reverse=True):
        primary = variants.get(src) or next(iter(variants.values()))
        content = variants.get(f"{src}-content") if src == "1111" else None
        df, stats = _load(primary)
        label = f"{city} {ym} · {src}"
        valid = int(stats.get("valid_jobs") or primary.get("valid_jobs") or df.ID.nunique())
        ex_id = _pick_example(df)
        ex = df[df.ID == ex_id] if ex_id else df.iloc[0:0]
        ids = df.ID.drop_duplicates()
        is_full = len(df) <= FULL_ROWS_LIMIT
        rows = df if is_full else df[df.ID.isin(ids.iloc[:SAMPLE_JOBS])]
        data["cities"][label] = {
            "stats": {**stats, "valid_jobs": valid},
            "groups": _gdist(df, valid, with_top=True),
            "example": {"id": ex_id or "", "title": ex["104職位名稱"].iloc[0] if len(ex) else "",
                        "rows": ex[["Skill_group10_code", "Skill_group10", "技能清單", "技能數", "AI技能數"]].fillna("").values.tolist()},
            "rows": rows[COLS].fillna("").values.tolist(),
            "is_full": is_full, "total_rows": int(len(df)), "sample_jobs": SAMPLE_JOBS,
            "source_label": SOURCE_LABEL.get(src, src), "ym_label": f"{ym[:4]} 年 {int(ym[4:])} 月",
            "file_stem": Path(primary["group10_csv_path"]).stem,
        }
        data["order"].append(label)
        data["observe"][f"A|{label}"] = _observe(df, stats)
        if content:
            cdf, cstats = _load(content)
            data["observe"][f"B|{label}"] = _observe(cdf, cstats)
        lex_meta = lex_meta or primary

    from scripts.update_lexicon import current_bundle_meta

    bm = current_bundle_meta()
    data["meta"] = {
        "lexicon": bm.get("base_lexicon_filename", lex_meta.get("lexicon_version", "")),
        "grouped": bm.get("grouped_lexicon_filename", ""),
        "skill_count": bm.get("skill_count", 0),
        "ai_y": bm.get("ai_skill_count", 0),
        "ai_c": bm.get("ai_context_skill_count", 0),
        "engine": "11/14 AC + Rules",
        "generated_at": datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d %H:%M"),
    }
    return data


def build_demo_page(out_dir: Optional[Path] = None, out_path: Path = DEFAULT_OUT) -> Path:
    out_dir = Path(out_dir or os.environ.get("JOB_OUTPUT_DIR") or REPO_ROOT / "outputs" / "airflow_published").expanduser()
    data = build_data(out_dir)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=int).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp")
    tmp.write_text(html, encoding="utf-8")
    os.replace(tmp, out_path)
    return out_path


def main() -> int:
    ap = argparse.ArgumentParser(description="重建 demo/app.html 展示頁")
    ap.add_argument("--output-dir", default=None, help="Airflow 輸出資料夾（預設 JOB_OUTPUT_DIR）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="展示頁輸出路徑")
    args = ap.parse_args()
    try:
        p = build_demo_page(Path(args.output_dir) if args.output_dir else None, Path(args.out))
    except FileNotFoundError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    print(f"✅ 已產生展示頁：{p}（{p.stat().st_size / 1e6:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
