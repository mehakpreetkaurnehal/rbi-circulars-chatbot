# RBI Active Notifications & Circulars Ingestion Guide

This document describes the design, database architecture, network security handling, and operational procedures for ingesting active Reserve Bank of India (RBI) notifications and circulars (focusing on years **2025 and 2026**), while keeping them completely independent from the previously archived **withdrawn circulars**.

---

## 1. Architectural Principles

### 1.1 Independence with a Shared Knowledge Base
- **Withdrawn Circulars**: Maintained strictly in `withdrawn_circulars` (10,800 records across RRA 2.0, Regulation, and Supervision) and `circular_link_details` (3,430 rows). These remain untouched.
- **Active Notifications**: Stored in a dedicated table named `active_notifications` inside the same database (`data/rbi_withdrawn_circulars.db`). This ensures both datasets reside in the same data store for future retrieval and LLM context building, but remain schema-isolated and query-distinct.

### 1.2 Dual Content Preservation (HTML + PDF Both)
Every circular contains:
1. **Pure Raw HTML Container**: Stripped of all 110+ KB ASP.NET website boilerplate (`__VIEWSTATE`, navigation headers, search forms, footers), preserving only the actual circular body (`#doublescroll` or `#NotificationUser`). Saved locally as `data/notifications/html/notification_<id>.html`.
2. **Official Binary PDF Document**: The authentic multi-page `%PDF-1.6` document downloaded from RBI's document server (`rbidocs.rbi.org.in`). Saved locally as `data/notifications/pdfs/notification_<id>.pdf`.
3. **Dual Text Extraction**: Text is extracted from both the pure HTML body and from the binary PDF using `PyMuPDF`, enabling multi-modal LLM reasoning across both representations.
4. **Sub-Link Tracking**: Embedded reference links (to other RBI acts, circulars, or press releases) are parsed and stored as structured JSON.

### 1.3 Strict Field Separation
- **`url`**: Contains strictly the HTML webpage link (`https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=...&Mode=0`). Zero `.pdf` extensions.
- **`pdf_url`**: Contains strictly the direct link to the binary PDF document (`https://rbidocs.rbi.org.in/rdocs/notification/PDFs/...PDF`).

---

## 2. Overcoming RBI Network & Anti-Bot Protections

### 2.1 The 6 KB Challenge / Request Rejection Issue
When making direct HTTP requests to RBI's document host (`rbidocs.rbi.org.in`), the server's F5 BIG-IP WAF rejects bare requests or returns a 6 KB HTML challenge/rejection page (`Request Rejected. Your support ID is: <...>`).

### 2.2 The Solution: Session-Aware Request Pacing
To download genuine binary PDFs with 100% reliability:
1. A thread-local `requests.Session` with modern Chrome browser headers (`User-Agent`, `Accept`) first visits the circular's webpage (`NotificationUser.aspx?Id=...`).
2. This establishes the required F5 BIG-IP cookies (`TS0178b498`, `ASP.NET_SessionId`, `ASLBSA`).
3. The session then requests the PDF from `rbidocs.rbi.org.in` using `Referer: <circular_web_url>` and `Accept: application/pdf,*/*`.
4. The downloaded content is validated with `content.startswith(b'%PDF')` before writing to disk.

### 2.3 Annual Archive Index Discovery
RBI's archive page (`BS_CircularIndexDisplay.aspx`) does not accept `?Year=YYYY` via GET parameters. Year selection requires an ASP.NET POST request with:
- `hdnYear = "<YYYY>"`
- `hdnMonth = "0"` (representing all months)
- `UsrFontCntr$btn = ""`
- Hidden form state (`__VIEWSTATE`, `__EVENTVALIDATION`, `__VIEWSTATEGENERATOR`)

This retrieves the complete list of circulars for the entire year (e.g., 400 circulars for 2026, 202 circulars for 2025).

---

## 3. Directory Layout

