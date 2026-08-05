"""UI text and table-column labels for the Streamlit demo, in English and
Japanese. Kept separate from app.py so adding a language is a dict edit, not
a UI-code change."""

STRINGS = {
    "en": {
        "page_title": "Inventory Ingestion Assistant",
        "intro_caption": (
            "Upload your inventory CSV or a photo of a handwritten count sheet. "
            "No integration work required — Claude reads it, matches it against "
            "the SKU master, and flags anything that looks like a data error."
        ),
        "upload_help": (
            "Any CSV column layout works — headers can be in English or Japanese, "
            "abbreviated, or missing entirely. Photos can be typed or handwritten, "
            "in English or Japanese, and don't need to be perfectly lit or level."
        ),
        "raw_input_expander": "Raw input",
        "photo_caption": "Uploaded count sheet",
        "error_prefix": "Couldn't process this file",
        "unexpected_error_prefix": "Something went wrong",
        "spinner_extracting": "Extracting and cross-checking against SKU database...",
        "loaded_from_history": "Loaded from history",
        "availability_table_header": "Catalog items — availability",
        "no_items_warning": "No items were extracted from this input.",
        "success_message": "Successfully extracted {count} item(s).",
        "metric_items_extracted": "Items extracted",
        "metric_matched_sku": "Matched to SKU",
        "metric_anomalies": "Anomalies flagged",
        "flagged_review_header": "Flagged for review",
        "all_items_header": "All extracted items",
        "raw_json_expander": "Raw structured JSON",
        "channels_header": "Push to sales channels",
        "channels_caption": (
            "The same structured data feeds your ecommerce store and delivery "
            "marketplaces — no separate re-entry. Items with a flagged count are "
            "held back so a data error never becomes a live 'in stock' listing."
        ),
        "store_name_label": "Store name",
        "merchant_id_label": "DoorDash merchant_supplied_id",
        "catalog_language_label": "Catalog language",
        "metric_ready": "Ready to publish",
        "metric_held": "Held for review",
        "metric_expired": "Held — past date",
        "metric_unmapped": "Needs manual catalog entry",
        "held_back_markdown": "**Held back — flagged count, not published:**",
        "resolve_header": "Resolve held-back items",
        "resolved_by_label": "Your name",
        "resolution_note_label": "Note (optional)",
        "approve_button": "Approve — publish anyway",
        "reject_button": "Reject — discard this count",
        "resolver_name_required_warning": "Enter your name before resolving an item.",
        "decision_approved": "Approved",
        "decision_rejected": "Rejected",
        "audit_log_header": "Resolution audit log",
        "no_resolutions_yet": "No held items have been resolved yet.",
        "unmapped_markdown": "**Needs manual catalog entry — no SKU match:**",
        "add_to_catalog_header": "Add to catalog",
        "add_to_catalog_cost_caption": (
            "Onboards this exact item as a new SKU using Claude (a small, real API "
            "cost per item) and saves the corrected match to this run's history."
        ),
        "add_to_catalog_button": "Add to catalog",
        "add_to_catalog_spinner": "Building a catalog entry for this item...",
        "add_to_catalog_success": "Added as {sku_id}.",
        "add_to_catalog_reload_hint": "Reload this run from history to see it matched.",
        "shopify_download_label": "Download Shopify product CSV",
        "doordash_download_label": "Download DoorDash menu JSON",
        "doordash_preview_expander": "Preview: DoorDash menu JSON",
        "no_ready_items_info": "No items are ready to publish yet — resolve the items above first.",
        "start_prompt": "Upload a CSV or photo above to get started.",
        "history_header": "History",
        "new_upload_option": "New upload",
        "select_run_label": "Load a previous upload",
        "no_history_yet": "No previous uploads yet.",
        "threshold_use_custom_label": "Use one threshold for all items",
        "threshold_value_label": "Minimum units to count as \"available\"",
        "threshold_caption": (
            "Below this, an item is marked unavailable on the storefront/delivery "
            "platform even though the count itself isn't flagged as an error. "
            "Off by default — each SKU uses its own reorder threshold."
        ),
        "metric_available": "Available",
        "metric_unavailable": "Unavailable (below threshold)",
        "upload_label_batch": "Upload inventory input (one or more files)",
        "store_id_label": "Store ID (optional — inferred from each filename if blank)",
        "store_id_help": (
            "Leave blank to upload for multiple stores at once — either as separate files "
            "(name each file after its store, e.g. store_ginza.csv) or as one combined "
            "sheet with a store/location column, which gets split automatically. Fill in "
            "to apply one store ID to everything in this batch instead."
        ),
        "batch_summary_header": "Batch summary",
        "metric_files_processed": "Files processed",
        "metric_stores": "Stores",
        "metric_total_items": "Total items",
        "auto_split_note": "Auto-detected from a shared multi-store file.",
        "batch_table_header": "Results by store",
        "file_result_expander": "{filename} — store: {store_id}",
        "export_mode_label": "Export mode",
        "export_mode_full": "Full catalog (new items / periodic refresh)",
        "export_mode_stock": "Daily stock update (availability only)",
        "export_mode_caption": (
            "Full catalog publishes name, price, description, and category — use this "
            "for new items or occasional refreshes. Stock update only changes "
            "availability, matching how most retailers actually operate day to day: "
            "the catalog is set up in waves, availability changes daily."
        ),
        "shopify_location_label": "Shopify location name",
        "shopify_inventory_download_label": "Download Shopify inventory CSV",
        "doordash_availability_download_label": "Download DoorDash availability update JSON",
        "doordash_availability_chunks_note": "Split into {n} request(s) of up to 40 items each (DoorDash's per-request limit).",
        "stock_update_prereq_warning": (
            "Stock-update mode assumes these items were already published once via a "
            "full-catalog export — it only sends availability, not new listings."
        ),
    },
    "ja": {
        "page_title": "在庫データ取り込みアシスタント",
        "intro_caption": (
            "在庫のCSVファイル、または手書きの棚卸表の写真をアップロードしてください。"
            "システム連携は不要です — ClaudeがデータをSKUマスタと照合し、"
            "データ誤りの疑いがある項目を自動で検出します。"
        ),
        "upload_help": (
            "CSVの列構成は自由です — 見出しは日本語でも英語でも、省略されていても、"
            "なくても構いません。写真は印刷でも手書きでも、日本語・英語どちらでも、"
            "多少の傾きや照明のムラがあっても問題ありません。"
        ),
        "raw_input_expander": "元データ",
        "photo_caption": "アップロードされた棚卸表",
        "error_prefix": "このファイルを処理できませんでした",
        "unexpected_error_prefix": "問題が発生しました",
        "spinner_extracting": "抽出中、SKUデータベースと照合しています...",
        "loaded_from_history": "履歴から読み込み",
        "availability_table_header": "カタログ項目 — 在庫状況",
        "no_items_warning": "このデータから項目を抽出できませんでした。",
        "success_message": "{count}件の項目を正常に抽出しました。",
        "metric_items_extracted": "抽出された項目数",
        "metric_matched_sku": "SKU一致数",
        "metric_anomalies": "検出された異常数",
        "flagged_review_header": "確認が必要な項目",
        "all_items_header": "抽出されたすべての項目",
        "raw_json_expander": "構造化JSON（生データ）",
        "channels_header": "販売チャネルへ連携",
        "channels_caption": (
            "同じ構造化データがそのままECサイトやデリバリープラットフォームにも使えます — "
            "二重入力は不要です。数量に異常が検出された項目は保留され、"
            "誤ったデータがそのまま「在庫あり」として公開されることはありません。"
        ),
        "store_name_label": "店舗名",
        "merchant_id_label": "DoorDash 加盟店ID（merchant_supplied_id）",
        "catalog_language_label": "カタログの言語",
        "metric_ready": "公開可能",
        "metric_held": "確認待ち（保留）",
        "metric_expired": "保留 — 期限切れ",
        "metric_unmapped": "手動登録が必要",
        "held_back_markdown": "**保留中 — 数量に異常があるため未公開：**",
        "resolve_header": "保留項目を解決",
        "resolved_by_label": "お名前",
        "resolution_note_label": "メモ（任意）",
        "approve_button": "承認 — このまま公開",
        "reject_button": "却下 — この数量を破棄",
        "resolver_name_required_warning": "解決する前にお名前を入力してください。",
        "decision_approved": "承認済み",
        "decision_rejected": "却下",
        "audit_log_header": "解決履歴（監査ログ）",
        "no_resolutions_yet": "まだ解決された保留項目はありません。",
        "unmapped_markdown": "**手動登録が必要 — SKU一致なし：**",
        "add_to_catalog_header": "カタログに追加",
        "add_to_catalog_cost_caption": (
            "この項目をClaudeで新しいSKUとして登録します（1件ごとに少額の実API費用が"
            "かかります）。修正された一致はこのランの履歴に保存されます。"
        ),
        "add_to_catalog_button": "カタログに追加",
        "add_to_catalog_spinner": "この項目のカタログ登録を作成中...",
        "add_to_catalog_success": "{sku_id} として追加しました。",
        "add_to_catalog_reload_hint": "履歴からこのランを再読み込みすると、一致が反映されます。",
        "shopify_download_label": "Shopify商品CSVをダウンロード",
        "doordash_download_label": "DoorDashメニューJSONをダウンロード",
        "doordash_preview_expander": "プレビュー：DoorDashメニューJSON",
        "no_ready_items_info": "公開可能な項目がまだありません。上記の項目を先に解決してください。",
        "start_prompt": "上記からCSVまたは写真をアップロードして開始してください。",
        "history_header": "履歴",
        "new_upload_option": "新規アップロード",
        "select_run_label": "過去のアップロードを読み込む",
        "no_history_yet": "まだ過去のアップロードはありません。",
        "threshold_use_custom_label": "全項目に共通のしきい値を使用",
        "threshold_value_label": "「在庫あり」とみなす最小数量",
        "threshold_caption": (
            "この数量を下回ると、カウント自体に誤りの疑いがなくても、"
            "ECサイトやデリバリープラットフォーム上では「在庫なし」と表示されます。"
            "デフォルトでは無効 — 各SKUが個別の発注点を使用します。"
        ),
        "metric_available": "在庫あり",
        "metric_unavailable": "在庫なし（しきい値未満）",
        "upload_label_batch": "在庫データをアップロード（複数ファイル可）",
        "store_id_label": "店舗ID（省略時は各ファイル名から自動推定）",
        "store_id_help": (
            "空欄のままにすると複数店舗を一度にアップロードできます — "
            "ファイルを分けてアップロードする場合（例：store_ginza.csv のように"
            "ファイル名を店舗名にする）でも、店舗・拠点列を含む1つの統合シート"
            "（自動的に分割されます）でも対応します。全体に同じ店舗IDを"
            "適用したい場合は入力してください。"
        ),
        "batch_summary_header": "バッチ処理の概要",
        "metric_files_processed": "処理済みファイル数",
        "metric_stores": "店舗数",
        "metric_total_items": "総項目数",
        "auto_split_note": "共有の複数店舗ファイルから自動検出されました。",
        "batch_table_header": "店舗別の結果",
        "file_result_expander": "{filename} — 店舗：{store_id}",
        "export_mode_label": "エクスポートモード",
        "export_mode_full": "フルカタログ（新規項目・定期更新）",
        "export_mode_stock": "日次在庫更新（在庫状況のみ）",
        "export_mode_caption": (
            "フルカタログは商品名・価格・説明・カテゴリをすべて公開します — "
            "新規項目や定期的な更新に使用してください。日次在庫更新は在庫状況のみを"
            "変更します。これは実際の小売業者の運用に近い形です："
            "カタログは波状に整備され、在庫状況は毎日変わります。"
        ),
        "shopify_location_label": "Shopifyのロケーション名",
        "shopify_inventory_download_label": "Shopify在庫CSVをダウンロード",
        "doordash_availability_download_label": "DoorDash在庫状況更新JSONをダウンロード",
        "doordash_availability_chunks_note": "{n}件のリクエストに分割されています（1件あたり最大40項目、DoorDashの制限）。",
        "stock_update_prereq_warning": (
            "日次在庫更新モードは、これらの項目が既にフルカタログエクスポートで"
            "一度公開されていることを前提としています — 新規登録ではなく、"
            "在庫状況のみを送信します。"
        ),
    },
}

