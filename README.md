# Zotero AI Extractor

A local Python tool for processing studies in Zotero, extracting **in vivo exposure-group data** from attached research PDFs with Gemini, and preparing reviewable records for an Excel workbook.

The project reads Zotero through its local API, downloads/reads attached PDFs locally, sends article text to the configured AI provider, and checks extracted evidence against page-numbered PDF text. Batch mode is **draft-only by default**. A human must review values, source quotes, and study scope before using any result.

## What it does

- Reads bibliographic records and PDF attachments from Zotero Desktop.
- Matches studies to the `Studies` sheet in a user-supplied workbook (DOI/title matching, with review queues for unresolved cases).
- Extracts in-vivo exposure groups using the project prompt and Gemini structured JSON output.
- Checks whether quoted evidence can be found on the cited PDF page and applies structural/scope checks.
- Saves local drafts, processing state, and review queues under `data/`.
- Can optionally import eligible results into the workbook with `--auto-import`; review flags are retained where needed.

Quote-location checks confirm that text appears on a cited page. They do **not** establish that the interpretation is scientifically correct. Human review remains required.

## Requirements

- Windows 10/11 (the included setup commands use PowerShell)
- Python 3.11 or newer
- Zotero Desktop on the same computer, running while the tool connects
- A Gemini API key from [Google AI Studio](https://aistudio.google.com/app/apikey)
- A project workbook with the expected `Studies` and `Exposure_Groups` sheets and columns

## Setup

Open PowerShell in the project folder, then create an isolated Python environment and install dependencies:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If Python 3.13 is unavailable, use another installed Python 3.11+ version with `py -3.12` (or check versions with `py --list`).

Create your private configuration file:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set `GEMINI_API_KEY` to your own key. The default provider is Gemini. Keep `.env` private; it is excluded from Git.

Enable Zotero's local API in **Settings → Advanced** by turning on **Allow other applications on this computer to communicate with Zotero**. Leave Zotero open. The default local address is `http://127.0.0.1:23119/api`; no Zotero web API key is needed for this local connection.

Place your private workbook at `data/Main-Excel.xlsx`, or set `WORKBOOK_PATH` in `.env` to its location. The workbook is user data and is intentionally not included in this repository. The workbook must follow the project’s expected schema; use a compatible project workbook rather than an empty spreadsheet.

## Check connections

With Zotero open and `.env` configured, check each connection:

```powershell
python check_zotero.py
python check_gemini.py
```

The Zotero check reads up to five items. The Gemini check sends a small structured-output request. Neither command changes Zotero or the workbook.

## Run the batch processor

Start with a small limit to inspect the draft workflow:

```powershell
python run_batch.py --start S0028 --limit 1
```

Batch mode defaults to **draft and review-queue only**. It does not import rows into the workbook unless `--auto-import` is explicitly supplied. Other useful commands:

```powershell
python run_batch.py --show-status
python run_batch.py --resume
python run_batch.py --retry-failed
python run_batch.py --retry-review
python run_batch.py --help
```

`--start` takes a Study_ID such as `S0028`; `--limit` caps the number processed. `--workbook PATH` can override `WORKBOOK_PATH` for one run. Review command options and effects with `--help` before using them. `--auto-import` writes eligible data into the workbook and should only be used after you understand the import rules and have a backup.

To extract one Zotero parent item instead of running the batch matcher:

```powershell
python extract_exposure_groups.py RYS5PXGX
```

Replace the example with the Zotero parent item key from your library. If matching cannot identify a study, a verified workbook ID can be supplied with `--study-id S0808`. If an item has multiple PDFs, choose one with `--pdf-index 2` (the displayed list is one-based).

## Local files and outputs

Runtime data is created under `data/`, including:

- `data/extraction_drafts/` — JSON and CSV extraction drafts
- `data/extracted_text/` — page-labeled text extracted from PDFs
- `data/review_queue/` — review and manual-entry queues
- `data/processing_state.sqlite3` — resumable local processing state
- `data/study_catalog.json` — workbook-derived study lookup cache
- `data/backups/` — workbook backups created by import operations

These files can contain article text, study information, or private workbook data. They are excluded from Git; do not commit them or source PDFs to a public repository.

## Human review and data handling

- Review each extracted row and its page-specific source quote against the article before relying on it.
- A successful evidence-location check is not semantic or scientific validation.
- Scanned PDFs with little selectable text may not be processable; OCR is not provided by this workflow.
- Article text is sent to the configured AI provider. Check the provider’s current privacy, retention, and pricing terms before sending unpublished, confidential, or sensitive work.
- Respect copyright and the terms that apply to articles in your library.
- Never commit API keys, `.env`, private workbooks, Zotero exports, PDF files, or generated drafts.

## Development

Install test dependencies and run the offline suite:

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The tests do not require live Zotero or Gemini credentials. Workbook tests use a small synthetic fixture in `tests/fixtures/`; it contains no real study records. GitHub Actions runs this offline suite on pushes and pull requests.

## Configuration reference

Common settings in `.env`:

| Variable | Purpose | Default |
| --- | --- | --- |
| `AI_PROVIDER` | AI backend (`gemini`, `gapgpt`, or `qwen`) | `gemini` |
| `GEMINI_API_KEY` | Gemini API key | *(required for Gemini)* |
| `GEMINI_MODEL` | Gemini model name | `gemini-3.5-flash-lite` |
| `ZOTERO_BASE_URL` | Zotero Desktop Local API | `http://127.0.0.1:23119/api` |
| `ZOTERO_USER_ID` | Local library user ID | `0` |
| `WORKBOOK_PATH` | Workbook path | `data/Main-Excel.xlsx` |
| `BATCH_DELAY_SECONDS` | Delay between batch requests | `2` |

Provider-specific alternatives are documented in `.env.example`. Only configure the key and endpoint for the provider you select.

## License

This project is released under the [MIT License](LICENSE).
