"""
========================================================================================
RBI ACTIVE NOTIFICATIONS - RAW INGESTION & DUAL ARCHIVER (HTML + PDF)
File: ingest_notifications.py
========================================================================================

PURPOSE:
--------
This script ingests active RBI circulars / notifications from the RBI portal:
  - Latest notifications: https://www.rbi.org.in/Scripts/NotificationUser.aspx
  - Archive index by year: https://www.rbi.org.in/scripts/BS_CircularIndexDisplay.aspx?Year=YYYY

KEY PRINCIPLES & SEPARATION:
----------------------------
1. Dedicated Database Table:
   Stores notifications in 'active_notifications' (completely separate from 'withdrawn_circulars').
2. Dual Content Preservation (HTML + PDF Both):
   - Pure raw HTML circular container (no website boilerplate) saved to 'data/notifications/html/'.
   - Official binary PDF document downloaded to 'data/notifications/pdfs/' using session cookies & referer.
   - Full text extracted from both HTML and PDF pages (via PyMuPDF).
   - Any embedded reference sub-links parsed and stored in JSON format.
3. Strict Field Separation:
   - 'url'     : Strictly HTML notification webpage URL.
   - 'pdf_url' : Strictly official PDF download link.

OUTPUTS:
--------
  - data/notifications/html/notification_<id>.html : Pure raw HTML circular container.
  - data/notifications/pdfs/notification_<id>.pdf   : Official binary PDF document.
  - data/active_notifications.csv                  : Master CSV export of active notifications.
  - data/active_notifications.json                 : Master JSON export of active notifications.
  - data/rbi_withdrawn_circulars.db                : Dedicated table 'active_notifications'.
  - data/checkpoints/reports/<doc_id>.json         : Per-circular telemetry & audit reports.

USAGE:
------
    # Ingest first 5 circulars (Test Mode)
    python ingest_notifications.py --limit 5

    # Ingest all circulars for years 2025 and 2026
    python ingest_notifications.py --years 2025,2026 --workers 2
========================================================================================
"""

import os
import re
import csv
import json
import sqlite3
import time
import argparse
from urllib.parse import urljoin, parse_qs, urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from bs4 import BeautifulSoup
import pymupdf

DB_PATH = "data/rbi_withdrawn_circulars.db"
HTML_DIR = "data/notifications/html"
PDF_DIR = "data/notifications/pdfs"
REPORTS_DIR = "data/checkpoints/reports"
CSV_PATH = "data/active_notifications.csv"
JSON_PATH = "data/active_notifications.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

def init_db(conn):
    """Initializes the dedicated active_notifications table."""
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS active_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            circular_id TEXT UNIQUE,
            document_id TEXT,
            year INTEGER,
            notification_date TEXT,
            circular_number TEXT,
            rbi_circular_no TEXT,
            title TEXT,
            addressed_to TEXT,
            url TEXT,
            pdf_url TEXT,
            pdf_size TEXT,
            html_local_path TEXT,
            pdf_local_path TEXT,
            raw_html TEXT,
            html_text TEXT,
            pdf_text TEXT,
            sub_links TEXT,
            status TEXT,
            scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_an_circ_id ON active_notifications(circular_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_an_year ON active_notifications(year)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_an_url ON active_notifications(url)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_an_pdf ON active_notifications(pdf_url)")
    conn.commit()

def discover_latest_notifications(limit=None):
    """Scrapes the latest notifications from NotificationUser.aspx."""
    url = "https://www.rbi.org.in/Scripts/NotificationUser.aspx"
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.content, "html.parser")
    
    t = soup.find("table", class_="tablebg") or soup.find("table")
    if not t:
        return []
        
    items = []
    current_date = ""
    for r in t.find_all("tr"):
        tds = r.find_all("td")
        if len(tds) == 1 and any(m in tds[0].text for m in ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]):
            current_date = tds[0].get_text(strip=True)
        elif len(tds) >= 1:
            a_tag = r.find("a")
            if a_tag:
                title = a_tag.get_text(" ", strip=True)
                href = urljoin(url, a_tag.get("href"))
                size_tag = tds[-1] if len(tds) > 1 else None
                size = size_tag.get_text(strip=True) if size_tag else ""
                
                m_yr = re.search(r'\b(20\d\d)\b', current_date)
                year = int(m_yr.group(1)) if m_yr else 2026
                
                qs = parse_qs(urlparse(href).query)
                circ_id = qs.get("Id", [""])[0] or qs.get("id", [""])[0]
                
                if circ_id:
                    items.append({
                        "circular_id": circ_id,
                        "document_id": f"doc_rbi_notif_{circ_id}",
                        "year": year,
                        "date": current_date,
                        "title": title,
                        "url": href,
                        "stated_size": size
                    })
                    if limit and len(items) >= limit:
                        break
    return items

