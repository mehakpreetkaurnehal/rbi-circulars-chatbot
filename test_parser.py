import requests
from bs4 import BeautifulSoup
import re
from urllib.parse import urljoin

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

test_urls = [
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11667&Mode=0", # Sec 1 (Subject link)
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11564&Mode=0", # Sec 1 (Subject link)
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13297&Mode=0", # Sec 2 (Circ no link)
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12701&Mode=0", # Sec 3 (Circ no link)
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12704&Mode=0", # Sec 3 (Circ no link)
]

def parse_circular_page(url, html):
    soup = BeautifulSoup(html, 'html.parser')
    
    # PDF link
    pdf_url = ""
    pdf_size = ""
    for a in soup.find_all('a'):
        h = a.get('href', '')
        if '.pdf' in h.lower() and ('notification/pdfs' in h.lower() or 'rdocs' in h.lower()):
            if 'utkarsh' not in h.lower() and 'accessibility' not in h.lower():
                pdf_url = urljoin(url, h)
                parent_text = a.parent.get_text() if a.parent else ""
                m_size = re.search(r'\(\s*(\d+\s*[kmb]+)\s*\)', parent_text, re.IGNORECASE)
                if m_size:
                    pdf_size = m_size.group(1).strip()
                break
                
    container = soup.find('div', id='doublescroll') or soup.find('div', id='NotificationUser') or soup.find('div', id='pnlDetails')
    if not container:
        return {"url": url, "error": "No content container found"}
        
    full_text = container.get_text('\n', strip=True)
    lines = [l.strip() for l in full_text.splitlines() if l.strip()]
    
    # Check for withdrawal note
    withdrawn_note = ""
    for l in lines[:5]:
        if l.lower().startswith("withdrawn with effect") or "withdrawn" in l.lower():
            withdrawn_note = l
            break
            
    # RBI Notification number (e.g. RBI/2024-25/51)
    rbi_no = ""
    for l in lines[:15]:
        m = re.search(r'RBI/\d{4}-\d{2,4}/\d+', l)
        if m:
            rbi_no = m.group(0)
            break
            
    # Dates
    date_found = ""
    date_pattern = re.compile(r'(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}')
    for l in lines[:15]:
        m = date_pattern.search(l)
        if m:
            date_found = m.group(0)
            break
            
    return {
        "url": url,
        "pdf_url": pdf_url,
        "pdf_size": pdf_size,
        "rbi_no": rbi_no,
        "date_in_page": date_found,
        "withdrawn_note": withdrawn_note,
        "text_preview": full_text[:200].replace('\n', ' ')
    }

for u in test_urls:
    res = requests.get(u, headers=HEADERS, timeout=15)
    data = parse_circular_page(u, res.content)
    print(data)
