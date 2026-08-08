# Inventory Ingestion Assistant

**Turns a Japanese retailer's messy inventory data — a photo of a handwritten count sheet, or an inconsistent CSV export — into clean, structured, catalog-ready data, with no integration work and no engineering team required on their side.**

## TL;DR

Claude reads a messy CSV export or a photo of a handwritten count sheet, cross-checks every line item against a SKU database through tool use, and flags anything that looks like a data-entry error before it can reach a live sales channel — so a retailer with no engineers on staff can still get onto a modern storefront. Proven with a real eval suite, not just a demo: 100% SKU-match and quantity accuracy on both Opus 5 and Sonnet 5, reproducible across repeat runs (below). Because Sonnet matches Opus exactly on everything except judgment calls on borderline anomalies, the pipeline defaults to the cheaper, faster Sonnet 5 and escalates only the genuinely ambiguous items to Opus 5. Everything after this section expands on how it works, what's built on top of it, and what's honestly still missing.

| Model | SKU match | Quantity | Anomaly detection | Total time | Total cost |
|---|---|---|---|---|---|
| `claude-opus-5` | 100% | 100% | 100% | 212.9s | $0.53854 |
| `claude-sonnet-5` | 100% | 100% | 88% | 105.8s | $0.25925 |

*(8-case CSV eval suite, 2026-08-03 — full breakdown, reproducibility check, and cost/latency at 10,000 SKUs further down.)*

## The problem this is built from

A recurring pattern with Japanese retailers — including large, established ones — is that inventory data quality is poor: inaccurate, out of date, sometimes still hand-counted on paper. The blocker to fixing it usually isn't willingness, it's resources: these retailers don't have engineers on staff to build or maintain an SFTP/API integration, and most integration tooling assumes they do.

**The reframe:** Claude can't fix bad data at the source. But it can remove the *requirement* for clean structured data or an engineering team to exist before a retailer can participate in a modern sales channel at all. If the input can be "a photo taken on a store manager's phone," the integration barrier mostly disappears.

## Architecture

```
 ┌──────────────┐    ┌───────────────────┐    ┌───────────────────┐    ┌────────────────────┐
 │ Input        │    │ Claude extraction │    │ Structured JSON   │    │ Catalog export     │
 │ CSV or photo │──▶ │ vision + tool use │──▶ │ + anomaly flags   │──▶ │ Shopify / DoorDash │
 │ EN or JA     │    │ vs. mock SKU DB   │    │ 3-way safety gate │    │ EN + JA, per SKU   │
 └──────────────┘    └───────────────────┘    └───────────────────┘    └────────────────────┘
```

1. **Input** — a messy CSV (wrong headers, abbreviations, Shift-JIS encoding) or a photo of a handwritten count sheet, in English or Japanese
2. **Extraction** ([`ingest.py`](ingest.py)) — Claude reads the input (Sonnet 5 by default for CSV, escalating borderline items to Opus 5 — see below; Opus 5 for photo vision), calls a `lookup_sku` tool to cross-check every line item against [`sku_database.json`](sku_database.json) (a mock SKU master with bilingual names, pricing, and par levels), and judges whether each count looks like a data-entry error relative to that SKU's typical on-hand quantity
3. **Safety gate** — every extracted item lands in one of three buckets before it can reach a sales channel:
   - **Ready to publish** — matched a known SKU, count looks sane
   - **Held for review** — matched a SKU, but the count was flagged as anomalous (e.g. "200 vs. typical 15 — likely a trailing zero"); excluded from live availability until a human confirms
   - **Unmapped** — no SKU match at all; needs a human to create the catalog entry
4. **Availability thresholds** — an in-catalog item can still be marked unavailable if its count is below a configurable reorder threshold (per-SKU default, or a global override), without being pulled from the catalog entirely
5. **Catalog export** ([`catalog_export.py`](catalog_export.py)) — one canonical schema, rendered into real platform formats: a Shopify product CSV (matching Shopify's current importer columns) and a DoorDash Menu Push JSON (matching DoorDash's documented schema), each in English or Japanese. Adding a new channel is one adapter function, not a rewrite of the pipeline.

## What's built

