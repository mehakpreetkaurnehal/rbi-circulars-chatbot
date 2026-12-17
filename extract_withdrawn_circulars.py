"""
========================================================================================
RBI WITHDRAWN CIRCULARS - BASE TABLE EXTRACTOR
File: extract_withdrawn_circulars.py
========================================================================================

PURPOSE:
--------
This script scrapes all withdrawn circular tables from the Reserve Bank of India (RBI)
portal (https://rbi.org.in/scripts/NotificationUserWithdrawnCircular.aspx) across three
sections:
  1. Section 1: Circulars Withdrawn as per recommendations of RRA 2.0 (714 rows)
  2. Section 2: Circulars Withdrawn by Department of Regulation (9,458 rows)
  3. Section 3: Circulars Withdrawn by Department of Supervision (628 rows)

Total circulars extracted: 10,800 records.

HOW IT WORKS:
-------------
1. Connects to the RBI withdrawn circulars portal and downloads the raw HTML DOM.
2. Locates the three specific container divisions:
     - <div id="1"> : RRA 2.0 table (Links reside on the Subject column).
     - <div id="2"> : Regulation table (Links reside on the Circular Number column).
     - <div id="3"> : Supervision table (Links reside on the Circular Number column).
3. Parses each row, cleaning extra whitespace, non-breaking spaces, and unicode symbols.
4. STRICT FIELD SEPARATION FOR URLS:
     - 'url' (web page URL) : ONLY populated if the link points to an HTML notification
                              webpage (e.g. NotificationUser.aspx?Id=...).
     - 'pdf_url' (PDF link)  : ONLY populated if the link points directly to a PDF file
                              (e.g. http://rbidocs.rbi.org.in/.../*.pdf).
     - 'subject_url'         : Captures the exact link found on the Subject text.
     - 'circular_number_url' : Captures the exact link found on the Circular Number text.
5. Saves the parsed data into:
     - data/all_withdrawn_circulars.csv & .json (Combined master datasets)
     - data/rra_2_0_withdrawn_circulars.csv (Section 1)
     - data/regulation_withdrawn_circulars.csv (Section 2)
     - data/supervision_withdrawn_circulars.csv (Section 3)
     - data/rbi_withdrawn_circulars.db (SQLite database with indexed tables)

USAGE:
------
    python extract_withdrawn_circulars.py
========================================================================================
"""

import os
import re
import csv
import json
import sqlite3
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

URL = "https://rbi.org.in/scripts/NotificationUserWithdrawnCircular.aspx"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

