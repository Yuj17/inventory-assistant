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


def update_result(run_id: str, ingest_result: dict) -> None:
    """Overwrite a saved run's result.json in place — used when a later
    action (e.g. onboarding a new SKU for a previously-unmapped item)
    changes what a past extraction should have matched, without spending
    another API call to re-extract it. meta.json's item_count doesn't
    change (same items, just a corrected match), so it's left alone."""
    run_dir = HISTORY_DIR / run_id
    if not run_dir.exists():
        raise ValueError(f"Unknown run_id: {run_id}")
    (run_dir / "result.json").write_text(
        json.dumps(ingest_result, indent=2, ensure_ascii=False)
    )


def save_resolution(
    run_id: str,
    item_index: int,
    decision: str,
    resolved_by: str,
    note: Optional[str] = None,
) -> None:
    """Records a human decision on a held-for-review item — who cleared or
    rejected it, and when. This is the audit trail an enterprise buyer
    would ask for: which anomaly-holds have authority behind them, not
    just whether one was ever flagged. item_index is the item's position
    in the run's original ingest_result["items"] (see catalog_export's
    build_catalog docstring) — NOT its position within held_for_review,
    which can shift: a later action (e.g. "add to catalog" for a
    previously-unmapped item) can change which items are held and in
    what order on a rebuild, so keying by bucket-position would silently
    misattribute an old resolution to a different item after that."""
    run_dir = HISTORY_DIR / run_id
    if not run_dir.exists():
        raise ValueError(f"Unknown run_id: {run_id}")
    resolutions_path = run_dir / "resolutions.json"
    resolutions = json.loads(resolutions_path.read_text()) if resolutions_path.exists() else []
    resolutions.append(
        {
            "item_index": item_index,
            "decision": decision,
            "resolved_by": resolved_by,
            "note": note,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )
    resolutions_path.write_text(json.dumps(resolutions, indent=2, ensure_ascii=False))


def list_resolutions(run_id: str) -> list[dict]:
    """Newest-first resolution history for one run. Empty if none yet."""
    resolutions_path = HISTORY_DIR / run_id / "resolutions.json"
    if not resolutions_path.exists():
        return []
    resolutions = json.loads(resolutions_path.read_text())
    return sorted(resolutions, key=lambda r: r["timestamp"], reverse=True)


def list_all_resolutions() -> list[dict]:
    """Every resolution across every run, newest first — the HQ-facing
    view: who resolved what, when, across the whole chain, not just one
    store's history."""
    if not HISTORY_DIR.exists():
        return []
    all_resolutions = []
    for resolutions_path in HISTORY_DIR.glob("*/resolutions.json"):
        run_id = resolutions_path.parent.name
        try:
            resolutions = json.loads(resolutions_path.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        for r in resolutions:
            all_resolutions.append({**r, "run_id": run_id})
    return sorted(all_resolutions, key=lambda r: r["timestamp"], reverse=True)


def format_run_label(meta: dict, lang: str = "en") -> str:
    ts = datetime.fromisoformat(meta["timestamp"]).strftime("%Y-%m-%d %H:%M")
    count_label = "items" if lang == "en" else "件"
    store_id = meta.get("store_id", meta["source_filename"])
    return f"{ts} — [{store_id}] {meta['source_filename']} ({meta['item_count']} {count_label})"
