import requests
from bs4 import BeautifulSoup
import time
from concurrent.futures import ThreadPoolExecutor

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

sample_urls = [
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11667&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11564&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11390&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11217&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11080&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13297&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13296&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13295&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12704&Mode=0",
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12701&Mode=0"
]

def fetch_one(url):
    t0 = time.time()
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        soup = BeautifulSoup(resp.content, 'html.parser')
        container = soup.find('div', id='doublescroll') or soup.find('div', id='NotificationUser')
        text = container.get_text(' ', strip=True) if container else ''
        pdf = ''
        for a in soup.find_all('a'):
            h = a.get('href', '')
            if '.pdf' in h.lower() and 'notification/PDFs' in h:
                pdf = h
                break
        return {"url": url, "status": resp.status_code, "text_len": len(text), "pdf": pdf, "elapsed": time.time() - t0}
    except Exception as e:
        return {"url": url, "error": str(e), "elapsed": time.time() - t0}

t_start = time.time()
with ThreadPoolExecutor(max_workers=5) as executor:
    results = list(executor.map(fetch_one, sample_urls))

print(f"Fetched {len(results)} pages in {time.time() - t_start:.2f}s:")
for r in results:
    print(r)
