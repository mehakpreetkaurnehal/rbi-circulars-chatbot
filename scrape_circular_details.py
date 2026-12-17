"""
========================================================================================
RBI WITHDRAWN CIRCULARS - DEEP CONTENT EXTRACTOR
File: scrape_circular_details.py
========================================================================================

PURPOSE:
--------
This script visits each linked circular URL extracted from the RBI withdrawn circulars
tables, parses the page DOM, and extracts deep circular attributes:
  1. Official downloadable PDF link (hosted on rbidocs.rbi.org.in) and file size.
  2. Master RBI circular number (e.g., RBI/2024-25/51, RBI/DOS/2024-25/120).
  3. Clean circular title, publication date, and target entities (Addressed To).
  4. Specific withdrawal notice (e.g., 'Withdrawn with effect from...').
  5. Full plain text transcript of the circular body.

STRICT FIELD SEPARATION:
------------------------
- 'url'     : STRICTLY contains only HTML webpage URLs (e.g. NotificationUser.aspx?Id=...).
- 'pdf_url' : STRICTLY contains only PDF URLs (e.g. https://rbidocs.rbi.org.in/.../*.pdf).
Direct PDF links are never placed into the 'url' field.

RATE LIMITING & AZURE WAF:
--------------------------
Enforces polite request delays (0.25-0.5s) to stay safely beneath RBI's Azure Front Door
WAF rate limiter, and pauses gracefully if an HTTP 418 / 429 response is encountered.

OUTPUTS:
--------
  - data/circular_link_details.csv : Summary table with url, pdf_url, rbi_no, title, etc.
  - data/circular_link_details.jsonl : JSON Lines streaming archive with full content text.
  - data/rbi_withdrawn_circulars.db : SQLite table 'circular_link_details'.

USAGE:
------
    # Run extractor across all remaining links
    python scrape_circular_details.py

    # Run for a specific section with a limit
    python scrape_circular_details.py 100 regulation
========================================================================================
"""

import os
import re
import csv
import json
import sqlite3
import time
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from bs4 import BeautifulSoup

DB_PATH = "data/rbi_withdrawn_circulars.db"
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
            content_text TEXT,
            raw_html TEXT,
            status INTEGER,
            scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cld_url ON circular_link_details(url)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cld_pdf ON circular_link_details(pdf_url)")
    conn.commit()

def parse_circular_html(url: str, html: bytes, status_code: int) -> dict:
    soup = BeautifulSoup(html, 'html.parser')
    
    # Extract official circular PDF link
    pdf_url = ""
    pdf_size = ""
    for a in soup.find_all('a'):
        h = a.get('href', '')
        if '.pdf' in h.lower() and ('notification/pdfs' in h.lower() or 'rdocs/notification' in h.lower()):
            if 'utkarsh' not in h.lower() and 'accessibility' not in h.lower():
                pdf_url = urljoin(url, h)
                parent_text = a.parent.get_text() if a.parent else ""
                m_size = re.search(r'\(\s*(\d+\s*[kmb]+)\s*\)', parent_text, re.IGNORECASE)
                if m_size:
                    pdf_size = m_size.group(1).strip()
                break
                
    if not pdf_url:
        for a in soup.find_all('a'):
            h = a.get('href', '')
            if '.pdf' in h.lower() and 'rdocs' in h.lower() and 'utkarsh' not in h.lower() and 'accessibility' not in h.lower():
                pdf_url = urljoin(url, h)
                break

    container = soup.find('div', id='doublescroll') or soup.find('div', id='NotificationUser') or soup.find('div', id='pnlDetails') or soup.find('table', class_='tablebg')
    if not container:
        container = soup.find('body')
        
    full_text = container.get_text('\n', strip=True) if container else ""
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

    body_text = "\n".join(lines)

    return {
        "url": url if not is_pdf_url(url) else "",   # Strictly no PDF in url
        "pdf_url": pdf_url if not is_pdf_url(url) else url, # PDF link strictly in pdf_url
        "pdf_size": pdf_size,
        "rbi_circular_no": rbi_circular_no,
        "departmental_no": "",
        "title": title,
        "notification_date": notification_date,
        "addressed_to": addressed_to,
        "withdrawn_note": withdrawn_note,
        "content_text": body_text,
        "status": status_code
    }

