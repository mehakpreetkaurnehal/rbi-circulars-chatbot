# Implementation Plan: Pure Raw Ingestion & Archival Pipeline

**Target Scope:** Raw Data Ingestion & Local Archival (Strictly Zero Pre-Processing, Zero Text Extraction, Zero Database).  
**Target Sources:** Exclusively **Notifications** (`NotificationUser.aspx`) and **Withdrawn Circulars** (`NotificationUserWithdrawnCircular.aspx` across 3 sub-categories).  
**Corpus Target:** Last 2 Years (Dynamically Configurable: e.g., 2024–2026).  
**Architecture Style:** Modular, Fault-Tolerant, Worker-Controlled, Checkpointed, and Telemetry-Audited.

---

## 1. Core Modular Architecture Principles

To ensure complete modular independence (so future parsing, database, or LLM changes never break or re-trigger raw downloads):

1. **Strict Zero-Parsing Boundary:**  
   Ingestion owns **only network discovery and byte archival**. It saves raw `.html` as-is and raw `.pdf` as-is to local disk. It does **not** extract images, count images, parse tables, chunk text, or write to a database. All embedded `<img>` tags and `<table>` structures remain untouched inside the raw files on disk.
2. **Dual Preservation (HTML and PDF Both Saved):**  
   If a circular contains both an HTML covering letter and an attached PDF document (`HTML_AND_PDF`), the downloader **downloads and archives both untouched**. We deliberately **do not prioritize or choose between HTML vs PDF at this stage**. The decision of whether to parse the HTML covering letter or the PDF annexure is deferred entirely to Stage 2 (Preprocessing).
3. **Downstream Safety & Re-run Isolation:**  
   Any future change to text extraction algorithms, table matrix builders, or multimodal vision models will read directly from the saved local `data/raw/` files. **The RBI portal will never be re-scraped** when tuning extraction logic.
4. **3-Tier Configuration Architecture:**
   * **Tier 1 (`.env`):** Machine-specific paths and secrets (e.g., custom root directories, proxy credentials).
   * **Tier 2 (`config/config.ini` / `src/config.py`):** Tunable engineering defaults (`max_workers = 2`, `request_timeout = 30`, `jitter_min = 1.0`, `jitter_max = 2.0`).
   * **Tier 3 (CLI Arguments):** Dynamic runtime overrides (`--url`, `--limit`, `--years`, `--workers`). Avoids forcing developers to edit `.env` files for simple test runs.

---

## 2. Project Blueprint & Folder Layout

```text
RBI_circulars/
├── config/
│   ├── config.ini                  # Tunable defaults (workers, timeouts, jitter delays, headers)
│   └── .env.example                # Machine-specific settings template
│
├── data/
│   ├── raw/
│   │   ├── html/                   # Raw untouched .html files (<doc_id>.html)
│   │   └── pdf/                    # Raw untouched .pdf files (<doc_id>.pdf)
│   ├── manifest/
│   │   └── discovery_manifest.json # Catalog index of discovered URLs, years, and sub-categories
│   └── checkpoints/
│       ├── ingest_checkpoint.json  # Master atomic checkpoint state machine
│       └── reports/                # Per-circular telemetry JSON reports (<doc_id>.json)
│
├── src/
│   ├── __init__.py
│   ├── config.py                   # Dynamic path resolver & folder auto-creator
│   ├── ids.py                      # Deterministic ID & canonical key generator
│   └── ingestion/
│       ├── __init__.py
│       ├── discovery.py            # Manifest builder (Active + Withdrawn 3 sub-categories)
│       ├── downloader.py           # Worker-controlled two-phase raw downloader (HTML + PDF)
│       └── format_detector.py      # 4-state format classifier & tag presence inspector
│
├── logs/
│   └── ingestion.log               # Human-readable execution log
├── run_raw_ingestion.py            # Master CLI runner (Single, Slice, Full Modes)
└── requirements-ingest.txt         # Lightweight dependencies
```

---

## 3. Minimal Prerequisites (Lightweight & Fast Setup)

To guarantee zero setup failures, do **not** install heavy AI/ML packages (Torch, ChromaDB, Transformers) at this stage. Only install the essential network and parsing packages:

### `requirements-ingest.txt`
```text
requests>=2.31.0,<3.0.0
beautifulsoup4>=4.12.0,<5.0.0
python-dotenv>=1.0.0,<2.0.0
```

### Environment Initialization
```powershell
# 1. Create and activate virtual environment
python -m venv venv
.\venv\Scripts\Activate.ps1

# 2. Install minimal dependencies (< 15 MB)
pip install -r requirements-ingest.txt
```

---

## 4. Core Functional Modules Breakdown