The core proof-of-concept is one clean, scored loop: messy input in, structured JSON out, accuracy measured against known-correct fixtures (see Eval results, right after this section). Everything past that — batch uploads, SKU onboarding, JAN codes, expiration tracking, the audit trail, cost-optimized model routing, nightly Batch API processing — is a real extension built directly on top of that same pipeline, not a separate side project. Grouped that way below so the core story isn't buried in the list.

### Core pipeline

- **Both input types**: messy/inconsistent CSVs and photos of handwritten sheets, including harder cases (crossed-out corrections, mixed English/Japanese on one line, blur/noise simulating a real phone photo)
- **Demo UI**: Streamlit app ([`app.py`](app.py)) tying the whole pipeline together end to end
- **Eval framework**: 8 fixtures scoring SKU-match / quantity / anomaly-detection accuracy, a 12-case robustness suite (empty/corrupted/huge/garbage input), and a repeat-run reproducibility check (multiple runs per model, checked for variance rather than trusting one lucky pass) — see below
- **Bilingual throughout**: UI toggle, bilingual SKU catalog data, bilingual error messages, independent catalog-language selector so a JA-speaking operator can still publish an EN storefront (or vice versa) — not a side feature for this specific use case: a real Japanese retailer's data *is* bilingual
- **Robustness**: typed error handling for empty files, bad encodings (Shift-JIS/CP932 — a real Japanese Excel default, not a hypothetical), corrupted images, oversized uploads, and transient API failures (auto-retried with backoff), all surfaced as clear bilingual messages instead of stack traces
- **History**: every upload persists to disk; re-viewing a past run costs zero API tokens
- **Cost control**: Streamlit rerun caching so UI interactions don't silently re-trigger paid API calls

### Built on top of the core pipeline

Each one-liner below is the whole story if you're skimming; click a "Details" line for the how/why if you (or an interviewer) want to go deeper.

- **Batch uploads, one sheet per store or all stores in one sheet**: a chain can upload one file per store, or a single consolidated sheet covering every store — Claude detects which case it is and splits accordingly.

  <details>
  <summary>Details</summary>

  Claude finds the store column/prefix per row and splits the consolidated case into per-store results automatically, each with its own anomaly detection — a count that's anomalous for a small store's typical par isn't necessarily anomalous for a flagship store's.
  </details>

- **Two export modes**: full catalog (initial onboarding) or a lightweight daily stock/availability update (`catalog_export.py`, `export_mode="stock_update"`) — matching how these platforms are actually updated in practice: the catalog is set up once, then availability changes daily via a much smaller payload.

- **Claude-assisted SKU catalog onboarding** ([`sku_import.py`](sku_import.py)): a retailer's own messy master list goes through the same "Claude cleans it up" philosophy as the core pipeline, with SKU IDs assigned deterministically in code (never by the model) to guarantee no collisions. Today this bulk, whole-catalog onboarding is a CLI step (`python sku_import.py <file>`) run once to bootstrap `sku_database.json` — the app's own UI only reuses this same logic for the single-item "Add to catalog" flow below, not for onboarding a retailer's entire catalog from scratch.

- **JAN/barcode matching, a second and more reliable match key** ([`ingest.py`](ingest.py)): an exact JAN/barcode match overrides Claude's fuzzy name match whenever both are present, since at chain scale SKUs are barcode-driven, not name-driven.

  <details>
  <summary>Why, and how it's verified</summary>

  Fuzzy text matching is right for messy handwriting, but wrong for a photo with a real, scannable barcode or a CSV that already has a JAN-code column. Barcode *decoding* is deterministic local image processing (`zxing-cpp`), never something Claude reads off pixels or guesses at — Claude's only job is extracting a JAN value verbatim when it's plain text, or correlating a locally-decoded barcode to the right line item when a photo has several items in frame. Verified end-to-end against a real Claude vision call, not just unit-tested (see `tests/jan_code_tests.py` / `tests/jan_code_verify.py`). Flows through to export too: Shopify's real product CSV has a `Barcode` column (DoorDash's Menu Push schema doesn't, so no changes there — confirmed against both platforms' real docs rather than assumed).
  </details>

