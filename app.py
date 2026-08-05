"""Streamlit demo: upload one or more messy inventory files (CSV or photos,
including handwritten ones) and get back clean structured JSON with
anomalies flagged for review — in English or Japanese, with upload history,
configurable stock-availability thresholds, per-store batch uploads, and a
choice between a full catalog publish and a lightweight daily stock-only
update."""

import json
import os
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from catalog_export import export_catalog, split_items_by_store
from history import (
    format_run_label,
    list_all_resolutions,
    list_resolutions,
    list_runs,
    load_run,
    save_resolution,
    save_run,
    update_result,
)
from i18n import error_message, localize_columns, t
from ingest import IngestError, decode_csv_bytes, ingest_csv, ingest_image
from sku_import import import_sku_catalog, merge_into_database

st.set_page_config(page_title="Inventory Ingestion Assistant", layout="wide")

lang_choice = st.sidebar.radio("Language / 言語", ["English", "日本語"])
lang = "en" if lang_choice == "English" else "ja"

# --- History sidebar -------------------------------------------------------
st.sidebar.divider()
st.sidebar.subheader(t(lang, "history_header"))
past_runs = list_runs()
NEW_UPLOAD = t(lang, "new_upload_option")

selected_meta = None
if past_runs:
    options = [NEW_UPLOAD] + [format_run_label(r, lang) for r in past_runs]
    choice = st.sidebar.selectbox(t(lang, "select_run_label"), options)
    if choice != NEW_UPLOAD:
        selected_meta = past_runs[options.index(choice) - 1]
else:
    st.sidebar.caption(t(lang, "no_history_yet"))

# --- Audit log: who resolved what held-back item, and when — the
# enterprise-buyer question of "is there authority behind a cleared
# anomaly" this project's README flags as a known gap without it. -------
st.sidebar.divider()
with st.sidebar.expander(t(lang, "audit_log_header")):
    recent_resolutions = list_all_resolutions()[:20]
    if not recent_resolutions:
        st.caption(t(lang, "no_resolutions_yet"))
    else:
        for r in recent_resolutions:
            decision_label = t(lang, f"decision_{r['decision']}")
            st.caption(
                f"{r['timestamp'][:16].replace('T', ' ')} — {decision_label} "
                f"by {r['resolved_by']} ({r['run_id']})"
            )

# --- Cached ingestion (avoid re-calling the API on every widget rerun) -----
# Streamlit reruns this whole script on every interaction (typing a store
# name, flipping the language toggle, etc). Without caching, every one of
# those reruns would re-send the upload to Claude — real, unnecessary token
# spend. st.cache_data keys on the function's actual input bytes/text, so
# the same upload is only ever ingested once per session.


@st.cache_data(show_spinner=False)
def _cached_ingest_csv(csv_text: str) -> dict:
    return ingest_csv(csv_text)


@st.cache_data(show_spinner=False)
def _cached_ingest_image(image_bytes: bytes, suffix: str) -> dict:
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(image_bytes)
        tmp_path = tmp.name
    try:
        return ingest_image(tmp_path)
    finally:
        os.remove(tmp_path)