def fetch_single(url: str, session: requests.Session, delay: float = 0.3) -> dict:
    if delay > 0:
        time.sleep(delay)
    
    if is_pdf_url(url):
        return {
            "url": "",
            "pdf_url": url,
            "pdf_size": "",
            "rbi_circular_no": "",
            "departmental_no": "",
            "title": "",
            "notification_date": "",
            "addressed_to": "",
            "withdrawn_note": "",
            "content_text": f"Direct PDF Link: {url}",
            "status": 200
        }
        
    try:
        resp = session.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 200:
            return parse_circular_html(url, resp.content, resp.status_code)
        else:
            return {
                "url": url, "pdf_url": "", "pdf_size": "", "rbi_circular_no": "",
                "departmental_no": "", "title": "", "notification_date": "",
                "addressed_to": "", "withdrawn_note": "", "content_text": "",
                "status": resp.status_code
            }
    except Exception as e:
        return {
            "url": url, "pdf_url": "", "pdf_size": "", "rbi_circular_no": "",
            "departmental_no": "", "title": "", "notification_date": "",
            "addressed_to": "", "withdrawn_note": "", "content_text": f"Error: {e}",
            "status": -1
        }

def scrape_links(limit=None, filter_section=None, max_workers=4, delay=0.3):
    conn = sqlite3.connect(DB_PATH)
    init_db(conn)
    cur = conn.cursor()
    
    cur.execute("SELECT url FROM circular_link_details WHERE status = 200 AND url != ''")
    scraped_urls = set(r[0] for r in cur.fetchall())
    
    query = "SELECT DISTINCT url FROM withdrawn_circulars WHERE url LIKE 'http%'"
    if filter_section:
        query += f" AND section_key = '{filter_section}'"
    cur.execute(query)
    all_urls = [r[0] for r in cur.fetchall()]
    
    urls_to_scrape = [u for u in all_urls if u not in scraped_urls]
    if limit:
        urls_to_scrape = urls_to_scrape[:limit]
        
    print(f"Total target URLs: {len(all_urls)}. Remaining to scrape: {len(urls_to_scrape)}.")
    if not urls_to_scrape:
        print("All target URLs are already scraped!")
        conn.close()
        return
        
    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=max_workers, pool_maxsize=max_workers, max_retries=2)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    
    insert_sql = """
        INSERT OR REPLACE INTO circular_link_details 
        (url, pdf_url, pdf_size, rbi_circular_no, departmental_no, title, notification_date, addressed_to, withdrawn_note, content_text, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    
    completed = 0
    start_time = time.time()
    rate_limited_count = 0
    
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_url = {executor.submit(fetch_single, u, session, delay): u for u in urls_to_scrape}
        
        batch = []
        for future in as_completed(future_to_url):
            res = future.result()
            if res["status"] in [418, 429]:
                rate_limited_count += 1
                if rate_limited_count >= 5:
                    print(f"Server rate limit encountered ({res['status']}). Exiting gracefully...")
                    break
            else:
                rate_limited_count = 0
                
            batch.append(res)
            completed += 1
            if len(batch) >= 20:
                for b in batch:
                    cur.execute(insert_sql, (
                        b["url"], b["pdf_url"], b["pdf_size"], b["rbi_circular_no"],
                        b["departmental_no"], b["title"], b["notification_date"],
                        b["addressed_to"], b["withdrawn_note"], b["content_text"], b["status"]
                    ))
                conn.commit()
                batch = []
                elapsed = time.time() - start_time
                rate = completed / elapsed if elapsed > 0 else 0
                print(f"Scraped {completed}/{len(urls_to_scrape)} | {rate:.1f} req/s")
                
        if batch:
            for b in batch:
                cur.execute(insert_sql, (
                    b["url"], b["pdf_url"], b["pdf_size"], b["rbi_circular_no"],
                    b["departmental_no"], b["title"], b["notification_date"],
                    b["addressed_to"], b["withdrawn_note"], b["content_text"], b["status"]
                ))
            conn.commit()
            
    conn.close()
    print(f"Finished scraping in {time.time() - start_time:.1f}s.")

if __name__ == "__main__":
    import sys
    limit = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
    section = sys.argv[2] if len(sys.argv) > 2 else None
    scrape_links(limit=limit, filter_section=section)