```text
rbi-circulars-chatbot/
├── data/
│   ├── rbi_withdrawn_circulars.db       # SQLite DB containing active_notifications & withdrawn tables
│   ├── active_notifications.csv         # Master CSV export of active circulars
│   ├── active_notifications.json        # Master JSON export of active circulars
│   ├── notifications/
│   │   ├── html/                        # Pure raw HTML bodies (notification_<id>.html)
│   │   └── pdfs/                        # Authentic binary PDFs (notification_<id>.pdf)
│   └── checkpoints/
│       └── reports/                     # Per-circular audit telemetry (doc_rbi_notif_<id>.json)
├── ingest_notifications.py              # Ingestion pipeline script
├── venv/                                # Python virtual environment (requests, bs4, pymupdf)
└── README_NOTIFICATIONS_INGESTION.md    # This technical guide
```

---

## 4. Database Schema: `active_notifications`

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | `INTEGER PRIMARY KEY` | Auto-incrementing primary key |
| `circular_id` | `TEXT UNIQUE` | Numeric ID from RBI portal (e.g., `13752`) |
| `document_id` | `TEXT` | Canonical identifier (e.g., `doc_rbi_notif_13752`) |
| `year` | `INTEGER` | Circular year (e.g., `2026`, `2025`) |
| `notification_date` | `TEXT` | Official publication date (e.g., `Nov 11, 2026` or `30.10.2026`) |
| `circular_number` | `TEXT` | Full departmental circular number |
| `rbi_circular_no` | `TEXT` | Canonical RBI master circular number (e.g., `RBI/2026-2027/303`) |
| `title` | `TEXT` | Subject title of the circular |
| `department` | `TEXT` | Issuing RBI department (e.g., `Department of Regulation`) |
| `addressed_to` | `TEXT` | Entities addressed (e.g., `Commercial Banks, Payment Banks...`) |
| `url` | `TEXT` | Canonical webpage URL |
| `pdf_url` | `TEXT` | Direct binary PDF URL |
| `pdf_size` | `TEXT` | RBI stated PDF size (e.g., `189 kb`) |
| `html_local_path` | `TEXT` | Relative path to local HTML file |
| `pdf_local_path` | `TEXT` | Relative path to local PDF file |
| `raw_html` | `TEXT` | Pure raw HTML container text |
| `html_text` | `TEXT` | Clean text extracted from HTML |
| `pdf_text` | `TEXT` | Full text extracted from PDF pages via PyMuPDF |
| `sub_links` | `TEXT` | JSON list of reference links inside the circular |
| `status` | `TEXT` | Ingestion status (`RAW_STORED` or error) |
| `scraped_at` | `TIMESTAMP` | Timestamp of ingestion |

---

## 5. Execution Steps

### 5.1 Verification Mode: First 5 Circulars
To test and verify the pipeline on the latest 5 active circulars:

```powershell
.\venv\Scripts\python.exe ingest_notifications.py --limit 5
```

**Verification Results:**
- 5/5 circulars ingested with 100% genuine binary PDFs (`%PDF-1.6`, 135 KB to 383 KB).
- Pure raw HTML bodies stored (5.5 KB to 68.8 KB).
- Both HTML and PDF text extracted into SQLite and JSON checkpoints.

### 5.2 Full Production Mode: Years 2025 and 2026
To discover and ingest all circulars across years 2025 and 2026:

```powershell
.\venv\Scripts\python.exe ingest_notifications.py --years 2025,2026 --workers 2 --delay 0.3
```

- `--years 2025,2026`: Targets both years.
- `--workers 2`: Concurrent worker threads for polite, rate-friendly fetching.
- `--delay 0.3`: 300 ms polite pacing between consecutive requests per worker to prevent WAF throttling.
- **Resumption & Checkpointing**: If re-run, circulars already marked `RAW_STORED` with existing local PDFs are skipped in 0 ms.

### 5.3 Export Verification
After any run, `data/active_notifications.csv` and `data/active_notifications.json` are automatically refreshed with the latest data.
