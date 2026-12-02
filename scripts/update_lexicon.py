#!/usr/bin/env python3
"""
自動抓最新詞庫 → 重建 Web 詞庫包（web_data/lexicon_bundle.json.gz）

在詞庫資料夾（預設：團隊 OneDrive 的 ChenRA/AI_Job_project/詞庫，或 .env.local 的 JOB_LEXICON_DIR）
依檔名找出最新版：
  基底詞庫    詞庫skill_lexicon_v13_YYYYMMDD[字母].xlsx      例：20261127d > 20261127c > 20261125z
  十大分類表  詞庫skill_lexicon_v13_Chen_grouped_11_2026[字母].xlsx  例：2026i > 2026h > 2026（無字母）
略過「拷貝」、「_added」、Excel 暫存檔（~$）與子資料夾（待審核、AI相關技能等）。

和目前詞庫包記錄的 SHA256 比對：
  兩個檔案都沒變 → 什麼都不做
  有變 → 備份舊詞庫包、重建新詞庫包、記錄到 web_data/lexicon_history.jsonl

用法：
  python scripts/update_lexicon.py              # 有新版才更新
  python scripts/update_lexicon.py --dry-run    # 只顯示會用哪兩個檔案
  python scripts/update_lexicon.py --force      # 不管有沒有變都重建
Airflow 的 job_skill_auto_ingest 每次執行會先呼叫 sync_lexicon()；詞庫換版後，所有資料會自動重跑。
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.prepare_web_lexicon import DEFAULT_ONEDRIVE_LEXICON_DIR, build_bundle, sha256_file  # noqa: E402

BUNDLE_PATH = REPO_ROOT / "web_data" / "lexicon_bundle.json.gz"
HISTORY_PATH = REPO_ROOT / "web_data" / "lexicon_history.jsonl"
BACKUP_DIR = REPO_ROOT / "web_data" / "lexicon_backups"

BASE_RE = re.compile(r"^詞庫skill_lexicon_v13_(?P<date>\d{8})(?P<rev>[a-z]?)\.xlsx$")
GROUPED_RE = re.compile(r"^詞庫skill_lexicon_v13_Chen_grouped_(?P<major>\d+)_(?P<year>\d{4})(?P<rev>[a-z]?)\.xlsx$")


def lexicon_dir() -> Path:
    return Path(os.environ.get("JOB_LEXICON_DIR") or DEFAULT_ONEDRIVE_LEXICON_DIR).expanduser()


def _skip(p: Path) -> bool:
    n = p.name
    return n.startswith("~$") or n.startswith(".") or "拷貝" in n or "copy" in n.lower() or "_added" in n


def find_latest(folder: Path) -> tuple[Optional[Path], Optional[Path]]:
    """只看資料夾第一層，回傳 (最新基底詞庫, 最新十大分類表)。"""
    base: list[tuple[tuple, Path]] = []
    grouped: list[tuple[tuple, Path]] = []
    for p in folder.iterdir():
        if not p.is_file() or _skip(p):
            continue
        m = BASE_RE.match(p.name)
        if m:
            base.append(((m["date"], m["rev"]), p))
            continue
        m = GROUPED_RE.match(p.name)
        if m:
            grouped.append(((int(m["major"]), m["year"], m["rev"]), p))
    pick = lambda xs: max(xs, key=lambda t: t[0])[1] if xs else None  # noqa: E731
    return pick(base), pick(grouped)


def current_bundle_meta(bundle_path: Path = BUNDLE_PATH) -> Dict[str, Any]:
    if not bundle_path.exists():
        return {}
    try:
        with gzip.open(bundle_path, "rt", encoding="utf-8") as fh:
            return json.load(fh).get("metadata", {})
    except Exception:
        return {}


def sync_lexicon(folder: Optional[Path] = None, *, force: bool = False, dry_run: bool = False,
                 bundle_path: Path = BUNDLE_PATH) -> Dict[str, Any]:
    folder = Path(folder) if folder else lexicon_dir()
    if not folder.is_dir():
        raise FileNotFoundError(f"找不到詞庫資料夾：{folder}（可在 .env.local 設定 JOB_LEXICON_DIR）")
    base, grouped = find_latest(folder)
    if not base or not grouped:
        raise FileNotFoundError(f"{folder} 裡找不到符合命名規則的基底詞庫或十大分類表")

    old = current_bundle_meta(bundle_path)
    base_sha, grouped_sha = sha256_file(base), sha256_file(grouped)
    changed = force or base_sha != old.get("base_lexicon_sha256") or grouped_sha != old.get("grouped_lexicon_sha256")
    result: Dict[str, Any] = {
        "lexicon_dir": str(folder),
        "base": base.name,
        "grouped": grouped.name,
        "previous_base": old.get("base_lexicon_filename"),
        "previous_grouped": old.get("grouped_lexicon_filename"),
        "changed": bool(changed),
        "updated": False,
    }
    if not changed or dry_run:
        return result

    bundle = build_bundle(base, grouped)
    meta = bundle["metadata"]
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    if bundle_path.exists() and old.get("base_lexicon_filename"):
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        tag = f"{Path(old['base_lexicon_filename']).stem}__{Path(old.get('grouped_lexicon_filename', 'g')).stem}"
        shutil.copy2(bundle_path, BACKUP_DIR / f"{tag}.json.gz")
    tmp = bundle_path.with_suffix(".tmp")
    with gzip.open(tmp, "wb", compresslevel=6) as fh:
        fh.write(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    os.replace(tmp, bundle_path)

    result.update(
        updated=True,
        skill_count=meta["skill_count"],
        previous_skill_count=old.get("skill_count"),
        ai_skill_count=meta["ai_skill_count"],
        ai_context_skill_count=meta.get("ai_context_skill_count", 0),
        base_sha256=meta["base_lexicon_sha256"],
        grouped_sha256=meta["grouped_lexicon_sha256"],
    )
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(HISTORY_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"updated_at": datetime.now(ZoneInfo("Asia/Taipei")).isoformat(timespec="seconds"), **result},
                            ensure_ascii=False) + "\n")
    # 讓同一個程序裡已載入的擷取引擎下次重新讀取
    try:
        import src.web_adapter as wa

        with wa._ENGINE_LOCK:
            wa._ENGINE_INSTANCE = None
    except Exception:
        pass
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="自動抓最新詞庫並重建 Web 詞庫包")
    ap.add_argument("--lexicon-dir", default=None, help="詞庫資料夾（預設 JOB_LEXICON_DIR 或團隊 OneDrive 詞庫資料夾）")
    ap.add_argument("--force", action="store_true", help="不管有沒有變都重建")
    ap.add_argument("--dry-run", action="store_true", help="只顯示會用哪兩個檔案，不重建")
    args = ap.parse_args()
    try:
        r = sync_lexicon(Path(args.lexicon_dir) if args.lexicon_dir else None, force=args.force, dry_run=args.dry_run)
    except (FileNotFoundError, ValueError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    print(f"詞庫資料夾：{r['lexicon_dir']}")
    print(f"  最新基底詞庫：{r['base']}（目前使用：{r['previous_base'] or '無'}）")
    print(f"  最新十大分類：{r['grouped']}（目前使用：{r['previous_grouped'] or '無'}）")
    if r["updated"]:
        print(f"✅ 已更新詞庫包：技能 {r.get('previous_skill_count') or '—'} → {r['skill_count']:,}；"
              f"AI 技能 Y 類 {r['ai_skill_count']}、C 類 {r['ai_context_skill_count']}（C 類不計入 AI技能數）")
        print("   下一次 Airflow 執行時，所有資料會用新詞庫重跑。")
    elif r["changed"]:
        print("（--dry-run）有新版，尚未重建。")
    else:
        print("✔ 已是最新版，不需更新。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
