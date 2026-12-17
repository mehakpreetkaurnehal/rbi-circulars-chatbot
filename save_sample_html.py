"""
========================================================================================
RBI WITHDRAWN CIRCULARS - SINGLE SAMPLE PREVIEW & TEST DOWNLOADER
File: save_sample_html.py
========================================================================================

PURPOSE:
--------
This utility script fetches a single RBI circular by URL to test and preview the offline
extraction workflow. It saves:
  1. The original HTML webpage content into 'data/html/circular_<id>.html'.
  2. The official PDF document into 'data/pdfs/<pdf_filename>.pdf'.

HOW IT WORKS:
-------------
1. Takes an RBI notification URL (e.g., https://rbi.org.in/Scripts/NotificationUser.aspx?Id=12701&Mode=0).
2. Parses the page DOM using BeautifulSoup to extract:
     - The inner circular content container (#doublescroll or #NotificationUser).
     - The direct official PDF link hosted on rbidocs.rbi.org.in.
3. Wraps the inner HTML in a clean, self-contained offline viewer with navigation links
   and saves it to disk.
4. Downloads the official binary PDF file and saves it in 'data/pdfs/'.

USAGE:
------
    python save_sample_html.py
========================================================================================
"""

import os
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, parse_qs, urlparse

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

def extract_and_save_sample(url: str):
    os.makedirs("data/html", exist_ok=True)
    os.makedirs("data/pdfs", exist_ok=True)
    
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    circ_id = qs.get("Id", ["sample"])[0]
    
    print(f"Fetching {url} ...")
    resp = requests.get(url, headers=HEADERS, timeout=20)
    if resp.status_code != 200:
        print(f"Failed with status {resp.status_code}")
        return
        
    soup = BeautifulSoup(resp.content, "html.parser")
    container = soup.find("div", id="doublescroll") or soup.find("div", id="NotificationUser") or soup.find("div", id="pnlDetails")
    
    # Extract PDF
    pdf_url = ""
    for a in soup.find_all("a"):
        h = a.get("href", "")
        if ".pdf" in h.lower() and ("notification/pdfs" in h.lower() or "rdocs/notification" in h.lower()):
            if "utkarsh" not in h.lower() and "accessibility" not in h.lower():
                pdf_url = urljoin(url, h)
                break
                
    # Save original HTML content wrapped in clean viewer
    html_content = str(container) if container else str(soup)
    html_file = f"data/html/circular_{circ_id}.html"
    
    full_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>RBI Circular {circ_id}</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; margin: 30px auto; max-width: 900px; line-height: 1.6; color: #222; }}
        .header-bar {{ background: #003366; color: #fff; padding: 12px 20px; border-radius: 4px; margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center; }}
        .header-bar a {{ color: #ffcc00; text-decoration: none; font-weight: bold; margin-left: 15px; }}
        .content-box {{ border: 1px solid #ddd; padding: 25px; border-radius: 4px; background: #fff; }}
        table {{ border-collapse: collapse; width: 100%; }}
        td, th {{ border: 1px solid #ccc; padding: 8px; }}
    </style>
</head>
<body>
    <div class="header-bar">
        <span>RBI Official Notification | ID: {circ_id}</span>
        <div>
            <a href="{url}" target="_blank">View on RBI.org.in ↗</a>
            {f'<a href="{pdf_url}" target="_blank">Download PDF ↗</a>' if pdf_url else ''}
        </div>
    </div>
    <div class="content-box">
        {html_content}
    </div>
</body>
</html>"""

    with open(html_file, "w", encoding="utf-8") as f:
        f.write(full_html)
    print(f"Saved original HTML to: {html_file}")
    
    # Save PDF if present
    pdf_file = ""
    if pdf_url:
        try:
            print(f"Downloading PDF from {pdf_url} ...")
            pdf_resp = requests.get(pdf_url, headers=HEADERS, timeout=30)
            if pdf_resp.status_code == 200:
                pdf_filename = os.path.basename(urlparse(pdf_url).path)
                pdf_file = f"data/pdfs/{pdf_filename}"
                with open(pdf_file, "wb") as pf:
                    pf.write(pdf_resp.content)
                print(f"Saved PDF to: {pdf_file} ({len(pdf_resp.content)/1024:.1f} KB)")
        except Exception as e:
            print(f"PDF download error: {e}")
            
    return html_file, pdf_file

if __name__ == "__main__":
    extract_and_save_sample("https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12701&Mode=0")