def discover_year_notifications(year: int):
    """Scrapes circular indices for a specific year from BS_CircularIndexDisplay.aspx."""
    url = f"https://www.rbi.org.in/scripts/BS_CircularIndexDisplay.aspx?Year={year}"
    resp = requests.get(url, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.content, "html.parser")
    
    content_div = soup.find("div", id="wrapper") or soup.find("div", id="annual") or soup.find("div", class_="content_area") or soup
    
    items = []
    seen_ids = set()
    for a in content_div.find_all("a"):
        href = a.get("href", "")
        if "Id=" in href:
            qs = parse_qs(urlparse(href).query)
            circ_id = qs.get("Id", [""])[0] or qs.get("id", [""])[0]
            if circ_id and circ_id not in seen_ids:
                seen_ids.add(circ_id)
                canon_url = f"https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id={circ_id}&Mode=0"
                circ_num_text = a.get_text(" ", strip=True)
                items.append({
                    "circular_id": circ_id,
                    "document_id": f"doc_rbi_notif_{circ_id}",
                    "year": year,
                    "date": "",
                    "title": "",
                    "circular_number": circ_num_text,
                    "url": canon_url,
                    "stated_size": ""
                })
    return items

def extract_single_notification(item: dict, session: requests.Session, delay: float = 0.3) -> dict:
    """Downloads pure raw HTML, official PDF, and extracts text from both."""
    if delay > 0:
        time.sleep(delay)
        
    circ_id = item["circular_id"]
    doc_id = item.get("document_id", f"doc_rbi_notif_{circ_id}")
    web_url = item["url"]
    html_local_path = os.path.join(HTML_DIR, f"notification_{circ_id}.html").replace("\\", "/")
    pdf_local_path = os.path.join(PDF_DIR, f"notification_{circ_id}.pdf").replace("\\", "/")
    t0 = time.time()
    
    try:
        session.headers["Referer"] = "https://rbi.org.in/"
        resp = session.get(web_url, headers=HEADERS, timeout=25)
        if resp.status_code != 200:
            return {
                "circular_id": circ_id, "document_id": doc_id, "year": item.get("year", 2026),
                "date": item.get("date", ""), "circular_number": "", "rbi_circular_no": "",
                "title": item.get("title", ""), "addressed_to": "", "url": web_url, "pdf_url": "",
                "pdf_size": "", "html_local_path": "", "pdf_local_path": "", "raw_html": "",
                "html_text": "", "pdf_text": "", "sub_links": "[]", "status": f"HTTP_{resp.status_code}"
            }
            
        soup = BeautifulSoup(resp.content, "html.parser")
        
        # 1. Extract official PDF URL & file size
        pdf_url = ""
        pdf_size = ""
        for a in soup.find_all("a"):
            h = a.get("href", "")
            if ".pdf" in h.lower() and ("notification/pdfs" in h.lower() or "rdocs/notification" in h.lower()):
                if "utkarsh" not in h.lower() and "accessibility" not in h.lower():
                    pdf_url = urljoin(web_url, h)
                    parent_text = a.parent.get_text() if a.parent else ""
                    m_size = re.search(r'\(\s*(\d+\s*[kmb]+)\s*\)', parent_text, re.IGNORECASE)
                    if m_size:
                        pdf_size = m_size.group(1).strip()
                    break
        if not pdf_url:
            for a in soup.find_all("a"):
                h = a.get("href", "")
                if ".pdf" in h.lower() and "rdocs" in h.lower() and "utkarsh" not in h.lower() and "accessibility" not in h.lower():
                    pdf_url = urljoin(web_url, h)
                    break
                    
        # 2. Extract strictly pure raw HTML container
        container = soup.find("div", id="doublescroll") or soup.find("div", id="NotificationUser") or soup.find("div", id="pnlDetails") or soup.find("table", class_="tablebg")
        if not container:
            container = soup.find("body")
            
        if container:
            for s in container.find_all("script"):
                s.decompose()
        raw_inner_html = str(container) if container else ""
        
        # Save pure raw HTML to disk (No website boilerplate)
        with open(html_local_path, "w", encoding="utf-8") as f:
            f.write(raw_inner_html)
            
        # 3. Extract internal reference sub-links
        sub_links = []
        if container:
            for a in container.find_all("a"):
                h = a.get("href", "").strip()
                t = a.get_text(" ", strip=True)
                if h and not h.startswith("#") and ".pdf" not in h.lower():
                    sub_links.append({"text": t, "url": urljoin(web_url, h)})
                    
        # 4. Extract structured text from HTML
        full_text = container.get_text("\n", strip=True) if container else ""
        lines = [l.strip() for l in full_text.splitlines() if l.strip()]
        
        rbi_circular_no = ""
        for l in lines[:20]:
            m = re.search(r'RBI(?:/[A-Z0-9_-]+)?/\d{4}-\d{2,4}/\d+', l, re.IGNORECASE)
            if m:
                rbi_circular_no = m.group(0).strip()
                break
                
        circ_number = item.get("circular_number", "")
        if not circ_number:
            for l in lines[:20]:
                if any(k in l for k in ["DoR.", "DOR.", "DoS.", "DOS.", "DPSS", "CO.DPSS", "FEMA", "FIDD", "FMRD", "A.P."]):
                    circ_number = l
                    break
                    
        notification_date = item.get("date", "")
        date_pattern = re.compile(r'(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}')
        for l in lines[:20]:
            m = date_pattern.search(l)
            if m:
                notification_date = m.group(0).strip()
                break
                
        addressed_to = ""
        for idx, l in enumerate(lines[:30]):
            if l.lower().startswith("to,") or "all scheduled commercial banks" in l.lower() or "all commercial banks" in l.lower() or "the chairpersons" in l.lower():
                addressed_to = l
                if idx + 1 < len(lines) and not any(k in lines[idx+1].lower() for k in ["madam", "dear sir", "subject"]):
                    addressed_to += "; " + lines[idx+1]
                break
                
        title = item.get("title", "")
        if not title:
            for l in lines[:15]:
                if l not in [rbi_circular_no, circ_number, notification_date] and not l.startswith("(") and len(l) > 15:
                    if not any(k in l.lower() for k in ["all scheduled", "all banks", "madam / dear sir"]):
                        title = l
                        break

        # 5. Download official PDF document and extract text using session & Referer
        pdf_text = ""
        saved_pdf_path = ""
        if pdf_url:
            try:
                session.headers["Referer"] = web_url
                session.headers["Accept"] = "application/pdf,*/*"
                pdf_resp = session.get(pdf_url, timeout=30)
                if pdf_resp.status_code == 200 and pdf_resp.content.startswith(b'%PDF'):
                    with open(pdf_local_path, "wb") as pf:
                        pf.write(pdf_resp.content)
                    saved_pdf_path = pdf_local_path
                    
                    doc = pymupdf.open(pdf_local_path)
                    pdf_text = "\n".join([p.get_text() for p in doc]).strip()
            except Exception as pe:
                print(f"Warning: could not download PDF for circular {circ_id}: {pe}")

        # 6. Save telemetry checkpoint report
        fetch_duration = round(time.time() - t0, 2)
        report_data = {
            "document_id": doc_id,
            "circular_id": circ_id,
            "source_url": web_url,
            "year": item.get("year", 2026),
            "category": "Notifications",
            "lifecycle_status": "active",
            "format_classification": "HTML_AND_PDF" if (raw_inner_html and saved_pdf_path) else ("PDF_ONLY" if saved_pdf_path else "HTML_PRESENT"),
            "has_html": bool(raw_inner_html),
            "has_pdf": bool(saved_pdf_path),
            "sub_links": sub_links,
            "storage_metrics": {
                "raw_html_path": html_local_path,
                "raw_html_bytes": len(raw_inner_html.encode('utf-8')),
                "raw_pdf_path": saved_pdf_path,
                "raw_pdf_bytes": os.path.getsize(saved_pdf_path) if saved_pdf_path else 0
            },
            "telemetry": {
                "http_status": 200,
                "fetch_duration_seconds": fetch_duration,
                "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            },
            "status": "RAW_STORED"
        }
        os.makedirs(REPORTS_DIR, exist_ok=True)
        report_file = os.path.join(REPORTS_DIR, f"{doc_id}.json")
        with open(report_file, "w", encoding="utf-8") as rf:
            json.dump(report_data, rf, indent=2, ensure_ascii=False)

        return {
            "circular_id": circ_id,
            "document_id": doc_id,
            "year": item.get("year", 2026),
            "date": notification_date,
            "circular_number": circ_number,
            "rbi_circular_no": rbi_circular_no,
            "title": title,
            "addressed_to": addressed_to,
            "url": web_url,
            "pdf_url": pdf_url,
            "pdf_size": pdf_size,
            "html_local_path": html_local_path,
            "pdf_local_path": saved_pdf_path,
            "raw_html": raw_inner_html,
            "html_text": "\n".join(lines),
            "pdf_text": pdf_text,
            "sub_links": json.dumps(sub_links, ensure_ascii=False),
            "status": "RAW_STORED"
        }
    except Exception as e:
        return {
            "circular_id": circ_id, "document_id": doc_id, "year": item.get("year", 2026),
            "date": item.get("date", ""), "circular_number": "", "rbi_circular_no": "",
            "title": item.get("title", ""), "addressed_to": "", "url": web_url, "pdf_url": "",
            "pdf_size": "", "html_local_path": "", "pdf_local_path": "", "raw_html": "",
            "html_text": "", "pdf_text": "", "sub_links": "[]", "status": f"ERROR: {e}"
        }

def save_manifest_and_exports(conn):
    """Exports active_notifications to CSV and JSON."""
    cur = conn.cursor()
    cur.execute("""
        SELECT 
            circular_id, document_id, year, notification_date, circular_number, rbi_circular_no,
            title, addressed_to, url, pdf_url, pdf_size, html_local_path, pdf_local_path, status
        FROM active_notifications
    """)
    cols = [
        "circular_id", "document_id", "year", "notification_date", "circular_number", "rbi_circular_no",
        "title", "addressed_to", "url", "pdf_url", "pdf_size", "html_local_path", "pdf_local_path", "status"
    ]
    rows = cur.fetchall()
    dict_rows = [dict(zip(cols, r)) for r in rows]
    
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=cols)
        writer.writeheader()
        writer.writerows(dict_rows)
        
    with open(JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(dict_rows, f, indent=2, ensure_ascii=False)
        
    print(f"Exported {len(dict_rows)} active notifications to {CSV_PATH} and {JSON_PATH}.")

def run_pipeline(limit=5, years=None, max_workers=2, delay=0.4):
    """Main execution pipeline."""
    os.makedirs(HTML_DIR, exist_ok=True)
    os.makedirs(PDF_DIR, exist_ok=True)
    os.makedirs(REPORTS_DIR, exist_ok=True)
    
    conn = sqlite3.connect(DB_PATH)
    init_db(conn)
    cur = conn.cursor()
    
    discovered = []
    if years:
        year_list = [int(y.strip()) for y in years.split(",") if y.strip().isdigit()]
        for y in sorted(year_list, reverse=True):
            print(f"Discovering notifications for Year {y} ...")
            discovered.extend(discover_year_notifications(y))
    else:
        print("Discovering latest notifications from NotificationUser.aspx ...")
        discovered = discover_latest_notifications(limit=limit)
        
    if limit:
        discovered = discovered[:limit]
        
    print(f"Total discovered notifications to process: {len(discovered)}")
    if not discovered:
        print("No notifications found.")
        conn.close()
        return
        
    cur.execute("SELECT circular_id FROM active_notifications WHERE status = 'RAW_STORED' AND pdf_local_path != ''")
    already_stored = set(r[0] for r in cur.fetchall())
    to_process = [d for d in discovered if d["circular_id"] not in already_stored]
    print(f"Already fully stored with genuine PDF: {len(already_stored)}. Remaining to ingest: {len(to_process)}")
    
    if not to_process:
        print("All target circulars already stored properly!")
        save_manifest_and_exports(conn)
        conn.close()
        return
        
    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=max_workers, pool_maxsize=max_workers, max_retries=2)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    
    insert_sql = """
        INSERT OR REPLACE INTO active_notifications
        (circular_id, document_id, year, notification_date, circular_number, rbi_circular_no, title, addressed_to, url, pdf_url, pdf_size, html_local_path, pdf_local_path, raw_html, html_text, pdf_text, sub_links, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    
    completed = 0
    start_time = time.time()
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(extract_single_notification, item, session, delay): item for item in to_process}
        
        for future in as_completed(futures):
            res = future.result()
            cur.execute(insert_sql, (
                res["circular_id"], res["document_id"], res["year"], res["date"], res["circular_number"],
                res["rbi_circular_no"], res["title"], res["addressed_to"], res["url"],
                res["pdf_url"], res["pdf_size"], res["html_local_path"], res["pdf_local_path"],
                res["raw_html"], res["html_text"], res["pdf_text"], res["sub_links"], res["status"]
            ))
            conn.commit()
            completed += 1
            print(f"Ingested [{completed}/{len(to_process)}]: ID {res['circular_id']} | {res['title'][:50]} | PDF: {bool(res['pdf_local_path'])}")

    save_manifest_and_exports(conn)
    conn.close()
    print(f"\nFinished ingesting {completed} notifications in {time.time() - start_time:.1f}s.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingest active RBI circulars/notifications.")
    parser.add_argument("--limit", type=int, default=5, help="Number of circulars to process (default 5)")
    parser.add_argument("--years", type=str, default=None, help="Comma-separated years e.g. 2025,2026")
    parser.add_argument("--workers", type=int, default=2, help="Number of concurrent workers (default 2)")
    parser.add_argument("--delay", type=float, default=0.4, help="Polite delay between requests (default 0.4s)")
    
    args = parser.parse_args()
    run_pipeline(limit=args.limit, years=args.years, max_workers=args.workers, delay=args.delay)
