import requests
from bs4 import BeautifulSoup
import re

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

test_urls = [
    ("RRA 2.0 (Sec 1)", "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11667&Mode=0"),
    ("Regulation (Sec 2)", "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13297&Mode=0"),
    ("Supervision (Sec 3)", "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12701&Mode=0")
]

for label, url in test_urls:
    print("=" * 60)
    print(f"Testing {label}: {url}")
    resp = requests.get(url, headers=HEADERS, timeout=15)
    soup = BeautifulSoup(resp.content, 'html.parser')
    
    # Check main notification container
    # Often in div id='doublescroll' or table or pnlDetails
    content_div = soup.find('div', id='doublescroll') or soup.find('div', id='NotificationUser') or soup.find('div', id='pnlDetails')
    
    # Extract PDF links
    pdf_links = []
    for a in soup.find_all('a'):
        href = a.get('href', '')
        if '.pdf' in href.lower():
            pdf_links.append((a.get_text(strip=True), href))
            
    # Extract circular metadata headers if present in text
    full_text = content_div.get_text('\n', strip=True) if content_div else ""
    lines = [l.strip() for l in full_text.splitlines() if l.strip()]
    
    print(f"Content div found: {bool(content_div)}, total lines: {len(lines)}")
    print("PDF links found:", pdf_links)
    print("First 8 non-empty lines:")
    for l in lines[:8]:
        print("  >", l[:120])
