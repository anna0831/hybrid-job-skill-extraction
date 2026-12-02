#!/usr/bin/env python3
"""
產生「G 大類分布與平均技能數」Excel：各資料集（縣市 × 月份 × 來源 × 分析版本）的
G1–G10 需求比例、各類平均技能數、研究分析類職缺比較。只讀彙總 CSV 與 stats，不需要 .db。

  python scripts/build_g10_report.py
  python scripts/build_g10_report.py --output-dir <資料夾> --out <檔案.xlsx>
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.build_demo_page import RESEARCH_PAT, build_data  # noqa: E402

VERSION_NAME = {"A": "主要版本（1111＝納入工作條件）", "B": "1111 只看工作內容"}


def build_report(out_dir: Path, out_path: Optional[Path] = None) -> Path:
    d = build_data(out_dir)
    font = lambda **k: Font(name="Arial", **k)  # noqa: E731
    hdr = PatternFill("solid", fgColor="1F4E79")
    wb = Workbook()
    info = wb.active
    info.title = "說明"

    ov = wb.create_sheet("總覽")
    ov.append(["資料集", "分析版本", "有效職缺", "有技能職缺", "零技能職缺", "平均技能數（全部職缺）",
               "平均技能數（有技能職缺）", "平均涵蓋 G 類數", "含 AI 技能職缺", "含 AI 技能職缺比例"])
    g = wb.create_sheet("G大類分布")
    g.append(["資料集", "分析版本", "G代碼", "十大分類", "需要該類的職缺數", "有效職缺", "需求比例",
              "該類平均技能數", "該類技能數", "技能數占比", "AI 技能數"])
    rs = wb.create_sheet("研究分析類")
    rs.append(["資料集", "分析版本", "職缺數", "平均技能數", "平均涵蓋 G 類數", "G代碼", "十大分類",
               "需要該類的職缺數", "需求比例", "該類平均技能數", "全體需求比例"])

    for label in d["order"]:
        for v in "AB":
            o = d["observe"].get(f"{v}|{label}")
            if not o:
                continue
            vn = VERSION_NAME[v]
            r = ov.max_row + 1
            ov.append([label, vn, o["valid"], o["with_skills"], f"=C{r}-D{r}", o["avg_all"], o["avg_with"],
                       o["avg_groups"], o["ai_jobs"], f"=I{r}/C{r}"])
            ov[f"J{r}"].number_format = "0.0%"

            start = g.max_row + 1
            end = start + len(o["groups"]) - 1
            for gr in o["groups"]:
                r = g.max_row + 1
                g.append([label, vn, f"G{gr['code']}", gr["name"], gr["jobs"], o["valid"], f"=E{r}/F{r}",
                          gr["avg_in_group"], gr["skills"], f"=I{r}/SUM($I${start}:$I${end})", gr.get("ai")])
                g[f"G{r}"].number_format = "0.0%"
                g[f"J{r}"].number_format = "0.0%"

            R = o["research"]
            mg = {x["code"]: x for x in o["groups"]}
            for gr in R["groups"]:
                r = rs.max_row + 1
                rs.append([label, vn, R["n"], R["avg"], R["avg_groups"], f"G{gr['code']}", gr["name"], gr["jobs"],
                           f"=H{r}/C{r}", gr["avg_in_group"], mg[gr["code"]]["share"] / 100])
                rs[f"I{r}"].number_format = "0.0%"
                rs[f"K{r}"].number_format = "0.0%"
        R = d["observe"][f"A|{label}"]["research"]
        rs.append([f"{label} 研究分析類職稱（{R['n']} 個）：" + "、".join(R["titles"])])

    meta = d["meta"]
    for t in [
        "G 大類分布與平均技能數",
        f"來源：Airflow 發佈結果；詞庫 {meta['lexicon']}（{meta['skill_count']:,} 個技能）、十大分類 {meta['grouped']}；產生時間 {meta['generated_at']}。",
        "需求比例＝需要該類技能的職缺數 ÷ 有效職缺；一個職缺可同時屬於多類，加總會超過 100%。",
        "該類平均技能數＝需要該類的職缺，在該類平均有幾個技能。",
        f"AI 技能數只計詞庫 Is_AI_Skill＝Y 的技能（{meta['ai_y']} 個）；C 類（看情境，{meta['ai_c']} 個）不計入。",
        f"研究分析類＝職稱符合「{RESEARCH_PAT.replace('|', '、')}」且有偵測到技能的職缺；包含實驗室研究員與系統分析師，之後可改用職務類別欄位細分。",
        "分析版本：1111 的主要版本＝工作內容＋工作條件；「只看工作內容」＝不含 1111「工作條件」欄。104 只有一個版本。",
    ]:
        info.append([t])
    info.column_dimensions["A"].width = 130
    for ws in wb.worksheets:
        if ws.title == "說明":
            info["A1"].font = font(bold=True, size=13)
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    c.font = font()
            continue
        for c in ws[1]:
            c.font = font(bold=True, color="FFFFFF")
            c.fill = hdr
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.font = font(size=10)
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 16
        ws.column_dimensions["A"].width = 24
        ws.freeze_panes = "A2"

    out_path = out_path or out_dir / "G大類分布與平均技能數.xlsx"
    wb.save(out_path)
    return out_path


def main() -> int:
    ap = argparse.ArgumentParser(description="產生 G 大類分布與平均技能數報表")
    ap.add_argument("--output-dir", default=os.environ.get("JOB_OUTPUT_DIR") or str(REPO_ROOT / "outputs" / "airflow_published"))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    try:
        p = build_report(Path(a.output_dir).expanduser(), Path(a.out) if a.out else None)
    except FileNotFoundError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    print(f"✅ 已產生：{p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
