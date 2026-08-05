"""Persist each ingestion run (raw input + extracted result) to disk so a
previous upload can be re-selected in the UI without re-calling the API —
no extra tokens spent just to look at something you already extracted."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ingest import decode_csv_bytes

HISTORY_DIR = Path(__file__).parent / "history"


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return slug or "input"


def save_run(
    source_type: str,
    source_filename: str,
    raw_bytes: bytes,
    ingest_result: dict,
    store_id: Optional[str] = None,
) -> str:
    """source_type is 'csv' or 'image'. store_id scopes this run to a store
    for multi-store/batch uploads (see app.py) — defaults to the filename
    stem when not given, so single-store usage doesn't need to think about
    it at all. Returns the run_id."""
    ts = datetime.now(timezone.utc)
    store_id = store_id or Path(source_filename).stem
    run_id = f"{ts.strftime('%Y%m%d-%H%M%S')}-{_slugify(Path(source_filename).stem)}"
    run_dir = HISTORY_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    suffix = Path(source_filename).suffix or (".csv" if source_type == "csv" else ".png")
    input_path = run_dir / f"input{suffix}"
    input_path.write_bytes(raw_bytes)

    (run_dir / "result.json").write_text(
        json.dumps(ingest_result, indent=2, ensure_ascii=False)
    )

    meta = {
        "run_id": run_id,
        "timestamp": ts.isoformat(),
        "source_type": source_type,
        "source_filename": source_filename,
        "store_id": store_id,
        "input_file": input_path.name,
        "item_count": len(ingest_result.get("items", [])),
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))

    return run_id


def list_runs(store_id: Optional[str] = None) -> list[dict]:
    """Newest first. Pass store_id to filter to one store's history."""
    if not HISTORY_DIR.exists():
        return []
    metas = []
    for meta_path in HISTORY_DIR.glob("*/meta.json"):
        try:
            meta = json.loads(meta_path.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        meta.setdefault("store_id", meta["source_filename"])  # back-compat for older runs
        if store_id is None or meta.get("store_id") == store_id:
            metas.append(meta)
    return sorted(metas, key=lambda m: m["timestamp"], reverse=True)


def list_store_ids() -> list[str]:
    """All distinct store IDs seen in history, for a store picker."""
    return sorted({m.get("store_id", m["source_filename"]) for m in list_runs()})


def load_run(run_id: str) -> Optional[dict]:
    run_dir = HISTORY_DIR / run_id
    meta_path = run_dir / "meta.json"
    if not meta_path.exists():
        return None

    meta = json.loads(meta_path.read_text())
    meta.setdefault("store_id", meta["source_filename"])
    result = json.loads((run_dir / "result.json").read_text())
    input_path = run_dir / meta["input_file"]

    return {
        "meta": meta,
        "result": result,
        "input_path": input_path,
        # Re-uses the same encoding-detection chain as a fresh upload (UTF-8,
        # Shift-JIS/CP932, EUC-JP) rather than the platform default — a saved
        # Japanese Excel export must reload the same way it was ingested.
        "input_text": decode_csv_bytes(input_path.read_bytes())
        if meta["source_type"] == "csv"
        else None,
    }


def format_run_label(meta: dict, lang: str = "en") -> str:
    ts = datetime.fromisoformat(meta["timestamp"]).strftime("%Y-%m-%d %H:%M")
    count_label = "items" if lang == "en" else "件"
    store_id = meta.get("store_id", meta["source_filename"])
    return f"{ts} — [{store_id}] {meta['source_filename']} ({meta['item_count']} {count_label})"