def render_result(
    result: dict, lang: str, key_prefix: str, default_store_name: str, run_id: str | None = None
) -> None:
    """Renders the extraction tables + catalog export section (with the
    full-catalog / stock-update mode toggle) for one ingest result. key_prefix
    must be unique across everything rendered on the page this run, since
    Streamlit widget keys collide otherwise. run_id, when given, enables
    approve/reject resolution on held-for-review items — the persisted
    audit trail of who cleared or rejected a flagged item, and when."""
    items = result.get("items", [])
    if not items:
        st.warning(t(lang, "no_items_warning"))
        return

    df = pd.DataFrame(items)
    anomalies = df[df["anomaly"]]

    col1, col2, col3 = st.columns(3)
    col1.metric(t(lang, "metric_items_extracted"), len(df))
    col2.metric(t(lang, "metric_matched_sku"), int((df["matched_sku_id"].notna()).sum()))
    col3.metric(t(lang, "metric_anomalies"), len(anomalies))

    if not anomalies.empty:
        st.subheader(t(lang, "flagged_review_header"))
        cols = ["raw_text", "item_name", "quantity", "unit", "anomaly_reason"]
        st.dataframe(
            localize_columns(anomalies[cols], lang),
            use_container_width=True,
            key=f"{key_prefix}_anomalies_df",
        )

    st.subheader(t(lang, "all_items_header"))
    cols = ["raw_text", "matched_sku_id", "item_name", "quantity", "unit", "anomaly"]
    st.dataframe(
        localize_columns(df[cols], lang), use_container_width=True, key=f"{key_prefix}_all_df"
    )

    with st.expander(t(lang, "raw_json_expander")):
        st.json(result)

    st.divider()
    st.subheader(t(lang, "channels_header"))
    st.caption(t(lang, "channels_caption"))

    export_mode_choice = st.radio(
        t(lang, "export_mode_label"),
        [t(lang, "export_mode_full"), t(lang, "export_mode_stock")],
        key=f"{key_prefix}_export_mode",
        horizontal=True,
    )
    st.caption(t(lang, "export_mode_caption"))
    export_mode = "full_catalog" if export_mode_choice == t(lang, "export_mode_full") else "stock_update"

    col_a, col_b, col_c = st.columns(3)
    store_name = col_a.text_input(
        t(lang, "store_name_label"), value=default_store_name, key=f"{key_prefix}_store_name"
    )
    store_merchant_id = col_b.text_input(
        t(lang, "merchant_id_label"), value=default_store_name, key=f"{key_prefix}_merchant_id"
    )
    catalog_lang_choice = col_c.selectbox(
        t(lang, "catalog_language_label"),
        ["English", "日本語"],
        index=0 if lang == "en" else 1,
        key=f"{key_prefix}_catalog_lang",
    )
    catalog_lang = "en" if catalog_lang_choice == "English" else "ja"

    shopify_location = "Default"
    override_threshold = None
    if export_mode == "full_catalog":
        thresh_col1, thresh_col2 = st.columns([1, 2])
        use_custom_threshold = thresh_col1.checkbox(
            t(lang, "threshold_use_custom_label"), key=f"{key_prefix}_use_thresh"
        )
        if use_custom_threshold:
            override_threshold = thresh_col2.number_input(
                t(lang, "threshold_value_label"),
                min_value=1,
                value=5,
                step=1,
                key=f"{key_prefix}_thresh_val",
            )
        st.caption(t(lang, "threshold_caption"))
    else:
        st.warning(t(lang, "stock_update_prereq_warning"))
        shopify_location = st.text_input(
            t(lang, "shopify_location_label"), value="Default", key=f"{key_prefix}_shopify_loc"
        )

    catalog = export_catalog(
        result,
        store_merchant_id=store_merchant_id,
        store_name=store_name,
        override_threshold=override_threshold,
        export_mode=export_mode,
        shopify_location=shopify_location,
    )

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric(t(lang, "metric_ready"), len(catalog["catalog_items"]))
    available_count = sum(1 for i in catalog["catalog_items"] if i["active"])
    m2.metric(t(lang, "metric_available"), available_count)
    m3.metric(t(lang, "metric_unavailable"), len(catalog["catalog_items"]) - available_count)
    m4.metric(t(lang, "metric_held"), len(catalog["held_for_review"]))
    expired_count = sum(
        1 for i in catalog["held_for_review"] if "expired" in i.get("hold_reasons", [])
    )
    m5.metric(t(lang, "metric_expired"), expired_count)
    m6.metric(t(lang, "metric_unmapped"), len(catalog["unmapped_items"]))

    for w in catalog["warnings"]:
        st.warning(w)

    if catalog["catalog_items"]:
        st.markdown(f"**{t(lang, 'availability_table_header')}**")
        avail_df = pd.DataFrame(catalog["catalog_items"])
        avail_df["name"] = avail_df[f"name_{catalog_lang}"]
        cols = ["sku_id", "name", "quantity_available", "low_stock_threshold", "active"]
        st.dataframe(
            localize_columns(avail_df[cols], lang),
            use_container_width=True,
            key=f"{key_prefix}_avail_df",
        )

    if catalog["held_for_review"]:
        st.markdown(t(lang, "held_back_markdown"))
        held_df = pd.DataFrame(catalog["held_for_review"])
        held_df["name"] = held_df[f"name_{catalog_lang}"]
        held_df["hold_reasons"] = held_df["hold_reasons"].apply(", ".join)
        cols = [
            "sku_id", "name", "quantity_available", "hold_reasons",
            "anomaly_reason", "expiration_date",
        ]
        st.dataframe(
            localize_columns(held_df[cols], lang),
            use_container_width=True,
            key=f"{key_prefix}_held_df",
        )

    if catalog["held_for_review"] and run_id is not None:
        st.markdown(f"**{t(lang, 'resolve_header')}**")
        # Keyed by item_index (the item's stable position in the original
        # ingest_result["items"]), NOT by position within held_for_review --
        # that bucket's order can shift after a later action (e.g. "add to
        # catalog" for a previously-unmapped item that turns out to also be
        # anomalous), which would otherwise silently misattribute an old
        # resolution to a different item. See build_catalog's docstring.
        existing_resolutions = {r["item_index"]: r for r in list_resolutions(run_id)}
        for idx, item in enumerate(catalog["held_for_review"]):
            item_index = item["item_index"]
            name = item.get(f"name_{catalog_lang}", item["sku_id"])
            resolved = existing_resolutions.get(item_index)
            with st.expander(f"{item['sku_id']} — {name}"):
                if resolved:
                    decision_label = t(lang, f"decision_{resolved['decision']}")
                    st.caption(
                        f"{decision_label} — {resolved['resolved_by']}, "
                        f"{resolved['timestamp'][:16].replace('T', ' ')}"
                    )
                    if resolved.get("note"):
                        st.caption(resolved["note"])
                else:
                    resolver_name = st.text_input(
                        t(lang, "resolved_by_label"), key=f"{key_prefix}_resolver_{idx}"
                    )
                    note = st.text_input(
                        t(lang, "resolution_note_label"), key=f"{key_prefix}_note_{idx}"
                    )
                    rc1, rc2 = st.columns(2)
                    if rc1.button(t(lang, "approve_button"), key=f"{key_prefix}_approve_{idx}"):
                        if resolver_name.strip():
                            save_resolution(run_id, item_index, "approved", resolver_name.strip(), note or None)
                            st.rerun()
                        else:
                            st.warning(t(lang, "resolver_name_required_warning"))
                    if rc2.button(t(lang, "reject_button"), key=f"{key_prefix}_reject_{idx}"):
                        if resolver_name.strip():
                            save_resolution(run_id, item_index, "rejected", resolver_name.strip(), note or None)
                            st.rerun()
                        else:
                            st.warning(t(lang, "resolver_name_required_warning"))

    if catalog["unmapped_items"]:
        st.markdown(t(lang, "unmapped_markdown"))
        cols = ["raw_text", "item_name", "quantity", "unit"]
        st.dataframe(
            localize_columns(pd.DataFrame(catalog["unmapped_items"])[cols], lang),
            use_container_width=True,
            key=f"{key_prefix}_unmapped_df",
        )

        st.markdown(f"**{t(lang, 'add_to_catalog_header')}**")
        st.caption(t(lang, "add_to_catalog_cost_caption"))
        for item in catalog["unmapped_items"]:
            item_index = item["item_index"]
            label = item.get("item_name") or item.get("raw_text") or f"item #{item_index}"
            with st.expander(label):
                if st.button(
                    t(lang, "add_to_catalog_button"), key=f"{key_prefix}_addsku_{item_index}"
                ):
                    with st.spinner(t(lang, "add_to_catalog_spinner")):
                        try:
                            source_text = item.get("raw_text") or item.get("item_name") or ""
                            import_result = import_sku_catalog(source_text)
                            updated_skus = merge_into_database(import_result["skus"])
                            new_sku = updated_skus[-1]
                            if run_id is not None:
                                patched_result = json.loads(json.dumps(result))
                                patched_result["items"][item_index]["matched_sku_id"] = new_sku["sku_id"]
                                update_result(run_id, patched_result)
                            st.success(
                                t(lang, "add_to_catalog_success").format(sku_id=new_sku["sku_id"])
                            )
                            if run_id is not None:
                                st.info(t(lang, "add_to_catalog_reload_hint"))
                        except IngestError as exc:
                            st.error(str(exc))

    if not catalog["catalog_items"]:
        st.info(t(lang, "no_ready_items_info"))
        return

    dl_col1, dl_col2 = st.columns(2)
    if export_mode == "full_catalog":
        dl_col1.download_button(
            t(lang, "shopify_download_label"),
            data=catalog["shopify_csv"][catalog_lang],
            file_name=f"shopify_products_{catalog_lang}.csv",
            mime="text/csv",
            key=f"{key_prefix}_dl_shopify",
        )
        dl_col2.download_button(
            t(lang, "doordash_download_label"),
            data=json.dumps(catalog["doordash_menu"][catalog_lang], indent=2, ensure_ascii=False),
            file_name=f"doordash_menu_{catalog_lang}.json",
            mime="application/json",
            key=f"{key_prefix}_dl_doordash",
        )
        with st.expander(t(lang, "doordash_preview_expander")):
            st.json(catalog["doordash_menu"][catalog_lang])
    else:
        dl_col1.download_button(
            t(lang, "shopify_inventory_download_label"),
            data=catalog["shopify_inventory_csv"],
            file_name="shopify_inventory_update.csv",
            mime="text/csv",
            key=f"{key_prefix}_dl_shopify_inv",
        )
        chunks = catalog["doordash_availability_update"]
        dl_col2.download_button(
            t(lang, "doordash_availability_download_label"),
            data=json.dumps(chunks, indent=2, ensure_ascii=False),
            file_name="doordash_availability_update.json",
            mime="application/json",
            key=f"{key_prefix}_dl_doordash_avail",
        )
        st.caption(t(lang, "doordash_availability_chunks_note").format(n=len(chunks)))
        with st.expander(t(lang, "doordash_preview_expander")):
            st.json(chunks)