- **Expiration/best-by date tracking, for FEFO rotation and waste-tracking** ([`ingest.py`](ingest.py), [`catalog_export.py`](catalog_export.py)): Claude extracts a printed date, and a plain deterministic Python comparison — never an LLM judgment call — decides whether it's already past.

  <details>
  <summary>Why, and how it's verified</summary>

  A fresh-food count sheet needs more than "how many do we have" — a shelf-stable count that's technically sane can still be past its use-by date. Same design principle as JAN matching: Claude only *extracts* the date (from packaging in a photo, or a CSV column, normalized to `YYYY-MM-DD`); whether it's actually passed is computed, not judged. An item past its date is held back from live availability exactly like an anomalous count is — an item can be held for both reasons at once — but unlike an anomaly, a still-sellable item also carries its (future) expiration date through to the catalog for proactive rotation. Verified end-to-end against a real Claude call, not just unit-tested (see `tests/expiration_tests.py` / `tests/expiration_verify.py`). No platform export field for this in v1 — confirmed neither Shopify's nor DoorDash's real schema has one.
  </details>

- **Resolution audit trail, for chains with a franchise/HQ split** ([`history.py`](history.py), [`app.py`](app.py)): every held-back item gets an approve/reject action with a name and note, persisted per run and rolled up into a chain-wide log — the "who actually looked at this anomaly" record an enterprise buyer will ask for.

  <details>
  <summary>Details</summary>

  A held-back item isn't the end of the story — someone has to decide to publish it anyway or discard the count. Resolutions persist alongside that run (`history/<run_id>/resolutions.json`) and surface two ways: per-run (did *this* item get cleared) and as a rolling log across every store's runs. No real authentication behind it in this demo — the resolver's name is a free-text field, not a login — see Known limitations.
  </details>

- **Two-tier model selection for CSV ingestion, defaulting to the cheaper model** ([`ingest.py`](ingest.py)): `ingest_csv` defaults to Sonnet 5 and automatically escalates only the items it's actually unsure about — no SKU match, or a flagged-anomalous count — to Opus 5 for a second look, splicing the improved read back in.

  <details>
  <summary>Why, and how it's verified</summary>

  The eval results below show Sonnet 5 matches Opus 5 exactly on SKU matching and quantity extraction — the two components with an objectively correct answer — at less than half the cost; the one real divergence is anomaly judgment on genuinely borderline counts (`case_08`). So escalation (`_escalate_borderline_items`) only pays full Opus rates on the handful of genuinely ambiguous rows in a large upload, not all 10,000.

  Splicing the escalated read back in only works if the escalation call returns exactly one item per borderline row in the same order, so the re-extraction prompt numbers each row and tells the model explicitly never to merge or split rows — and `_splice_escalated_items` refuses to splice at all if the count doesn't match what was sent, leaving every borderline item at its original (imperfect but not misattributed) read rather than risk silently attaching one row's data to a different row.

  Verified end-to-end against real Claude calls, not just unit-tested (see `tests/escalation_tests.py` / `tests/escalation_verify.py`) — `tests/escalation_verify.py` asserts each specific item's outcome individually, not just an aggregate "something escalated" signal: a deliberately-anomalous item correctly matched its SKU and stayed flagged anomalous, and a deliberately-unmatched item correctly came back unmatched, both after a confirmed second (Opus) API call.

  The eval suite explicitly opts out of this (`escalate=False`) so the published Opus-vs-Sonnet comparison below stays a clean single-model measurement, not a silent hybrid. The photo/vision path is unaffected — it keeps defaulting to Opus 5, since no accuracy comparison exists yet for handwriting (see Known limitations).
  </details>

- **Scored handwriting-precision check for regional fish/produce names** ([`test_cases/generate_mock_sheet.py`](test_cases/generate_mock_sheet.py), `tests/handwriting_variance_verify.py`): confirms genuinely novel regional items (a local fish/produce name not in the catalog) correctly land as unmapped instead of getting falsely matched to an unrelated SKU — the harder precision question a larger grocer's fresh case actually raises.

  <details>
  <summary>Details</summary>

  The other two mock handwritten sheets test messy handwriting of items that already exist in the catalog; this one tests seasonal/regional fish and produce (dried opened saury, Malabar spinach) a convenience-store-oriented SKU database was never built to include. A false-positive fuzzy match (silently treating a genuinely new product as an existing one) is worse than an honest unmapped result, so the check pairs two negative controls (genuinely novel items, must stay unmapped) with one positive control — a colloquial name for a real catalog item (しゃけおにぎり for the salmon onigiri SKU) still resolving correctly. Verified against a real Claude vision call: all 3 rows extracted, the positive control matched, zero false positives on the two novel items.
  </details>

