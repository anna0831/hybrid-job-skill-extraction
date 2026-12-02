#!/usr/bin/env python3
"""
產生「零技能職缺複查名單」Excel：列出擷取後沒有任何技能的職缺，依內文字數分優先順序，供人工複查。

  python scripts/build_zero_skill_review.py                       # 讀 JOB_OUTPUT_DIR，輸出到同資料夾
  python scripts/build_zero_skill_review.py --output-dir <資料夾> --out <檔案.xlsx>

需要 Airflow 產生的 .db（JOB_KEEP_NORMALIZED_DB=0 時沒有 .db，無法產生）。
每個「縣市 × 月份 × 來源」一個工作表；1111 使用「納入工作條件」版本。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

REPO_ROOT = Path(__file__).resolve().parent.parent
CATS = ["A 優先複查（>150 字）", "B 次優先（81–150 字）", "C 內文過短（≤80 字）", "D 無內文"]
REVIEW_CHOICES = '"漏抓（詞庫缺詞）,漏抓（段落被排除）,確實沒有技能,內文過短無法判斷,其他"'


def _cat(n: int) -> str:
    if n == 0:
        return CATS[3]
    if n <= 80:
        return CATS[2]
    if n <= 150:
        return CATS[1]
    return CATS[0]


def _entries(out_dir: Path) -> List[Dict[str, Any]]:
    mf = out_dir / "published_manifest.json"
    items = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else []
    res = []
    for e in items if isinstance(items, list) else [items]:
        if e.get("status") != "approved":
            continue
        src = e.get("source_schema") or "104"
        if (e.get("variant") or src) != src:
            continue  # 1111 只用「納入工作條件」版本
        db = str(e.get("db_path") or "")
        if db and not os.path.exists(db) and (out_dir / Path(db).name).exists():
            db = str(out_dir / Path(db).name)
        if db and os.path.exists(db):
            res.append({**e, "db_path": db})
    return sorted(res, key=lambda e: (e["year_month"], e.get("source_schema", ""), e["city"]), reverse=True)


def build_review(out_dir: Path, out_path: Optional[Path] = None) -> Path:
    entries = _entries(out_dir)
    if not entries:
        raise FileNotFoundError(f"{out_dir} 沒有含 .db 的已發佈資料集")
    font = lambda **k: Font(name="Arial", **k)  # noqa: E731
    hdr = PatternFill("solid", fgColor="1F4E79")
    inp = PatternFill("solid", fgColor="FFF2CC")
    thin = Side(style="thin", color="D9D9D9")

    wb = Workbook()
    info = wb.active
    info.title = "說明"
    stat = wb.create_sheet("統計")
    sheet_names: List[tuple[str, int]] = []
    lex_name = ""
    for e in entries:
        con = sqlite3.connect(f"file:{e['db_path']}?mode=ro", uri=True)
        df = pd.read_sql(
            "SELECT source_job_id, job_title, job_description, job_skills, computer_tools, skill_count "
            "FROM jobs WHERE run_id = ?", con, params=(e["run_id"],))
        con.close()
        lex_name = e.get("lexicon_version") or lex_name
        z = df[df.skill_count == 0].copy()
        z["desc"] = z.job_description.fillna("").str.replace("_x000D_", "", regex=False)
        z["len"] = z.desc.str.len()
        z["cat"] = z["len"].map(_cat)
        z = z.sort_values(["cat", "len"], ascending=[True, False])
        name = f"{e['city']}{e['year_month']}_{e.get('source_schema', '104')}"[:31]
        ws = wb.create_sheet(name)
        sheet_names.append((name, len(df)))
        cols = ["縣市", "職缺編號", "職務名稱", "內文字數", "原因分類", "工作技能欄", "電腦專長欄",
                "內文摘錄（前 300 字）", "複查結果", "應有技能（以｜分隔）", "備註"]
        ws.append(cols)
        for i, w in enumerate([8, 12, 34, 9, 20, 22, 18, 70, 14, 30, 20], 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for c in ws[1]:
            c.font = font(bold=True, color="FFFFFF")
            c.fill = hdr if c.column < 9 else PatternFill("solid", fgColor="BF8F00")
            c.alignment = Alignment(vertical="center", wrap_text=True)
        for r in z.itertuples():
            ws.append([e["city"], str(r.source_job_id), r.job_title, int(r.len), r.cat, r.job_skills or "",
                       r.computer_tools or "", r.desc[:300], "", "", ""])
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.font = font(size=10)
                c.alignment = Alignment(vertical="top", wrap_text=c.column in (3, 8, 10))
                c.border = Border(bottom=thin)
            for c in row[8:11]:
                c.fill = inp
        ws.freeze_panes = "C2"
        ws.auto_filter.ref = f"A1:K{max(ws.max_row, 2)}"
        dv = DataValidation(type="list", formula1=REVIEW_CHOICES, allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"I2:I{max(ws.max_row, 2)}")

    # 統計：每個資料集一欄，用公式計數
    stat.append(["原因分類"] + [n for n, _ in sheet_names])
    for i, k in enumerate(CATS, 2):
        stat.append([k] + [f"=COUNTIF('{n}'!$E:$E,$A{i})" for n, _ in sheet_names])
    tot = len(CATS) + 2
    stat.append(["零技能職缺合計"] + [f"=SUM({get_column_letter(j)}2:{get_column_letter(j)}{tot - 1})"
                                       for j in range(2, len(sheet_names) + 2)])
    stat.append(["有效職缺（來源：Airflow 發佈結果）"] + [v for _, v in sheet_names])
    stat.append(["零技能占有效職缺"] + [f"={get_column_letter(j)}{tot}/{get_column_letter(j)}{tot + 1}"
                                         for j in range(2, len(sheet_names) + 2)])
    for c in stat[1]:
        c.font = font(bold=True, color="FFFFFF")
        c.fill = hdr
    for row in stat.iter_rows(min_row=2):
        for c in row:
            c.font = font(bold=row[0].row in (tot, tot + 2))
    for j in range(2, len(sheet_names) + 2):
        stat.cell(tot + 2, j).number_format = "0.0%"
        stat.cell(tot + 1, j).font = font(color="0000FF")
        stat.column_dimensions[get_column_letter(j)].width = 18
    stat.column_dimensions["A"].width = 34

    lines = [
        ("零技能職缺複查名單", True),
        ("用途：列出擷取後沒有任何技能的職缺，供人工判斷是漏抓還是確實沒有技能。", False),
        (f"來源：Airflow 發佈結果（詞庫 {lex_name}）；1111 使用「納入工作條件」版本。", False),
        ("", False), ("怎麼填", True),
        ("黃色欄位（複查結果、應有技能、備註）由複查人員填寫，其他欄位請勿修改。", False),
        ("複查結果請用下拉選單：漏抓（詞庫缺詞）／漏抓（段落被排除）／確實沒有技能／內文過短無法判斷／其他。", False),
        ("應有技能：讀內文後列出應該抓到的技能，以「｜」分隔。", False),
        ("填寫範例：複查結果＝漏抓（詞庫缺詞）；應有技能＝駕駛｜乘客服務；備註＝內文「審度交通情況…駕駛車輛」", False),
        ("", False), ("原因分類（依內文字數）", True),
        ("A 優先複查：>150 字　B 次優先：81–150 字　C 內文過短：≤80 字　D 無內文：0 字", False),
        ("", False), ("建議複查輪次", True),
        ("第 1 輪：A 類各縣市隨機抽 50 篇，逐篇填「應有技能」，統計漏抓原因（缺詞或段落誤判）。", False),
        ("第 2 輪：依第 1 輪結果補詞庫或修規則後重跑，比較零技能職缺數變化，並再抽 50 篇確認沒有新增誤判。", False),
        ("第 3 輪：用與主程式相同的方法（抽 50 篇列應有技能）正式量測召回率。", False),
    ]
    for t, b in lines:
        info.append([t])
        info.cell(info.max_row, 1).font = font(bold=b, size=14 if t == lines[0][0] else 11)
    info.column_dimensions["A"].width = 120

    out_path = out_path or out_dir / "零技能職缺複查名單.xlsx"
    wb.save(out_path)
    return out_path


def main() -> int:
    ap = argparse.ArgumentParser(description="產生零技能職缺複查名單")
    ap.add_argument("--output-dir", default=os.environ.get("JOB_OUTPUT_DIR") or str(REPO_ROOT / "outputs" / "airflow_published"))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    try:
        p = build_review(Path(a.output_dir).expanduser(), Path(a.out) if a.out else None)
    except FileNotFoundError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    print(f"✅ 已產生：{p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