st.title(t(lang, "page_title"))
st.caption(t(lang, "intro_caption"))

if selected_meta is not None:
    loaded = load_run(selected_meta["run_id"])
    if loaded["meta"]["source_type"] == "csv":
        with st.expander(t(lang, "raw_input_expander")):
            st.code(loaded["input_text"], language="csv")
    else:
        st.image(str(loaded["input_path"]), caption=t(lang, "photo_caption"), width=350)
    st.caption(
        f"{t(lang, 'loaded_from_history')}: {selected_meta['source_filename']} "
        f"({selected_meta['timestamp'][:16].replace('T', ' ')})"
    )
    render_result(
        loaded["result"],
        lang,
        key_prefix=selected_meta["run_id"],
        default_store_name=selected_meta["store_id"],
        run_id=selected_meta["run_id"],
    )
else:
    store_id_override = st.text_input(t(lang, "store_id_label"), value="", help=t(lang, "store_id_help"))
    uploaded_files = st.file_uploader(
        t(lang, "upload_label_batch"),
        type=["csv", "png", "jpg", "jpeg", "webp"],
        accept_multiple_files=True,
        help=t(lang, "upload_help"),
    )

    if uploaded_files:
        batch = []  # each: {store_id, filename, result, source_type, raw_bytes, csv_text, split}
        for uploaded in uploaded_files:
            manual_store_id = store_id_override.strip()
            fallback_store_id = manual_store_id or Path(uploaded.name).stem
            suffix = Path(uploaded.name).suffix.lower()
            raw_bytes = uploaded.getvalue()
            csv_text = None
            try:
                with st.spinner(f"{t(lang, 'spinner_extracting')} ({uploaded.name})"):
                    if suffix == ".csv":
                        # decode_csv_bytes auto-detects encoding (UTF-8, Shift-JIS/
                        # CP932, EUC-JP) instead of assuming UTF-8 and crashing on
                        # a Japanese Excel export saved in the platform's default.
                        csv_text = decode_csv_bytes(raw_bytes)
                        result = _cached_ingest_csv(csv_text)
                        source_type = "csv"
                    else:
                        result = _cached_ingest_image(raw_bytes, suffix)
                        source_type = "image"
            except IngestError as e:
                st.error(f"**{uploaded.name}** — {t(lang, 'error_prefix')}: {error_message(e, lang)}")
                continue
            except Exception as e:
                st.error(f"**{uploaded.name}** — {t(lang, 'unexpected_error_prefix')}: {e}")
                continue

            # An explicit manual store ID always wins and disables
            # per-row splitting — the user is telling us what this whole
            # file is. Leaving it blank lets ingest.py's per-item store_id
            # (extracted from a store/location column, per-row prefixes, or
            # labeled sections) split one consolidated multi-store sheet
            # into its constituent stores automatically.
            if manual_store_id:
                per_store = {manual_store_id: result}
            else:
                per_store = split_items_by_store(result, default_store_id=fallback_store_id)

            for store_id, store_result in per_store.items():
                saved_flag = f"saved::{uploaded.name}::{uploaded.size}::{store_id}"
                run_id_key = f"{saved_flag}::run_id"
                if not st.session_state.get(saved_flag):
                    run_id = save_run(source_type, uploaded.name, raw_bytes, store_result, store_id=store_id)
                    st.session_state[saved_flag] = True
                    st.session_state[run_id_key] = run_id
                else:
                    run_id = st.session_state.get(run_id_key)

                batch.append(
                    {
                        "store_id": store_id,
                        "filename": uploaded.name,
                        "result": store_result,
                        "source_type": source_type,
                        "raw_bytes": raw_bytes,
                        "csv_text": csv_text,
                        "split": len(per_store) > 1,
                        "run_id": run_id,
                    }
                )

        if not batch:
            pass  # every file in the batch failed; errors already shown above
        elif len(batch) == 1:
            # Single file: the plain, un-nested display from before.
            entry = batch[0]
            item_count = len(entry["result"].get("items", []))
            if item_count:
                st.success(t(lang, "success_message").format(count=item_count))
            if entry["source_type"] == "csv":
                with st.expander(t(lang, "raw_input_expander")):
                    st.code(entry["csv_text"], language="csv")
            else:
                st.image(entry["raw_bytes"], caption=t(lang, "photo_caption"), width=350)
            render_result(
                entry["result"],
                lang,
                key_prefix="single",
                default_store_name=entry["store_id"],
                run_id=entry["run_id"],
            )
        else:
            total_items = sum(len(e["result"].get("items", [])) for e in batch)
            unique_files = len({e["filename"] for e in batch})
            st.success(t(lang, "success_message").format(count=total_items))

            st.subheader(t(lang, "batch_summary_header"))
            mcol1, mcol2, mcol3 = st.columns(3)
            mcol1.metric(t(lang, "metric_files_processed"), unique_files)
            mcol2.metric(t(lang, "metric_stores"), len(batch))
            mcol3.metric(t(lang, "metric_total_items"), total_items)

            st.subheader(t(lang, "batch_table_header"))
            for i, entry in enumerate(batch):
                label = t(lang, "file_result_expander").format(
                    filename=entry["filename"], store_id=entry["store_id"]
                )
                with st.expander(label):
                    if entry["split"]:
                        st.caption(t(lang, "auto_split_note"))
                    if entry["source_type"] == "csv":
                        st.code(entry["csv_text"], language="csv")
                    else:
                        st.image(entry["raw_bytes"], caption=t(lang, "photo_caption"), width=300)
                    render_result(
                        entry["result"],
                        lang,
                        key_prefix=f"batch{i}",
                        default_store_name=entry["store_id"],
                        run_id=entry["run_id"],
                    )
    else:
        st.info(t(lang, "start_prompt"))