- **Inline "add to catalog" for unmapped items** ([`app.py`](app.py), reusing [`sku_import.py`](sku_import.py)): a one-click button on an unmapped item runs it through the same Claude-assisted onboarding as a full catalog import and assigns it a deterministic SKU ID — no need to leave the results view for one new product.

  <details>
  <summary>Details</summary>

  A smaller retailer with genuinely regional/seasonal products (a local name for a fish, a seasonal vegetable with no generic SKU) shouldn't have to leave the results view just to add one new product. Since the SKU ID is unambiguously known the moment onboarding succeeds, the item's match is patched directly into the saved run (`history.update_result`) rather than waiting on a full paid re-extraction to notice the fix. That patch is persisted to disk immediately, but doesn't repaint the page on its own — the click doesn't trigger a rerun, so the corrected match becomes visible on the *next* interaction that reruns the page (reloading the run from history is the reliable way to trigger that; the app's own copy says exactly this, not "immediately," to avoid overclaiming what a single click actually does).

  Every catalog item now carries a stable `item_index` (its position in the original extraction, not in whichever bucket it lands in) — this is also what the resolution audit trail keys resolutions against, so a shifting bucket-position never gets confused with item identity; see `catalog_export.build_catalog`'s docstring and `tests/audit_tests.py`'s `test_resolution_survives_held_for_review_reordering` for the regression this guards against.

  Free unit tests cover the ID assignment, persistence, and unmapped→catalog_items re-routing (`tests/add_to_catalog_tests.py`); the Claude onboarding call itself is the one piece only manually verified, same practice as the barcode/expiration features.
  </details>

- **Nightly Batch API processing** ([`batch_ingest.py`](batch_ingest.py)): the same extraction pipeline, resubmitted as sequential batches instead of live calls, for a chain that wants "process last night's uploads by morning" instead of a live answer — see the dedicated Scaling section below for the full design and an honest real-world latency data point.

## Eval results

_Run via `python eval.py` (single model), `python compare_models.py` (side-by-side), or `python reproducibility_check.py` (repeat runs). The table below is backed exactly by the committed [`model_comparison.json`](model_comparison.json) and [`reproducibility_results.json`](reproducibility_results.json) — per-item breakdowns are in there. Running `python eval.py` yourself writes a fresh `eval_results.json` locally (gitignored, not committed) — expect its numbers to differ slightly from the table below, since cost/timing vary a bit run to run (see "Reproducibility check" below for how much). **All 8 fixtures are CSV input** — the photo/vision path is tested separately (see "Known limitations" below) and isn't reflected in these numbers._

Run on `claude-opus-5`, 2026-08-03:

| Case | SKU match | Quantity | Anomaly detection | Cost |
|---|---|---|---|---|
| case_01_clean | 100% | 100% | 100% | $0.06267 |
| case_02_messy_headers | 100% | 100% | 100% | $0.06735 |
| case_03_abbreviations | 100% | 100% | 100% | $0.07825 |
| case_04_anomalies | 100% | 100% | 100% | $0.07194 |
| case_05_missing_units | 100% | 100% | 100% | $0.06531 |
| case_06_unknown_item | 100% | 100% | 100% | $0.05887 |
| case_07_japanese_names | 100% | 100% | 100% | $0.06041 |
| case_08_borderline_not_anomaly | 100% | 100% | 100% | $0.07374 |
| **OVERALL** | **100%** | **100%** | **100%** | **$0.53854** (8 cases, ~213s) |

**A deliberately honest data point**: `case_08` is a borderline case by design (two items each ~2.5x over their typical par, meant to test against over-eager anomaly flagging). Earlier in this project's development, one Opus run flagged both items as anomalies where the fixture expects "looks fine" — a real, observed flip, not a hypothetical one. That's not a bug; it's the eval framework doing its job by surfacing where the model's judgment is a genuine coin-flip versus where it's reliably correct.

### Reproducibility check

A single 100%/100%/100% run is worth being suspicious of — real evals usually show *some* imperfection, and a perfect score on every axis is exactly the kind of result that deserves a second look before it goes in front of a technical interviewer. So: **each model was run against the full 8-case suite multiple times**, back to back, to check whether the headline numbers hold up or were a lucky draw. Full data in [`reproducibility_results.json`](reproducibility_results.json) — the numbers below are exactly what's in that file, nothing rounded up or folded in from elsewhere.

| Model | Runs (all in `reproducibility_results.json`) | SKU match | Quantity | Anomaly detection |
|---|---|---|---|---|
| `claude-opus-5` | 3, back to back | 100% every run | 100% every run | 100% every run |
| `claude-sonnet-5` | 2, back to back | 100%, 100% | 100%, 100% | 87.5%, 87.5% — identical both times |

**What this actually shows, stated plainly:**
- SKU matching and quantity extraction are **fully reproducible** on both models — 100% across every saved run, no exceptions. That part of the "suspiciously perfect" number holds up under repeat testing.
- All 3 saved Opus runs scored 100% on anomaly detection too — but that shouldn't be read as "Opus never disagrees with itself." The `case_08` flip described just above (one Opus run, earlier in this project's development, flagging both borderline items as anomalies) is real and is the actual reason `case_08` exists as a fixture at all. Its raw output wasn't saved into this reproducibility artifact, though, so — in the interest of only claiming what's independently checkable from what's in this repo — it's reported separately here rather than folded into the table as a 4th run.
- Sonnet's anomaly score is **not flaky** — it's a stable 87.5% (7/8) across both saved runs, always on the same case. Sonnet isn't randomly noisy here; it's *systematically* more conservative than Opus about calling a ~2.5x-over-par count an anomaly. That's a real, repeatable behavioral difference between the two models, not run-to-run noise.