```mermaid
flowchart TD
    subgraph Stage 1: Discovery & Cataloging
        A["RBI Portal (Active & Withdrawn)"] --> B["discovery.py"]
        B --> C["data/manifest/discovery_manifest.json"]
    end

    subgraph Stage 2: Concurrency & Checkpoint Evaluation
        C --> D["Worker Pool (ThreadPoolExecutor)"]
        D --> E["Check ingest_checkpoint.json"]
        E -- "Status == RAW_STORED" --> F["Skip (0 ms, 0 network)"]
        E -- "Pending / Failed" --> G["downloader.py"]
    end

    subgraph Stage 3: Two-Phase Download & Format Fingerprinting
        G --> H["format_detector.py"]
        H -- "HTML_PRESENT" --> I["Stream & Save raw/html/<doc_id>.html"]
        H -- "PDF_ONLY" --> J["Stream & Save raw/pdf/<doc_id>.pdf"]
        H -- "HTML_AND_PDF" --> K["Stream BOTH raw/html/<doc_id>.html AND raw/pdf/<doc_id>.pdf"]
        H -- "NOTHING_PRESENT" --> L["Log Unlinked/Empty Metadata Record"]
    end

    subgraph Stage 4: Telemetry & State Checkpointing
        I --> M["Calculate Human-Readable Sizes ('290 KB', '1.2 MB')"]
        J --> M
        K --> M
        L --> M
        M --> N["Write data/checkpoints/reports/<doc_id>.json"]
        N --> O["Atomic Update ingest_checkpoint.json"]
    end
```

---

### Module 1: Catalog Discovery & Manifest Builder (`src/ingestion/discovery.py`)
* **Responsibility**: Scrapes catalog listing pages across specified years and sub-categories without downloading document bodies.
* **Target Sources Strictly Limited To**:
  1. `NotificationUser.aspx` (Active circulars for current/specified year).
  2. `BS_CircularIndexDisplay.aspx?Year=YYYY` (Archive index for target years).
  3. `NotificationUserWithdrawnCircular.aspx` (Withdrawn circulars).
* **Withdrawn Sub-Category Tab Parsing**:
  Inspects the single HTML payload to extract the 3 department tables inside `<div id="example-one">`:
  * Tab 1: `sub_category = "RRA_2.0"`
  * Tab 2: `sub_category = "Department_of_Regulation"`
  * Tab 3: `sub_category = "Department_of_Supervision"`
  * Identifies whether each row contains an active `<a>` link or is plain text (flags `is_hyperlinked: true/false`).
* **Output**: Generates `data/manifest/discovery_manifest.json` containing the static queue of tasks.

---

### Module 2: Two-Phase Raw Downloader with Concurrency (`src/ingestion/downloader.py`)
* **Responsibility**: Fetches raw bytes (HTML and PDF) and streams them safely to disk.
* **Dual Format Preservation**:
  * If a circular contains both HTML text and an attached PDF, **both files are streamed to disk**.
  * No file format is discarded or prioritized in this phase.
* **Worker & Rate-Limit Management**:
  * Utilizes Python's `ThreadPoolExecutor` with a bounded worker pool (`max_workers = 2` to `3` default).
  * Enforces randomized jitter sleep ($1.0\text{s} - 2.0\text{s}$) per worker before requests to prevent rate-limiting or IP bans.
* **Two-Phase Atomic File Writes**:
  * Streams incoming bytes into a temporary file: `<doc_id>.html.tmp` or `<doc_id>.pdf.tmp`.
  * Verifies received payload size ($> 0$ bytes).
  * Atomically renames temporary file $\rightarrow$ permanent file (`<doc_id>.html`).
  * *Result:* Zero corrupted or partial files on disk if execution is interrupted mid-stream.

---

### Module 3: Format & Structural Classifier (`src/ingestion/format_detector.py`)
* **Responsibility**: Inspects HTTP response headers and raw page contents to classify the circular format.
* **4-State Format Classification**:
  1. `HTML_PRESENT`: Pure HTML circular with no attached PDF link.
  2. `HTML_AND_PDF`: HTML covering letter with an attached PDF notification/annexure link.
  3. `PDF_ONLY`: Direct PDF stream or URL ending in `.pdf`.
  4. `NOTHING_PRESENT`: Broken URL, HTTP error (404/500), or unlinked withdrawn plain-text row.
* **Lightweight Structural Inspection**:
  * Inspects raw HTML for presence of `<table>` tags (`has_tables: true/false`).
  * Inspects raw HTML for presence of `<img>` tags (`has_images: true/false`).
  *(Note: Actual image filtering, OCR, and table matrix extraction are performed in Stage 2 Preprocessing).*

---

### Module 4: Checkpointing & State Machine (`src/ingestion/checkpoint.py`)
* **Responsibility**: Maintains atomic state in `data/checkpoints/ingest_checkpoint.json`.
* **State Values**: `PENDING`, `IN_PROGRESS`, `RAW_STORED`, `UNLINKED_RECORD`, `FAILED`.
* **Instant Recovery**: When the runner starts, it checks if `status == "RAW_STORED"` and verifies that files exist on disk with $> 0$ bytes. If valid, the circular is skipped in 0 ms with 0 network calls.

---

## 5. Storage Metrics & Checkpoint Report Schema

