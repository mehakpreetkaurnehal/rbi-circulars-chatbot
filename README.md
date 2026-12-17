# RBI Circulars & Notifications Data Ingestion System

> **New here? Start with [`SETUP_GUIDE.md`](SETUP_GUIDE.md).** It is a single,
> end-to-end, beginner-friendly guide covering Python/Docker setup, the full
> chunk → embed → PostgreSQL/pgvector pipeline, every file and stage, all
> commands, how to inspect the stored data, and troubleshooting.

A modular, fault-tolerant Python data ingestion pipeline that archives and processes official **Reserve Bank of India (RBI)** regulatory circulars into an AI-ready knowledge base.

It handles both:
1. **Active Notifications (2025–2026)**: Live and recent circulars with dual-format preservation (authentic binary PDFs and pure raw HTML).
2. **Withdrawn Circulars (Historical Archive)**: 10,800 historical circulars withdrawn across RRA 2.0, Department of Regulation, and Department of Supervision.

---

## 1. Quick Start: Beginner-Friendly Setup

Even if you are completely new to Python or terminal commands, follow these simple steps to set up the project on your computer.

### Step 1: Open PowerShell or Terminal
Open your terminal (on Windows, press `Win + X` and select **Windows PowerShell** or open the integrated terminal in **VS Code** by pressing `` Ctrl + ` ``).

Navigate to the project folder:
```powershell
cd D:\rbi-circulars-chatbot
```

### Step 2: Create a Virtual Environment
A virtual environment keeps all the project packages isolated from your system Python. Run:
```powershell
python -m venv venv
```

### Step 3: Activate the Virtual Environment
- **On Windows (PowerShell)**:
  ```powershell
  .\venv\Scripts\Activate.ps1
  ```
  *(If you see an execution policy error on PowerShell, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` and then run the command again).*

- **On macOS / Linux**:
  ```bash
  source venv/bin/activate
  ```

Once activated, you will see `(venv)` at the beginning of your terminal line.

### Step 4: Install Dependencies
Install all required libraries with a single command:
```powershell
pip install -r requirements.txt
```
> [!NOTE]
> The dependencies are lightweight:
> - `requests` (for web communication)
> - `beautifulsoup4` (for HTML parsing)
> - `pymupdf` (for extracting text from PDF files)

---

## 2. Project Directory Layout

```text
rbi-circulars-chatbot/
│
├── README.md                           # Master project guide (this file)
├── README_NOTIFICATIONS_INGESTION.md   # Detailed technical manual for active notifications
├── IMPLEMENTATION_PLAN_RAW_INGESTION.md# System architecture specification
├── requirements.txt                    # Python library requirements
│
├── ingest_notifications.py             # Pipeline script for Active Circulars (2025–2026)
├── extract_withdrawn_circulars.py      # Scraper for Withdrawn Circulars (10,800 records)
├── download_all_contents.py            # Downloader for Withdrawn Circular HTML contents
├── scrape_circular_details.py          # Link & format classifier for Withdrawn Circulars
│
└── data/                               # Central data repository
    ├── rbi_withdrawn_circulars.db      # Master SQLite database (~201 MB)
    │
    ├── active_notifications.csv        # Master CSV export of 2025–2026 circulars (605 records)
    ├── active_notifications.json       # Master JSON export of 2025–2026 circulars
    │
    ├── all_withdrawn_circulars.csv     # Master CSV of 10,800 withdrawn circulars
    ├── all_withdrawn_circulars.json    # Master JSON of 10,800 withdrawn circulars
    │
    ├── notifications/
    │   ├── pdfs/                       # 605 authentic binary PDFs (notification_<id>.pdf)
    │   └── html/                       # 605 pure HTML bodies (notification_<id>.html)
    │
    ├── html/                           # 3,231 raw HTML files for withdrawn circulars
    │
    └── checkpoints/
        └── reports/                    # 605 per-circular audit reports (JSON format)
```

---

## 3. How the Ingestion Works

### Dual Content Preservation (HTML + PDF Both)
For every circular, the system stores:
1. **Pure Raw HTML**: Stripped of all 110+ KB ASP.NET website boilerplate (navigation bars, search boxes, ViewState), keeping strictly the circular text and tables.
2. **Official Binary PDF Document**: Genuine multi-page `%PDF-1.6` files downloaded directly from RBI's document host (`rbidocs.rbi.org.in`).
3. **Dual Text Extraction**: Text extracted from both HTML and PDF (via PyMuPDF) is indexed into SQLite for search.