## Model comparison: Opus 5 vs. Sonnet 5

Run on the same 8-case suite, 2026-08-03:

| Model | SKU match | Quantity | Anomaly detection | Total time | Total cost |
|---|---|---|---|---|---|
| `claude-opus-5` | 100% | 100% | 100% | 212.9s | $0.53854 |
| `claude-sonnet-5` | 100% | 100% | 88% | 105.8s | $0.25925 |

Sonnet was **2.1x cheaper and ~2x faster**, and matched Opus exactly on extraction (SKU matching and quantity — the two components with an objectively correct answer). The one point where they diverged: `case_08`, the deliberately-borderline case described above.

**The honest architecture takeaway**: on unambiguous cases, both models are fully reproducible and equally accurate, at less than half the cost on Sonnet — so "always use the bigger model" isn't the right default here. The real, repeatable difference is that Sonnet is consistently more conservative on borderline anomaly calls, while Opus's read of the same case is itself not fully stable run to run. Which model (or which anomaly-confidence threshold) to default to in production depends on how costly a false "not anomaly" is for a given retailer versus how costly an over-cautious "flag everything borderline" is — a real tradeoff, not a foregone one.

## Scale: does this hold up at 10,000+ SKUs?

The demo ships with 88 real, hand-curated SKUs, but a real retailer's master list is often 10,000+. Tested empirically (`tests/scale_test.py`) with a synthetic 10,000-SKU database generated offline from the real 88 (pack-size/flavor variants, zero API cost to generate) — two separate questions, since they have different answers:

**Local lookup latency** — the SKU catalog is searched locally on every `lookup_sku` tool call, so this is pure compute, free either way, but it does need to actually scale. The naive per-candidate `difflib` matcher this project started with did not:

| Catalog size | Naive difflib scan | Indexed rapidfuzz | Speedup |
|---|---|---|---|
| 88 SKUs | 3.5 ms/lookup | 0.20 ms/lookup | 18x |
| 10,000 SKUs | 420.9 ms/lookup | 4.68 ms/lookup (+16.4 ms once, to build the index per ingestion) | 90x |

At 10,000 SKUs, the naive approach added 15-20+ seconds of pure lookup latency to a 50-item count sheet — a real problem, not a hypothetical one. Switched to an indexed search (`rapidfuzz.process.extract` over a prebuilt name→SKU index, built once per ingestion and reused across every tool call within it) — sub-5ms per lookup even at 10,000 SKUs, and match quality held: the eval suite still scores 100% SKU-match / 100% quantity / 100% anomaly detection with the indexed matcher, and a spot-check of 3 known items against both the 88-SKU and 10,000-SKU databases matched the identical, correct SKU every time.