# Column display names for st.dataframe tables. Any dataframe column not
# listed here is shown under its raw field name.
COLUMN_LABELS = {
    "raw_text": {"en": "Raw text", "ja": "元テキスト"},
    "item_name": {"en": "Item", "ja": "品目"},
    "quantity": {"en": "Quantity", "ja": "数量"},
    "unit": {"en": "Unit", "ja": "単位"},
    "anomaly_reason": {"en": "Anomaly reason", "ja": "異常の理由"},
    "matched_sku_id": {"en": "SKU", "ja": "SKU"},
    "sku_id": {"en": "SKU", "ja": "SKU"},
    "anomaly": {"en": "Anomaly", "ja": "異常"},
    "quantity_available": {"en": "Available qty", "ja": "在庫数"},
    "low_stock_threshold": {"en": "Threshold", "ja": "しきい値"},
    "active": {"en": "Available?", "ja": "在庫あり？"},
    "name": {"en": "Name", "ja": "商品名"},
    "expiration_date": {"en": "Expiration date", "ja": "期限日"},
    "hold_reasons": {"en": "Hold reason(s)", "ja": "保留理由"},
}


# Localized text for the known IngestError subclasses whose message is
# static (no runtime-specific detail). Exceptions not listed here (e.g.
# ExtractionAPIError, which embeds the actual API error text) fall back to
# their original message — accurate is better than a paraphrased translation
# for those.
ERROR_MESSAGES = {
    "EmptyInputError": {
        "en": "The uploaded file is empty.",
        "ja": "アップロードされたファイルが空です。",
    },
    "UnsupportedEncodingError": {
        "en": (
            "Could not read this file as text (tried UTF-8, Shift-JIS/CP932, EUC-JP). "
            "It may be corrupted, or not actually a CSV file."
        ),
        "ja": (
            "このファイルをテキストとして読み込めませんでした"
            "（UTF-8、Shift-JIS/CP932、EUC-JPを試行）。"
            "ファイルが破損しているか、CSVファイルではない可能性があります。"
        ),
    },
    "InvalidImageError": {
        "en": (
            "This file doesn't look like a valid image (PNG/JPEG/WEBP). It may be "
            "corrupted, or a different file type with an image extension."
        ),
        "ja": (
            "有効な画像ファイル（PNG/JPEG/WEBP）ではないようです。"
            "ファイルが破損しているか、画像の拡張子を持つ別形式のファイルの可能性があります。"
        ),
    },
    "TruncatedResponseError": {
        "en": (
            "This input has too many items to process in one request (the response "
            "was cut off). Try splitting it into smaller batches."
        ),
        "ja": (
            "項目数が多すぎて一度のリクエストで処理できませんでした（応答が途中で"
            "打ち切られました）。データを小さく分割して再度お試しください。"
        ),
    },
}


def t(lang: str, key: str) -> str:
    return STRINGS[lang][key]


def error_message(exc: Exception, lang: str) -> str:
    mapping = ERROR_MESSAGES.get(type(exc).__name__)
    return mapping[lang] if mapping else str(exc)


def localize_columns(df, lang: str):
    rename = {col: COLUMN_LABELS[col][lang] for col in df.columns if col in COLUMN_LABELS}
    return df.rename(columns=rename)