### Overcoming RBI WAF / Anti-Bot Security
RBI's PDF server blocks direct automated downloads with a 6 KB security challenge page. The pipeline solves this by:
1. Visiting the circular's webpage first to obtain official session cookies (`TS0178b498`, `ASP.NET_SessionId`, `ASLBSA`).
2. Requesting the PDF in the same session with `Referer: <circular_web_url>` and `Accept: application/pdf,*/*`.
3. Verifying the first bytes start with `%PDF` before saving to disk.

---

## 4. How to Run the Pipeline

### Running Active Notifications Ingestion (`ingest_notifications.py`)

- **Test Run (First 5 circulars)**:
  ```powershell
  .\venv\Scripts\python.exe ingest_notifications.py --limit 5
  ```

- **Full Run for Years 2025 and 2026**:
  ```powershell
  .\venv\Scripts\python.exe ingest_notifications.py --years 2025,2026 --workers 2 --delay 0.3
  ```

> [!TIP]
> The script includes atomic checkpointing. If re-run, any circular that is already downloaded and saved on disk will be skipped in 0 milliseconds without re-fetching from the web.

---

## 5. Database Schema: `data/rbi_withdrawn_circulars.db`

The database cleanly isolates the datasets across different tables:

### Table 1: `active_notifications` (Active 2025–2026 Circulars)
- `circular_id`: Unique numeric ID from RBI (e.g., `13752`).
- `year`: Year of issue (`2025` or `2026`).
- `notification_date`: Publication date (e.g., `Nov 11, 2026`).
- `circular_number`: Departmental circular number.
- `rbi_circular_no`: Official RBI reference code (e.g., `RBI/2026-2027/303`).
- `title`: Subject title.
- `department`: Issuing department (e.g., `Department of Regulation`).
- `addressed_to`: Addressed entities (e.g., `Commercial Banks, Payment Banks...`).
- `url`: Strictly official webpage URL (no `.pdf`).
- `pdf_url`: Strictly direct PDF download link.
- `pdf_size`: RBI stated file size.
- `html_local_path`: Local disk path to saved HTML file.
- `pdf_local_path`: Local disk path to saved PDF file.
- `html_text`: Clean text extracted from HTML.
- `pdf_text`: Clean text extracted from PDF pages via PyMuPDF.
- `sub_links`: JSON list of reference links found inside the circular.
- `status`: Ingestion status (`RAW_STORED`).

### Table 2: `withdrawn_circulars` (Historical Withdrawn Corpus)
- `sub_category`: Regulatory division (`RRA_2.0`, `Department_of_Regulation`, `Department_of_Supervision`).
- `circular_number`: Circular reference number.
- `circular_date`: Date issued.
- `circular_title`: Title / Subject.
- `url`: Source webpage link.
- `pdf_url`: PDF link if available.
- `is_hyperlinked`: Whether the entry contains an active link.

---

## 6. How to View and Check the Stored Data

1. **In Excel / Spreadsheets**:
   - Open [`data/active_notifications.csv`](file:///d:/rbi-circulars-chatbot/data/active_notifications.csv) directly in Microsoft Excel for easy sorting and searching.
   - Open [`data/all_withdrawn_circulars.csv`](file:///d:/rbi-circulars-chatbot/data/all_withdrawn_circulars.csv) for withdrawn circulars.

2. **In PDF / Web Viewers**:
   - Open any PDF in [`data/notifications/pdfs/`](file:///d:/rbi-circulars-chatbot/data/notifications/pdfs/) with Adobe Acrobat, Chrome, or Edge.
   - Open any HTML file in [`data/notifications/html/`](file:///d:/rbi-circulars-chatbot/data/notifications/html/) in any web browser.

3. **In SQLite Database**:
   - Because the database is ~201 MB, open it with **DB Browser for SQLite** (free, open-source tool with no file-size restrictions).
   - Alternatively, inspect it in the terminal with Python:
     ```powershell
     .\venv\Scripts\python.exe -c "import sqlite3; c = sqlite3.connect('data/rbi_withdrawn_circulars.db'); print('Active rows:', c.execute('SELECT count(1) FROM active_notifications').fetchone()[0])"
     ```