**API token cost** — the SKU database is never sent to Claude directly; it's only searched locally, and `lookup_sku` always returns at most 3 candidates regardless of catalog size. Verified with real API calls (3 runs each, same 3-item test sheet, against the 88-SKU vs. 10,000-SKU database):

| Catalog size | Avg input tokens | Avg output tokens |
|---|---|---|
| 88 SKUs | ~6,906 | ~1,479 |
| 10,000 SKUs | ~7,528 | ~1,616 |

Cost is **not perfectly flat** — call-to-call variance within the same database was already ±150 tokens (Claude's anomaly-reasoning text isn't word-for-word identical run to run), and on top of that there's a real, consistent ~9% increase going from 88 to 10,000 SKUs. The cause: the synthetic 10,000-SKU database's names are longer (e.g. "Bottled Green Tea 500ml (Family Pack)" vs. "Bottled Green Tea 500ml"), so the up-to-3 candidates returned by `lookup_sku` are a few tokens longer each — not the database size itself leaking into the prompt. In dollar terms this is negligible (roughly +$0.006 per 3-item ingest at Opus pricing), but it's worth stating precisely rather than claiming the cost is fully independent of catalog size, which it's close to but not exactly.

## Scaling: Batch API

The Streamlit demo's pipeline is synchronous — one upload, one live request, one response, because a human is watching and wants an answer in seconds. That's the right shape for the demo, but it's the wrong shape for the actual operational pattern at scale: a retailer chain doing nightly counts across dozens of stores doesn't need a live response, it needs "process all of last night's uploads and have the catalog updated by morning." That's exactly what the [Batch API](https://platform.claude.com/docs/en/build-with-claude/batch-processing) is for — `batch_ingest.py` builds and reuses this instead of just describing it.

- Each store's CSV/photo becomes one request in a batch (`client.messages.batches.create`, keyed by `custom_id` = store ID), reusing the exact same `SYSTEM_PROMPT`, `LOOKUP_SKU_TOOL`, and `OUTPUT_SCHEMA` already in `ingest.py` — no extraction logic is duplicated, only how requests get submitted changes.
- Batch API requests are single, stateless calls, so the live path's multi-turn tool loop becomes a poll-and-resume pattern across *sequential batches*, one per turn: a `tool_phase` round resolves `lookup_sku` calls locally against the same indexed search every live call uses, then a `final_phase` round gets the structured output. Items that finish early (no more tool calls needed) drop out of later rounds instead of waiting on the slowest item in the batch.
- The anomaly-gate and catalog-export logic (`catalog_export.py`) don't change at all — they're pure functions over the extracted JSON, indifferent to whether that JSON came from a live call or a batch result.

**Verified against a real 2-store batch, not just imported cleanly** (`tests/batch_verify.py`): both stores' items came back correctly matched to real SKUs across the full tool_phase → final_phase round sequence. A follow-up review pass then found and fixed three real bugs in the round-transition logic that a 2-item happy-path run doesn't exercise; a second review pass after that verified the fixes were actually correct (not just plausible-looking) — including catching an inaccuracy in this very section's first draft, corrected below. 16 free unit tests (`tests/batch_ingest_tests.py`) now cover the deterministic, local pieces — building each item's initial request content, routing an invalid item straight to an error without submitting a batch, per-item result handling for a round, and all three bugs described just below, using fake result objects so none of it needs a live call.

<details>
<summary>Three bugs found in this state machine, and how they were fixed</summary>