def clean_text(text: str) -> str:
    """Normalizes unicode whitespace, non-breaking spaces, and multiple spaces."""
    if not text:
        return ""
    text = re.sub(r'[\r\n\t\xa0]+', ' ', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()

def is_pdf_url(link: str) -> bool:
    """Checks whether a given link points directly to a PDF file."""
    if not link:
        return False
    return '.pdf' in link.lower()

def extract_section_1(div, base_url: str):
    """
    Section 1: Circulars Withdrawn as per recommendations of RRA 2.0.
    In this table, RBI places hyperlinks on the 'Subject' column.
    """
    records = []
    table = div.find('table')
    if not table:
        return records

    rows = table.find_all('tr')
    sr = 1
    for tr in rows:
        tds = tr.find_all('td')
        if len(tds) < 3:
            continue
        
        date_str = clean_text(tds[0].get_text())
        subject_elem = tds[1]
        dept_str = clean_text(tds[2].get_text())
        
        link_elem = subject_elem.find('a')
        raw_link = urljoin(base_url, link_elem.get('href').strip()) if link_elem and link_elem.get('href') else ""
        
        # Strict field separation: HTML webpage vs direct PDF
        if is_pdf_url(raw_link):
            web_url = ""
            pdf_url = raw_link
        else:
            web_url = raw_link
            pdf_url = ""
            
        subject_str = clean_text(subject_elem.get_text())
        
        records.append({
            "section": "Circulars Withdrawn as per recommendations of RRA 2.0",
            "section_key": "rra_2_0",
            "sr_no": str(sr),
            "circular_number": "",
            "circular_number_url": "",
            "subject": subject_str,
            "subject_url": raw_link,
            "department": dept_str,
            "date": date_str,
            "url": web_url,       # ONLY HTML webpage URLs
            "pdf_url": pdf_url    # ONLY PDF URLs
        })
        sr += 1
    return records

def extract_section_2(div, base_url: str):
    """
    Section 2: Circulars Withdrawn by the Department of Regulation.
    In this table, RBI places hyperlinks on the 'Circular Number' column.
    """
    records = []
    table = div.find('table')
    if not table:
        return records

    rows = table.find_all('tr')
    for tr in rows:
        tds = tr.find_all('td')
        if len(tds) < 4:
            continue
        
        sr_no = clean_text(tds[0].get_text()).rstrip('.')
        circ_elem = tds[1]
        subject_elem = tds[2]
        date_str = clean_text(tds[3].get_text())
        
        circ_num = clean_text(circ_elem.get_text())
        subject_str = clean_text(subject_elem.get_text())
        
        circ_link_elem = circ_elem.find('a')
        subj_link_elem = subject_elem.find('a')
        
        circ_url = urljoin(base_url, circ_link_elem.get('href').strip()) if circ_link_elem and circ_link_elem.get('href') else ""
        subj_url = urljoin(base_url, subj_link_elem.get('href').strip()) if subj_link_elem and subj_link_elem.get('href') else ""
        
        raw_link = circ_url or subj_url
        
        # Strict field separation: HTML webpage vs direct PDF
        if is_pdf_url(raw_link):
            web_url = ""
            pdf_url = raw_link
        else:
            web_url = raw_link
            pdf_url = ""
        
        records.append({
            "section": "Circulars Withdrawn by the Department of Regulation",
            "section_key": "regulation",
            "sr_no": sr_no,
            "circular_number": circ_num,
            "circular_number_url": circ_url,
            "subject": subject_str,
            "subject_url": subj_url,
            "department": "Department of Regulation",
            "date": date_str,
            "url": web_url,       # ONLY HTML webpage URLs
            "pdf_url": pdf_url    # ONLY PDF URLs
        })
    return records

def extract_section_3(div, base_url: str):
    """
    Section 3: Circulars Withdrawn by the Department of Supervision.
    In this table, RBI places hyperlinks on the 'Circular Number' column.
    """
    records = []
    table = div.find('table')
    if not table:
        return records

    rows = table.find_all('tr')
    for tr in rows:
        tds = tr.find_all('td')
        if len(tds) < 4:
            continue
        
        sr_no = clean_text(tds[0].get_text()).rstrip('.')
        circ_elem = tds[1]
        subject_elem = tds[2]
        date_str = clean_text(tds[3].get_text())
        
        circ_num = clean_text(circ_elem.get_text())
        subject_str = clean_text(subject_elem.get_text())
        
        circ_link_elem = circ_elem.find('a')
        subj_link_elem = subject_elem.find('a')
        
        circ_url = urljoin(base_url, circ_link_elem.get('href').strip()) if circ_link_elem and circ_link_elem.get('href') else ""
        subj_url = urljoin(base_url, subj_link_elem.get('href').strip()) if subj_link_elem and subj_link_elem.get('href') else ""
        
        raw_link = circ_url or subj_url
        
        # Strict field separation: HTML webpage vs direct PDF
        if is_pdf_url(raw_link):
            web_url = ""
            pdf_url = raw_link
        else:
            web_url = raw_link
            pdf_url = ""
        
        records.append({
            "section": "Circulars Withdrawn by the Department of Supervision",
            "section_key": "supervision",
            "sr_no": sr_no,
            "circular_number": circ_num,
            "circular_number_url": circ_url,
            "subject": subject_str,
            "subject_url": subj_url,
            "department": "Department of Supervision",
            "date": date_str,
            "url": web_url,       # ONLY HTML webpage URLs
            "pdf_url": pdf_url    # ONLY PDF URLs
        })
    return records

def save_csv(filename: str, records: list, fieldnames: list):
    with open(filename, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(records)

def save_sqlite(db_path: str, all_records: list):
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("DROP TABLE IF EXISTS withdrawn_circulars")
    cur.execute("""
        CREATE TABLE withdrawn_circulars (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            section TEXT,
            section_key TEXT,
            sr_no TEXT,
            circular_number TEXT,
            circular_number_url TEXT,
            subject TEXT,
            subject_url TEXT,
            department TEXT,
            date TEXT,
            url TEXT,
            pdf_url TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_section ON withdrawn_circulars(section_key)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_date ON withdrawn_circulars(date)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_circ_no ON withdrawn_circulars(circular_number)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_url ON withdrawn_circulars(url)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_pdf_url ON withdrawn_circulars(pdf_url)")
    
    insert_sql = """
        INSERT INTO withdrawn_circulars 
        (section, section_key, sr_no, circular_number, circular_number_url, subject, subject_url, department, date, url, pdf_url)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    for r in all_records:
        cur.execute(insert_sql, (
            r["section"], r["section_key"], r["sr_no"],
            r["circular_number"], r["circular_number_url"],
            r["subject"], r["subject_url"], r["department"],
            r["date"], r["url"], r["pdf_url"]
        ))
    conn.commit()
    conn.close()

def main():
    os.makedirs("data", exist_ok=True)
    
    print(f"Fetching {URL} ...")
    resp = requests.get(URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    print("Downloaded HTML successfully. Parsing...")
    
    soup = BeautifulSoup(resp.content, 'html.parser')
    
    div1 = soup.find('div', attrs={'id': '1'})
    div2 = soup.find('div', attrs={'id': '2'})
    div3 = soup.find('div', attrs={'id': '3'})
    
    sec1_records = extract_section_1(div1, URL) if div1 else []
    sec2_records = extract_section_2(div2, URL) if div2 else []
    sec3_records = extract_section_3(div3, URL) if div3 else []
    
    print(f"Extracted {len(sec1_records)} records from Section 1 (RRA 2.0).")
    print(f"Extracted {len(sec2_records)} records from Section 2 (Dept of Regulation).")
    print(f"Extracted {len(sec3_records)} records from Section 3 (Dept of Supervision).")
    
    all_records = sec1_records + sec2_records + sec3_records
    print(f"Total records extracted: {len(all_records)}")
    
    # Save Section-specific CSVs
    save_csv("data/rra_2_0_withdrawn_circulars.csv", sec1_records, 
             ["sr_no", "date", "subject", "subject_url", "department", "url", "pdf_url"])
    save_csv("data/regulation_withdrawn_circulars.csv", sec2_records, 
             ["sr_no", "circular_number", "circular_number_url", "subject", "subject_url", "department", "date", "url", "pdf_url"])
    save_csv("data/supervision_withdrawn_circulars.csv", sec3_records, 
             ["sr_no", "circular_number", "circular_number_url", "subject", "subject_url", "department", "date", "url", "pdf_url"])
    
    # Save combined CSV & JSON
    combined_fields = [
        "section", "section_key", "sr_no", 
        "circular_number", "circular_number_url", 
        "subject", "subject_url", 
        "department", "date", "url", "pdf_url"
    ]
    save_csv("data/all_withdrawn_circulars.csv", all_records, combined_fields)
    
    with open("data/all_withdrawn_circulars.json", "w", encoding="utf-8") as f:
        json.dump(all_records, f, indent=2, ensure_ascii=False)
        
    # Save SQLite DB
    save_sqlite("data/rbi_withdrawn_circulars.db", all_records)
    print("Metadata extraction and persistence complete with strict separation between url and pdf_url.")

if __name__ == "__main__":
    main()