For every circular processed, a telemetry JSON report is saved to `data/checkpoints/reports/<doc_id>.json`. Storage sizes are recorded in **both human-readable strings** (`"290 KB"`, `"1.2 MB"`) for quick review and raw byte integers for programmatic checks:

```json
{
  "document_id": "doc_rbi_circ_13738",
  "canonical_key": "circular:13738",
  "source_url": "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13738&Mode=0",
  "year": 2026,
  "category": "Notifications",
  "sub_category": null,
  "lifecycle_status": "active",
  "is_hyperlinked": true,
  
  "format_classification": "HTML_AND_PDF",
  "has_html": true,
  "has_pdf": true,

  "structural_inspection": {
    "has_tables": true,
    "has_images": true
  },
  
  "storage_metrics": {
    "raw_html_path": "data/raw/html/doc_rbi_circ_13738.html",
    "raw_html_size": "138.7 KB",
    "raw_html_bytes": 142050,
    "raw_pdf_path": "data/raw/pdf/doc_rbi_circ_13738.pdf",
    "raw_pdf_size": "1.76 MB",
    "raw_pdf_bytes": 1845200,
    "total_storage_size": "1.90 MB",
    "total_storage_bytes": 1987250
  },
  
  "telemetry": {
    "worker_id": "worker-01",
    "http_status": 200,
    "fetch_duration_seconds": 2.14,
    "duration_human": "2.14s",
    "downloaded_at": "2026-11-19T17:45:00Z",
    "retry_attempts": 0
  },
  
  "status": "RAW_STORED"
}
```

---

## 6. CLI Runner: 3 Execution Modes

The master runner script (`run_raw_ingestion.py`) provides 3 operational execution patterns via CLI arguments:

### Mode 1: Single Circular Mode (Verification & Debugging)
Downloads and logs exactly one circular so you can verify how raw files land on disk:
```powershell
python run_raw_ingestion.py --url "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13738&Mode=0"
```

### Mode 2: Controlled Slice Mode (Batch Testing)
Processes a small batch of circulars (e.g., test 10 or 25 circulars) to verify worker stability and checkpointing:
```powershell
python run_raw_ingestion.py --limit 10 --workers 2
```

### Mode 3: Full Temporal Universe Mode (Dynamic Years)
Discovers and ingests all active notifications for specified years plus all 3 Withdrawn circular sub-categories:
```powershell
# Last 2 years (2025 and 2026)
python run_raw_ingestion.py --all --years 2025,2026 --workers 3

# Custom range (2024 to 2026)
python run_raw_ingestion.py --all --years 2024,2025,2026 --workers 3
```

---

## 7. Execution Summary Report (End-of-Run Telemetry)

At the conclusion of any run, `run_raw_ingestion.py` outputs a structured summary report directly to stdout and `logs/ingestion.log`:

```text
==================== INGESTION RUN SUMMARY ====================
Total Circulars Discovered : 485
Already Stored (Skipped)   : 410 (0 network requests made)
Newly Downloaded           : 75
Failed / Retried           : 0

Format Distribution:
  - Both HTML & PDF Saved  : 52
  - PDF Only Saved         : 18
  - HTML Only Saved        : 5
  - Unlinked / Text Only   : 0

Total Disk Space Added     : 84.6 MB
Cumulative Corpus Size     : 642.1 MB
Total Run Duration         : 1m 42s
Checkpoint State           : 100% Synced (data/checkpoints/ingest_checkpoint.json)
===============================================================
```

---

## 8. Implementation Milestones & Verification Steps

| Milestone | Deliverables | Verification Command |
| :--- | :--- | :--- |
| **Milestone 1: Environment & Config** | Create `config/config.ini`, `.env.example`, `src/config.py`, and `src/ids.py`. Auto-generate storage directories (`data/raw/html/`, `data/raw/pdf/`, `data/manifest/`, `data/checkpoints/reports/`). | `python -c "import sys; sys.path.insert(0, 'src'); import config; print('Folders ready')"` |
| **Milestone 2: Discovery Manifest** | Build `discovery.py` to crawl listing tables for target years (`NotificationUser.aspx`) and Withdrawn circulars (`NotificationUserWithdrawnCircular.aspx` with 3 sub-categories). | `python src/ingestion/discovery.py --years 2025,2026 --dry-run` |
| **Milestone 3: Format Classifier** | Implement `format_detector.py` to classify URLs into the 4 states and flag table/image tag presence. | Test against sample HTML and PDF URLs. |
| **Milestone 4: Downloader with Checkpointing** | Implement `downloader.py` and `checkpoint.py` with multi-threading, randomized jitter, two-phase `.tmp` writes, human-readable storage formatting (`290 KB`), and dual-format saving. | Download 5 circulars; terminate mid-run (Ctrl+C); re-run and verify 0 ms resumption. |
| **Milestone 5: Master CLI Runner** | Implement `run_raw_ingestion.py` supporting `--url`, `--limit N`, `--all --years YYYY,YYYY`, and `--workers K` with end-of-run summary report. | Run `--limit 1` $\rightarrow$ inspect disk $\rightarrow$ run `--limit 10`. |