- **An item forced past `MAX_TOOL_ITERATIONS` was submitted with no instruction to actually answer.** When an item is forced out of `tool_phase` past the round cap, its last message is a `tool_result` turn (role `"user"`) — and the original code never attached a completion instruction to it at all; the item was submitted relying solely on `output_config`'s format constraint, with nothing telling the model to stop calling tools and answer now. (An earlier draft of this note claimed the bug was a role-alternation violation — a second review traced the actual prior code and found that specific failure mode doesn't occur; this is the real one.) Fixed by appending the instruction as an extra content block on that *same* turn (`_force_final_phase`) — tool_result blocks first, text after, per the Messages API's documented ordering for a single turn — rather than either omitting it or adding it as a separate message (which would be its own, different problem: two consecutive user turns with no assistant turn between them). Low practical likelihood (`MAX_TOOL_ITERATIONS=20`, a lot of tool-use rounds for one item), but a real gap in exactly the cutoff path.
- **A duplicate `custom_id` silently dropped an item with no error.** `BatchInput`'s own docstring says `custom_id` must be unique, but nothing enforced it — a collision just overwrote the first item's state with the second's in the `tool_phase` dict, and the first item never appeared anywhere in the output. Since the documented pattern is `custom_id` = store ID, an accidental duplicate in a real nightly upload would have silently dropped a whole store's count. Fixed with an explicit uniqueness check at the top of `ingest_batch`, raising `IngestError` immediately, before anything is submitted, rather than failing silently.
- **The round loop trusted the Batch API's results to exactly match what was submitted.** It built the next round purely from `results.items()`, with no check against what was actually sent: a `custom_id` missing from the results would vanish from the batch's final output with no explanation, and an unexpected `custom_id` present in the results would crash the entire run with an `AttributeError` (killing everything accumulated in `done`, since nothing is persisted incrementally mid-batch). Fixed by extracting the reconciliation into its own function (`_reconcile_round`) that tracks exactly what was submitted each round, explicitly surfacing anything missing from the results as an error instead of silently dropping it, and ignoring (rather than crashing on) any unexpected `custom_id` in the results.

Re-verified against a fresh, real 2-store batch after these fixes — passed clean, and notably faster than the first verification run, with no repeat of the earlier overload delay.
</details>

**An honest latency data point, not the vendor's headline number**: Anthropic documents Batch API turnaround as "usually within an hour, max 24." The real run backing the verification above took much longer than "usually within an hour" — one round sat at `processing_status: in_progress` for close to 7 hours before completing, while the following two rounds each finished in 3-4 minutes once the queue cleared. That slow round coincided with a period of genuine Anthropic API overload (`529 Overloaded` errors) independently hit elsewhere in this same session, not a bug in this code — but it's a real, observed data point, not a hypothetical one, and the honest takeaway is: for a nightly batch job, budget for the full 24-hour window, not the "usually an hour" case. The 50% cost reduction versus the live API is Anthropic's documented, flat Batch API pricing (identical model and prompt either way) — not something this project re-benchmarked, since it's a fixed platform rate rather than model- or prompt-specific behavior.

## Known limitations / explicitly out of scope

- **Uber Eats adapter** — the pattern supports it (one more function in `catalog_export.py`), just not built for this pass; DoorDash + Shopify only
- **No live platform API calls** — everything is file-based export (the CSV/JSON a retailer or their engineer would upload), since there are no real merchant credentials for DoorDash, Uber Eats, or Shopify to call against
- **Mock SKU database** — 88 SKUs (grown from an initial hand-built 20 via the Claude-assisted onboarding tool, `sku_import.py`), standing in for a real inventory master; the 10,000-SKU scale test above uses a synthetic database, not 10,000 real curated products
- **Match precision at scale beyond raw latency** — the 10,000-SKU benchmark confirms lookup speed and end-to-end token cost hold up, but a database with many more genuinely similar/confusable product names (as opposed to synthetic pack-size variants of the same 88 base products) hasn't been separately stress-tested for match precision
- **The vision (photo) path is functionally tested but not fully accuracy-scored** — all 8 eval fixtures are CSV input, so the headline 100%/100%/100% numbers measure the CSV path only. The photo path is exercised in `tests/edge_case_tests.py` and manual testing, mostly as a did-it-crash check, not scored against known-correct fixtures the way CSV is — with one exception (details below).

  <details>
  <summary>Details</summary>

  One specific, real dimension now IS scored: `tests/handwriting_variance_verify.py` checks that handwritten regional/seasonal fish and produce names — the kind a larger grocer's fresh case would carry, but a convenience-store-oriented SKU database wouldn't — extract correctly and, critically, don't get *falsely* fuzzy-matched to an unrelated existing SKU, while a colloquial name for a real catalog item still resolves correctly (positive control). That's one precision dimension, not the full CSV-suite treatment; extending the eval suite with scored image fixtures across more dimensions is still the natural next step before claiming photo-path accuracy on the same footing as CSV.
  </details>
