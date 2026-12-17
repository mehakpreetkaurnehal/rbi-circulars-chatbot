"""
========================================================================================
RBI WITHDRAWN CIRCULARS - PURE RAW CONTENT & DUAL ARCHIVER (HTML + PDF)
File: download_all_contents.py
========================================================================================

PURPOSE:
--------
This script archives the exact, pure circular contents for every withdrawn circular:
  1. Pure Raw HTML Content:
     Saves strictly the raw inner HTML container of the circular itself (tables, text,
     formatting, and internal reference sub-links) into 'data/html/circular_<id>.html'.
     All website boilerplate (ASP.NET ViewState, forms, scripts, site navigation,
     search bars, headers, footers, and templates) is completely stripped out.
  2. Official PDF Content:
     Downloads the official PDF document into 'data/pdfs/' and extracts its full text
     transcript (both English & Hindi) using PyMuPDF into the database.
  3. Dual Content Side-by-Side:
     When both an HTML webpage and a PDF document exist, this script captures BOTH:
     - 'raw_html'  : Pure inner circular HTML markup
     - 'html_text' : Text transcript extracted from the HTML circular
     - 'pdf_url'   : Official PDF download link
     - 'pdf_text'  : Full text transcript extracted directly from the PDF pages
     - 'sub_links' : JSON list of any reference circular links inside the text

STRICT FIELD SEPARATION:
------------------------
- 'url'     : STRICTLY contains HTML webpage URLs (e.g. NotificationUser.aspx?Id=...).
              Zero '.pdf' links.
- 'pdf_url' : STRICTLY contains official PDF links (https://rbidocs.rbi.org.in/.../*.pdf).

OUTPUTS:
--------
  - data/html/circular_<id>.html : Pure raw HTML markup of each circular.
  - data/pdfs/*.pdf              : Downloaded circular PDF files.
  - data/rbi_withdrawn_circulars.db : SQLite table 'circular_link_details' with raw_html,
                                     html_text, pdf_text, and sub_links.
  - data/circular_link_details.csv : Summary table of all circular links and contents.
  - data/all_withdrawn_circulars.csv & .json : Master datasets updated with all content paths.

USAGE:
------
    # Archive pure raw HTML and extract PDF links
    python download_all_contents.py

    # Archive pure raw HTML and download actual PDF files locally
    python download_all_contents.py --save-pdf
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
HTML_DIR = "data/html"
PDF_DIR = "data/pdfs"
JSONL_PATH = "data/circular_link_details.jsonl"
CSV_PATH = "data/circular_link_details.csv"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

def is_pdf_url(link: str) -> bool:
    if not link:
        return False
    return '.pdf' in link.lower()

def init_db(conn):
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS circular_link_details (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT,
            circular_id TEXT,
            html_local_path TEXT,
            pdf_url TEXT,
            pdf_size TEXT,
            pdf_local_path TEXT,
            rbi_circular_no TEXT,
            departmental_no TEXT,
            title TEXT,
            notification_date TEXT,
            addressed_to TEXT,
            withdrawn_note TEXT,
            html_text TEXT,
            pdf_text TEXT,
            raw_html TEXT,
            sub_links TEXT,
            status INTEGER,
            scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cld_url ON circular_link_details(url)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cld_pdf ON circular_link_details(pdf_url)")
    
    # Check if new columns exist, add if missing
    cur.execute("PRAGMA table_info(circular_link_details)")
    existing_cols = [r[1] for r in cur.fetchall()]
    for col in ["html_text", "pdf_text", "sub_links"]:
        if col not in existing_cols:
            cur.execute(f"ALTER TABLE circular_link_details ADD COLUMN {col} TEXT")
            
    cur.execute("DROP VIEW IF EXISTS v_circular_full_details")
    cur.execute("""
        CREATE VIEW v_circular_full_details AS
        SELECT 
            w.id,
            w.section,
            w.section_key,
            w.sr_no,
            w.circular_number,
            w.circular_number_url,
            w.subject,
            w.subject_url,
            w.department,
            w.date,
            w.url AS web_url,
            COALESCE(NULLIF(d.pdf_url, ''), w.pdf_url) AS pdf_url,
            d.pdf_size,
            d.pdf_local_path,
            d.html_local_path,
            d.rbi_circular_no,
            d.notification_date,
            d.addressed_to,
            d.withdrawn_note,
            d.html_text,
            d.pdf_text,
            d.sub_links
        FROM withdrawn_circulars w
        LEFT JOIN circular_link_details d ON 
            (w.url != '' AND w.url = d.url) OR 
            (w.pdf_url != '' AND w.pdf_url = d.pdf_url)
    """)
    conn.commit()

def get_circular_id(url: str, pdf_url: str = "") -> str:
    target = url or pdf_url
    parsed = urlparse(target)
    qs = parse_qs(parsed.query)
    if "Id" in qs:
        return qs["Id"][0]
    if "id" in qs:
        return qs["id"][0]
    base = os.path.basename(parsed.path)
    clean = re.sub(r'[^a-zA-Z0-9_-]', '_', base)
    return clean or "doc"

def extract_pdf_text_from_bytes(pdf_bytes: bytes) -> str:
    """Extracts text from binary PDF data using PyMuPDF."""
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        text_parts = [page.get_text() for page in doc]
        return "\n".join(text_parts).strip()
    except Exception as e:
        return f"Error extracting PDF text: {e}"

def fetch_and_extract_content(item: dict, session: requests.Session, save_pdf: bool = False, delay: float = 0.25) -> dict:
    if delay > 0:
        time.sleep(delay)
        
    web_url = item.get("url", "")
    direct_pdf_url = item.get("pdf_url", "")
    
    # CASE 1: Direct PDF circular (No HTML webpage exists)
    if is_pdf_url(direct_pdf_url) or is_pdf_url(web_url):
        actual_pdf = direct_pdf_url if is_pdf_url(direct_pdf_url) else web_url
        circ_id = get_circular_id("", actual_pdf)
        
        pdf_local_path = ""
        pdf_text = ""
        pdf_filename = os.path.basename(urlparse(actual_pdf).path)
        target_pdf = os.path.join(PDF_DIR, pdf_filename).replace("\\", "/")
        
        if os.path.exists(target_pdf):
            pdf_local_path = target_pdf
            try:
                doc = pymupdf.open(target_pdf)
                pdf_text = "\n".join([p.get_text() for p in doc]).strip()
            except Exception:
                pass
        elif save_pdf:
            try:
                pdf_resp = session.get(actual_pdf, headers=HEADERS, timeout=30)
                if pdf_resp.status_code == 200:
                    with open(target_pdf, "wb") as pf:
                        pf.write(pdf_resp.content)
                    pdf_local_path = target_pdf
                    pdf_text = extract_pdf_text_from_bytes(pdf_resp.content)
            except Exception as pe:
                print(f"Warning: could not download direct PDF for {circ_id}: {pe}")
                
        return {
            "url": "",                    # Strictly empty for direct PDF circulars
            "circular_id": circ_id,
            "html_local_path": "",        # Strictly no HTML file
            "pdf_url": actual_pdf,        # All PDF links belong in pdf_url
            "pdf_size": "",
            "pdf_local_path": pdf_local_path,
            "rbi_circular_no": "",
            "departmental_no": "",
            "title": item.get("subject", ""),
            "notification_date": item.get("date", ""),
            "addressed_to": "",
            "withdrawn_note": "",
            "html_text": "",
            "pdf_text": pdf_text,
            "raw_html": "",
            "sub_links": "[]",
            "status": 200
        }

    # CASE 2: HTML Notification webpage
    circ_id = get_circular_id(web_url, "")
    html_local_path = os.path.join(HTML_DIR, f"circular_{circ_id}.html").replace("\\", "/")
    
    try:
        resp = session.get(web_url, headers=HEADERS, timeout=25)
        if resp.status_code != 200:
            return {
                "url": web_url, "circular_id": circ_id, "html_local_path": "", "pdf_url": "",
                "pdf_size": "", "pdf_local_path": "", "rbi_circular_no": "", "departmental_no": "",
                "title": "", "notification_date": "", "addressed_to": "", "withdrawn_note": "",
                "html_text": "", "pdf_text": "", "raw_html": "", "sub_links": "[]", "status": resp.status_code
            }
            
        soup = BeautifulSoup(resp.content, "html.parser")
        
        # 1. Extract PDF URL & file size from HTML page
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

        # 2. Extract strictly the pure raw circular HTML container (NO website boilerplate)
        container = soup.find("div", id="doublescroll") or soup.find("div", id="NotificationUser") or soup.find("div", id="pnlDetails") or soup.find("table", class_="tablebg")
        if not container:
            container = soup.find("body")
            
        # Clean any stray scripts from container
        if container:
            for s in container.find_all("script"):
                s.decompose()
                
        raw_inner_html = str(container) if container else ""
        
        # Save PURE RAW circular HTML to disk (No templates, No doctype, No website menus)
        with open(html_local_path, "w", encoding="utf-8") as f:
            f.write(raw_inner_html)
            
        # 3. Extract sub-links / reference circular links inside the text
        sub_links = []
        if container:
            for a in container.find_all("a"):
                href = a.get("href", "").strip()
                link_text = a.get_text(" ", strip=True)
                if href and not href.startswith("#") and ".pdf" not in href.lower():
                    sub_links.append({
                        "text": link_text,
                        "url": urljoin(web_url, href)
                    })

        # 4. Extract PDF file and PDF text (if requested and present)
        pdf_local_path = ""
        pdf_text = ""
        if save_pdf and pdf_url:
            try:
                pdf_filename = f"{circ_id}_" + os.path.basename(urlparse(pdf_url).path)
                target_pdf = os.path.join(PDF_DIR, pdf_filename).replace("\\", "/")
                if not os.path.exists(target_pdf):
                    pdf_resp = session.get(pdf_url, headers=HEADERS, timeout=30)
                    if pdf_resp.status_code == 200:
                        with open(target_pdf, "wb") as pf:
                            pf.write(pdf_resp.content)
                        pdf_local_path = target_pdf
                        pdf_text = extract_pdf_text_from_bytes(pdf_resp.content)
                else:
                    pdf_local_path = target_pdf
                    doc = pymupdf.open(target_pdf)
                    pdf_text = "\n".join([p.get_text() for p in doc]).strip()
            except Exception as pe:
                print(f"Warning: could not process PDF for {circ_id}: {pe}")

        # 5. Extract structured text from HTML container
        full_text = container.get_text("\n", strip=True) if container else ""
        lines = [l.strip() for l in full_text.splitlines() if l.strip()]
        
        withdrawn_note = ""
        for l in lines[:10]:
            if "withdrawn with effect" in l.lower() or (l.lower().startswith("withdrawn") and len(l) > 10):
                withdrawn_note = l
                break
                
        rbi_circular_no = ""
        for l in lines[:20]:
            m = re.search(r'RBI(?:/[A-Z0-9_-]+)?/\d{4}-\d{2,4}/\d+', l, re.IGNORECASE)
            if m:
                rbi_circular_no = m.group(0).strip()
                break
                
        notification_date = ""
        date_pattern = re.compile(r'(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}')
        for l in lines[:20]:
            m = date_pattern.search(l)
            if m:
                notification_date = m.group(0).strip()
                break
                
        addressed_to = ""
        for idx, l in enumerate(lines[:30]):
            if l.lower().startswith("to,") or "all scheduled commercial banks" in l.lower() or "all commercial banks" in l.lower() or "all non-banking" in l.lower():
                addressed_to = l
                if idx + 1 < len(lines) and not any(k in lines[idx+1].lower() for k in ["madam", "dear sir", "subject"]):
                    addressed_to += "; " + lines[idx+1]
                break
                
        title = ""
        for l in lines[:15]:
            if l not in [withdrawn_note, rbi_circular_no, notification_date] and not l.startswith("(") and len(l) > 15:
                if not any(k in l.lower() for k in ["all scheduled", "all banks", "madam / dear sir"]):
                    title = l
                    break

        return {
            "url": web_url,               # Strictly HTML webpage URL
            "circular_id": circ_id,
            "html_local_path": html_local_path,
            "pdf_url": pdf_url,           # PDF link strictly in pdf_url
            "pdf_size": pdf_size,
            "pdf_local_path": pdf_local_path,
            "rbi_circular_no": rbi_circular_no,
            "departmental_no": "",
            "title": title,
            "notification_date": notification_date,
            "addressed_to": addressed_to,
            "withdrawn_note": withdrawn_note,
            "html_text": "\n".join(lines),
            "pdf_text": pdf_text,
            "raw_html": raw_inner_html,
            "sub_links": json.dumps(sub_links, ensure_ascii=False),
            "status": resp.status_code
        }
    except Exception as e:
        return {
            "url": web_url, "circular_id": circ_id, "html_local_path": "", "pdf_url": "",
            "pdf_size": "", "pdf_local_path": "", "rbi_circular_no": "", "departmental_no": "",
            "title": "", "notification_date": "", "addressed_to": "", "withdrawn_note": "",
            "html_text": "", "pdf_text": "", "raw_html": "", "sub_links": "[]", "status": -1
        }

def run_downloader(limit=None, filter_section=None, max_workers=5, delay=0.25, save_pdf=False):
    os.makedirs(HTML_DIR, exist_ok=True)
    os.makedirs(PDF_DIR, exist_ok=True)
    
    conn = sqlite3.connect(DB_PATH)
    init_db(conn)
    cur = conn.cursor()
    
    query = """
        SELECT url, pdf_url, subject, date, section_key 
        FROM withdrawn_circulars 
        WHERE (url LIKE 'http%' OR pdf_url LIKE 'http%')
    """
    if filter_section:
        query += f" AND section_key = '{filter_section}'"
    cur.execute(query)
    all_items = [{"url": r[0], "pdf_url": r[1], "subject": r[2], "date": r[3], "section_key": r[4]} for r in cur.fetchall()]
    
    cur.execute("SELECT url FROM circular_link_details WHERE status = 200 AND raw_html != ''")
    done_urls = set(r[0] for r in cur.fetchall() if r[0])
    cur.execute("SELECT pdf_url FROM circular_link_details WHERE status = 200 AND (url = '' OR url IS NULL)")
    done_pdfs = set(r[0] for r in cur.fetchall() if r[0])
    
    items_to_process = []
    for item in all_items:
        u = item["url"]
        p = item["pdf_url"]
        if u and u not in done_urls:
            items_to_process.append(item)
        elif not u and p and p not in done_pdfs:
            items_to_process.append(item)
            
    if limit:
        items_to_process = items_to_process[:limit]
        
    print(f"Total target circular links: {len(all_items)}. Remaining to process: {len(items_to_process)}.")
    if not items_to_process:
        print("All target circulars are already archived with pure raw HTML and PDF details!")
        sync_final_exports(conn)
        conn.close()
        return

    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=max_workers, pool_maxsize=max_workers, max_retries=2)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    
    insert_sql = """
        INSERT OR REPLACE INTO circular_link_details 
        (url, circular_id, html_local_path, pdf_url, pdf_size, pdf_local_path, rbi_circular_no, departmental_no, title, notification_date, addressed_to, withdrawn_note, html_text, pdf_text, raw_html, sub_links, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    
    completed = 0
    start_time = time.time()
    batch = []
    
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_item = {executor.submit(fetch_and_extract_content, item, session, save_pdf, delay): item for item in items_to_process}
        
        for future in as_completed(future_to_item):
            res = future.result()
            if res["status"] in [418, 429]:
                print(f"Server rate limited ({res['status']}). Cooling down...")
                break
                
            batch.append(res)
            completed += 1
            
            if len(batch) >= 15:
                for b in batch:
                    cur.execute(insert_sql, (
                        b["url"], b["circular_id"], b["html_local_path"], b["pdf_url"],
                        b["pdf_size"], b["pdf_local_path"], b["rbi_circular_no"],
                        b["departmental_no"], b["title"], b["notification_date"],
                        b["addressed_to"], b["withdrawn_note"], b["html_text"],
                        b["pdf_text"], b["raw_html"], b["sub_links"], b["status"]
                    ))
                conn.commit()
                batch = []
                elapsed = time.time() - start_time
                rate = completed / elapsed if elapsed > 0 else 0
                pct = (completed / len(items_to_process)) * 100
                print(f"Archived {completed}/{len(items_to_process)} ({pct:.1f}%) | {rate:.1f} pages/s")

        if batch:
            for b in batch:
                cur.execute(insert_sql, (
                    b["url"], b["circular_id"], b["html_local_path"], b["pdf_url"],
                    b["pdf_size"], b["pdf_local_path"], b["rbi_circular_no"],
                    b["departmental_no"], b["title"], b["notification_date"],
                    b["addressed_to"], b["withdrawn_note"], b["html_text"],
                    b["pdf_text"], b["raw_html"], b["sub_links"], b["status"]
                ))
            conn.commit()

    sync_final_exports(conn)
    conn.close()
    print(f"Finished processing in {time.time() - start_time:.1f}s.")

def sync_final_exports(conn):
    """Refreshes all CSV, JSON, and SQLite views with correct field separation and pure contents."""
    cur = conn.cursor()
    
    # 1. Update circular_link_details.csv
    cur.execute("""
        SELECT url, circular_id, html_local_path, pdf_url, pdf_size, pdf_local_path, rbi_circular_no, title, notification_date, addressed_to, withdrawn_note, status 
        FROM circular_link_details 
        WHERE status = 200
    """)
    rows = cur.fetchall()
    with open(CSV_PATH, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['url', 'circular_id', 'html_local_path', 'pdf_url', 'pdf_size', 'pdf_local_path', 'rbi_circular_no', 'title', 'notification_date', 'addressed_to', 'withdrawn_note', 'status'])
        writer.writerows(rows)
        
    # 2. Update all_withdrawn_circulars.csv & .json
    cur.execute("""
        SELECT 
            w.section, w.section_key, w.sr_no, 
            w.circular_number, w.circular_number_url, 
            w.subject, w.subject_url, 
            w.department, w.date, 
            w.url,
            COALESCE(NULLIF(d.pdf_url, ''), w.pdf_url) AS pdf_url,
            d.circular_id, d.html_local_path, d.pdf_size, d.rbi_circular_no
        FROM withdrawn_circulars w
        LEFT JOIN circular_link_details d ON 
            (w.url != '' AND w.url = d.url AND d.status = 200) OR 
            (w.pdf_url != '' AND w.pdf_url = d.pdf_url AND d.status = 200)
    """)
    all_cols = [
        'section', 'section_key', 'sr_no', 'circular_number', 'circular_number_url',
        'subject', 'subject_url', 'department', 'date', 'url', 'pdf_url',
        'circular_id', 'html_local_path', 'pdf_size', 'rbi_circular_no'
    ]
    combined_rows = cur.fetchall()
    dict_rows = [dict(zip(all_cols, r)) for r in combined_rows]

    with open('data/all_withdrawn_circulars.csv', 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=all_cols)
        writer.writeheader()
        writer.writerows(dict_rows)

    with open('data/all_withdrawn_circulars.json', 'w', encoding='utf-8') as f:
        json.dump(dict_rows, f, indent=2, ensure_ascii=False)
        
    print("Exported synchronized datasets: all_withdrawn_circulars.csv, .json, and circular_link_details.csv.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Archive pure raw circular HTML & official PDF contents.")
    parser.add_argument("--limit", type=int, default=None, help="Max circulars to process")
    parser.add_argument("--section", type=str, default=None, help="Filter by section_key (rra_2_0, regulation, supervision)")
    parser.add_argument("--workers", type=int, default=5, help="Number of concurrent workers (default 5)")
    parser.add_argument("--delay", type=float, default=0.25, help="Polite delay in seconds between requests (default 0.25)")
    parser.add_argument("--save-pdf", action="store_true", help="Also download PDF files into data/pdfs")
    
    args = parser.parse_args()
    run_downloader(limit=args.limit, filter_section=args.section, max_workers=args.workers, delay=args.delay, save_pdf=args.save_pdf)