- **Streamlit UI automation** — the file-upload flow is verified via direct Python calls rather than browser automation (a tooling limitation in how this was built, not a gap in the app itself)
- **JAN/barcode override is silent in v1** — when an exact JAN match disagrees with Claude's fuzzy name match, the JAN match wins with no separate flag raised (deliberately not overloading `anomaly`/`anomaly_reason`, which specifically mean "quantity looks like a data-entry error"). A disagreement between the two is a real, interesting signal (e.g. a mislabeled product or a wrong barcode) that isn't surfaced anywhere yet — a natural next step, not built for this pass.
- **Upload history has no retention/pruning** — every run (`history.py`) persists to disk forever, with no cap or cleanup. Fine for a demo; a real deployment running daily for months would need a retention policy.
- **The resolution audit trail has no real authentication** — approving or rejecting a held item just takes a free-text name, not a login; anyone with the app open can resolve as anyone. Real deployment would need this tied to an actual identity provider, not a text box.
- **Expiration-date tracking has no platform export field, and no separate mismatch UI beyond the hold** — extraction and the internal held-back gate work end-to-end, but the date isn't pushed to Shopify or DoorDash (neither has a native field for it), and there's no dedicated "items expiring soon" view yet — only a binary already-past-date hold.
- **LINE bot delivery — deliberately skipped, not just deferred** — a Japanese convenience-store operator's actual daily workflow runs through LINE (store managers get alerts there, not email), so this was on the shortlist. Unlike every other export here, it can't be built and verified without a real LINE Official Account and Messaging API credential this project doesn't have.

  <details>
  <summary>Why this one wasn't half-built</summary>

  Every other export in this project (Shopify CSV, DoorDash JSON) is a file format that can be built and verified against real published schemas with zero live credentials. A LINE bot requires an actual channel access token/secret to send anything — there's no way to build and verify a genuine integration without one, and fabricating a "mock" push (no real channel, no real delivery) would misrepresent what was actually tested, unlike this project's other file-based exports.
  </details>

## How to run

Layout: the app and core pipeline (`app.py`, `ingest.py`, `catalog_export.py`, `history.py`, `i18n.py`, `sku_import.py`) plus the eval/comparison tooling (`eval.py`, `compare_models.py`, `reproducibility_check.py`, `generate_jan_codes.py`) live at the repo root; every unit test and manual verification script lives under [`tests/`](tests); test fixtures live under [`test_cases/`](test_cases).

```bash
cd inventory-ingestion-assistant
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # paste your ANTHROPIC_API_KEY in

streamlit run app.py                # the demo UI
python eval.py                      # accuracy eval (defaults to Opus 5)
python eval.py claude-sonnet-5      # same eval, different model
python compare_models.py            # Opus vs Sonnet side by side
python reproducibility_check.py     # repeat runs per model, checks for variance
python tests/edge_case_tests.py           # robustness suite (--free-only to skip paid cases)
python tests/jan_code_tests.py            # JAN/barcode matching unit tests (free, no API calls)
python tests/jan_code_verify.py           # JAN/barcode end-to-end check against a real Claude call (paid)
python tests/expiration_tests.py          # expiration-date date-math unit tests (free, no API calls)
python tests/expiration_verify.py         # expiration-date end-to-end check against a real Claude call (paid)
python tests/audit_tests.py               # resolution audit trail unit tests (free, no API calls)
python tests/add_to_catalog_tests.py      # inline add-to-catalog unit tests (free, no API calls)
python tests/escalation_tests.py          # Sonnet/Opus escalation-routing unit tests (free, no API calls)
python tests/escalation_verify.py         # escalation end-to-end check against real Claude calls (paid)
python tests/handwriting_variance_verify.py  # regional fish/produce handwriting precision check (paid)
python tests/scale_test.py                # 10,000-SKU cost/latency benchmark (small real API cost)
python tests/batch_ingest_tests.py        # batch request-building unit tests (free, no API calls)
python tests/batch_verify.py              # real Batch API round-trip check (paid, can take hours -- see Scaling section)
```

Everything under `tests/` is a test or one-off manual-verification script, run from the repo root exactly as above (each adds the root to `sys.path` itself, so this works whether you're running one file or all of them). `*_tests.py` files are free and safe to run anytime; `*_verify.py` files make real, small Claude API calls and are meant to be run manually, not in a loop.
