# Previous Project - End-to-End Pipeline Guide: From Raw Ingestion to Saved Markdown (.md)

**Scope:** Complete Step-by-Step Technical Guide for Ingesting RBI Circulars and Converting Them into Structured Markdown (`.md`) Files.  
**Style:** Simple Words, Detailed Step-by-Step Breakdown, Explicit Libraries & Methods at Every Sub-Step.

---

## Pipeline Overview Flowchart

```mermaid
flowchart TD
    subgraph Phase 1: Discovery & Cataloging
        A["RBI Portal (Notifications & Withdrawn)"] --> B["Crawl Listing Tables (requests + BeautifulSoup)"]
        B --> C["Extract URLs, Dates & Departments"]
        C --> D["Save discovery_manifest.json"]
    end

    subgraph Phase 2: Raw Byte Archival (Ingestion)
        D --> E["Worker Pool (ThreadPoolExecutor)"]
        E --> F["Check ingest_checkpoint.json"]
        F -- "If already downloaded" --> G["Skip (0 ms, 0 network)"]
        F -- "If pending / failed" --> H["Stream HTML & attached PDF (.tmp -> final)"]
        H --> I["Record 4-State Format & Storage Size ('290 KB')"]
        I --> J["Save raw/html/<doc_id>.html & raw/pdf/<doc_id>.pdf"]
    end

    subgraph Phase 3: Format Selection & Text Extraction
        J --> K{"Is HTML a full circular or covering letter?"}
        K -- "HTML is full document" --> L["Extract directly from HTML"]
        K -- "HTML is covering letter + PDF attached" --> M["Extract Annexure from PDF (pdfplumber/PyMuPDF)"]
        K -- "PDF Only" --> M
    end

    subgraph Phase 4: Structural Transformation
        L --> N["Remove Website UI Chrome & Navigation"]
        M --> O["Convert Complex Tables to Semantic HTML <table> / JSON Matrix"]
        N --> O
        O --> P["Extract & Anchor Images Sequentially (<!-- EMBEDDED_IMAGE -->)"]
        P --> Q["Normalize Indian Currency, Numbers & Legal Sections"]
    end

    subgraph Phase 5: Markdown Synthesis & Storage
        Q --> R["Inject Regulatory Frontmatter (Ref No, Date, Status Alert)"]
        R --> S["Assemble: Header + Body + Tables + Image Placeholders + Signatory"]
        S --> T["Atomic Write (.tmp -> final)"]
        T --> U["Save data/processed/markdown/<doc_id>.md"]
    end
```

---

## Phase 1: Discovery & Cataloging (Finding Circular Links)

Before downloading any circular, the system scans the RBI website to create a list of all circulars published in the target years.

### Step 1.1: Fetching the Listing Webpages
* **In Simple Words:** The script visits the RBI Notifications page and Withdrawn Circulars page to get the index tables of circulars.
* **Libraries Used:** 
  * `requests`
* **Methods / Functions Used:**
  * `requests.Session()`: Keeps network connections open and reuses them for speed.
  * `session.get(url, headers={'User-Agent': '...'}, timeout=30)`: Sends HTTP GET requests to fetch the web pages.
* **Target URLs:**
  1. `https://rbi.org.in/scripts/NotificationUser.aspx` (Active Notifications)
  2. `https://rbi.org.in/scripts/BS_CircularIndexDisplay.aspx?Year=YYYY` (Archive by year)
  3. `https://rbi.org.in/scripts/NotificationUserWithdrawnCircular.aspx` (Withdrawn circulars)

---

### Step 1.2: Parsing the Listing Tables
* **In Simple Words:** The script reads the raw HTML of the listing page, finds the table rows, and pulls out the date, title, department, and link for each circular.
* **Libraries Used:** 
  * `beautifulsoup4`
* **Methods / Functions Used:**
  * `BeautifulSoup(response.text, 'html.parser')`: Parses the web page into a searchable tree.
  * `soup.find_all('table')`: Locates the main circulars table.
  * `tr.find_all('td')`: Loops through each row to extract columns (Date, Title, Department).
  * `td.find('a')['href']`: Extracts the destination link.
* **Special Handling for Withdrawn Circulars:**
  * The Withdrawn page has 3 department tabs inside `<div id="example-one">` (RRA 2.0, Department of Regulation, Department of Supervision). All three tabs exist inside the single initial HTML.
  * The parser reads each tab and tags rows with `sub_category = "RRA_2.0"`, etc.
  * If a row has text but no clickable link, it flags `is_hyperlinked = False` so it is not treated as a broken link.

---

### Step 1.3: Generating Unique Document IDs & Saving Manifest
* **In Simple Words:** Every circular is given a clean, unique name (like `doc_rbi_circ_13738`) based on its RBI portal ID, and the entire list of circulars is saved into a catalog file.
* **Libraries Used:** 
  * `urllib.parse`, `re`, `json`, `pathlib`
* **Methods / Functions Used:**
  * `urllib.parse.urlparse(link)` and `parse_qs(query)['Id'][0]`: Pulls the exact `Id=13738` number from the URL.
  * `re.sub(r'[^a-zA-Z0-9_]', '_', title)`: Cleans titles if needed.
  * `Path('data/manifest/discovery_manifest.json').write_text(json.dumps(manifest, indent=2))`: Saves the final list of tasks to disk.

---

## Phase 2: Raw Byte Archival (Ingesting HTML & PDF)

This phase downloads the untouched, original files and saves them locally so we never have to re-scrape RBI if our parsing code changes.

### Step 2.1: Checkpointing & Skip Check
* **In Simple Words:** Before downloading a circular, the script checks if it was already downloaded earlier. If it is already on disk, it skips it in 0 seconds without touching the internet.
* **Libraries Used:** 
  * `json`, `pathlib`
* **Methods / Functions Used:**
  * `checkpoint_file.exists()`: Checks if the checkpoint file exists.
  * `checkpoint.get(doc_id)['status'] == 'RAW_STORED'`: Verifies if the file was successfully saved.
  * `html_path.stat().st_size > 0`: Verifies the saved file is not empty or corrupted.

---

### Step 2.2: Concurrency & Rate Limiting
* **In Simple Words:** Downloads multiple circulars at the same time using 2 to 3 worker threads, but adds a polite random delay between requests so RBI does not block our IP.
* **Libraries Used:** 
  * `concurrent.futures`, `time`, `random`
* **Methods / Functions Used:**
  * `ThreadPoolExecutor(max_workers=2)`: Launches 2 parallel worker threads.
  * `time.sleep(random.uniform(1.0, 2.0))`: Waits 1 to 2 seconds before each request to avoid hitting RBI's rate limit (`HTTP 429`).

---

### Step 2.3: Safe Two-Phase Download (Atomic Writes)
* **In Simple Words:** Streams data into a temporary file (`.tmp`) first. Once completely downloaded, renames it to its permanent name. If the internet cuts off mid-download, no broken 0-byte files remain.
* **Libraries Used:** 
  * `requests`, `pathlib`
* **Methods / Functions Used:**
  * `session.get(url, stream=True, timeout=30)`: Downloads large files in chunks without running out of memory.
  * `open(temp_path, 'wb').write(chunk)`: Writes data chunks to `<doc_id>.html.tmp` or `<doc_id>.pdf.tmp`.
  * `temp_path.rename(final_path)`: Atomically renames the file once complete.
* **Dual Format Rule:**
  * If the page has an attached PDF (`HTML_AND_PDF`), the script downloads **BOTH** the raw `.html` covering page and the attached `.pdf` document.

---

### Step 2.4: Telemetry & Human-Readable Size Logging
* **In Simple Words:** Measures the size of the saved files, converts the numbers into readable text (like `290 KB` or `1.76 MB`), and logs the result.
* **Libraries Used:** 
  * `pathlib`, `hashlib`, `json`
* **Methods / Functions Used:**
  * `path.stat().st_size`: Gets raw bytes.
  * Custom helper: Formats bytes into `"290 KB"` (if $< 1\text{ MB}$) or `"1.76 MB"` (if $\ge 1\text{ MB}$).
  * `hashlib.sha256(file_bytes).hexdigest()`: Generates a checksum to prove the file was not altered.
  * Writes report to `data/checkpoints/reports/<doc_id>.json`.

---

## Phase 3: Format Selection & Text Extraction (HTML vs PDF)

Now that the raw files are on disk, preprocessing begins. The first decision is: *Do we extract text from the HTML file or the PDF file?*

### Step 3.1: Evaluating Content Completeness
* **In Simple Words:** Some circulars have all their text on the HTML webpage. Others only have a 1-paragraph covering letter on the HTML page while the real 50-page regulation is in the attached PDF. We inspect both to decide which one has the real content.
* **Libraries Used:** 
  * `beautifulsoup4`, `pymupdf` (`fitz`)
* **Methods / Functions Used:**
  * `soup.get_text()`: Checks the character length of the HTML body.
  * If HTML text length is $< 2,000$ characters and contains phrases like *"enclosed herewith"* or *"refer to Annexure"*, the script marks the PDF as the primary document.
  * If the HTML contains the complete text, HTML is used because it has cleaner structural tags.

---

## Phase 4: Document Parsing & Structural Cleaning

This is where messy government documents are transformed into clean, structured data.

### Step 4.1: Removing Website Noise (HTML Chrome)
* **In Simple Words:** Cuts away the RBI website banners, headers, footers, print buttons, font-resizer icons, and side menus, leaving only the legal circular text.
* **Libraries Used:** 
  * `beautifulsoup4`
* **Methods / Functions Used:**
  * `soup.find('div', id='content_area')` or `soup.find('div', id='annual')`: Pinpoints the exact container of the circular.
  * `tag.decompose()`: Deletes scripts, styles, navigation bars, breadcrumb links, and accessibility controls from the DOM tree.

---

### Step 4.2: Handling Complex Tables (The JSON Matrix AST)
* **In Simple Words:** RBI tables have merged cells, multi-level headers, and shared dates that break standard Markdown. The script maps every cell's exact position before turning it into Markdown.
* **Libraries Used:** 
  * For HTML tables: `beautifulsoup4`
  * For PDF tables: `pdfplumber` (via `page.extract_tables()`)
* **Methods / Functions Used:**
  * Reading attributes: `cell.get('rowspan', 1)` and `cell.get('colspan', 1)`.
  * Grid Matrix Mapping: A 2D array coordinates rows and columns. Merged cells are filled with their parent category value so no cell is left blank.
  * Output Representation: Complex tables are converted into **Clean Semantic HTML (`<table>...</table>`)** embedded directly into the Markdown document, which preserves vertical and horizontal spans perfectly.

---

### Step 4.3: Sequential Image Mapping
* **In Simple Words:** Any flowcharts or organizational diagrams are saved, given sequence numbers (`img_001`), and given placeholder tags right between the paragraphs where they originally appeared.
* **Libraries Used:** 
  * `beautifulsoup4`, `pillow` (`PIL.Image`)
* **Methods / Functions Used:**
  * `soup.find_all('img')`: Finds all images in the document body.
  * Filtering: Discards images smaller than $50\text{px}$ (which are website icons/bullets).
  * Context Anchoring: Reads the sentence immediately before and after the image:
    * `preceding_text_snippet = img.find_previous('p').text[:150]`
    * `following_text_snippet = img.find_next('p').text[:150]`
  * Marker Replacement: Replaces the `<img>` tag with a clean marker:  
    `<!-- EMBEDDED_IMAGE: img_001 | alt: "organogram" -->`

---

### Step 4.4: Text & Paragraph Normalization
* **In Simple Words:** Fixes broken spaces, cleans weird characters, and formats regulatory headings.
* **Libraries Used:** 
  * `re`, `unicodedata`
* **Methods / Functions Used:**
  * `unicodedata.normalize('NFKD', text)`: Converts weird non-breaking spaces (`\xa0`) into normal spaces.
  * `re.sub(r'\s+', ' ', text)`: Removes accidental double spaces and trailing line breaks.
  * `re.sub(r'^(Paragraph \d+|Section \d+)', r'### \1', text)`: Converts regulatory paragraph numbers into clean Markdown headings (`###`).

---

## Phase 5: Markdown (.md) Synthesis & Storage

In the final phase, all pieces (metadata, legal headers, paragraphs, clean tables, and image markers) are assembled into a single `.md` file.

### Step 5.1: Frontmatter & Regulatory Warning Banner
* **In Simple Words:** Adds a standard header at the top of the file containing the circular number, date, subject, department, and a warning if the circular has been withdrawn.
* **Methods / Template:**
  ```markdown
  ---
  circular_id: "doc_rbi_circ_13738"
  rbi_reference_number: "RBI/2024-25/112 DOR.STR.REC.54/21.04.048/2024-25"
  date: "2026-03-15"
  department: "Department of Regulation"
  category: "Notifications"
  status: "ACTIVE"
  ---
  ```
  * *If Withdrawn:* Injects an alert callout at line 1:  
    `> [!WARNING] STATUS: WITHDRAWN. Withdrawn as per recommendations of RRA 2.0.`

---

### Step 5.2: Assembling the Full Document Body
* **In Simple Words:** Combines the metadata header, addressee line (*"To All Commercial Banks..."*), subject, paragraphs, embedded HTML tables, and signatory signature block in order.
* **Structure of the Output Markdown:**
  1. Frontmatter (Metadata block).
  2. Legal Title & Reference Number (`# Heading 1`).
  3. Addressee line (`**To All Scheduled Commercial Banks...**`).
  4. Core Body Paragraphs.
  5. Semantic Tables (`<table>...</table>`).
  6. Sequential Image Placeholders (`<!-- EMBEDDED_IMAGE: img_001 -->`).
  7. Official Signatory Block (`Yours faithfully, (Name), Chief General Manager`).

---

### Step 5.3: Atomic Markdown File Persistence
* **In Simple Words:** Saves the final Markdown text to disk using a `.tmp` file first to prevent partial file corruption.
* **Libraries Used:** 
  * `pathlib`
* **Methods / Functions Used:**
  * `Path('data/processed/markdown/doc_rbi_circ_13738.md.tmp').write_text(final_md, encoding='utf-8')`
  * `temp_file.rename('data/processed/markdown/doc_rbi_circ_13738.md')`
* **Verification:** The file now sits in `data/processed/markdown/`, completely readable, self-contained, and ready for vector chunking or LLM reading.

---

## Complete Summary Table of Libraries & Methods

| Phase | Step | Task | Python Libraries | Key Functions / Methods Used |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 1** | 1.1 | Web Requests | `requests` | `requests.Session()`, `session.get(url, timeout=30)` |
| | 1.2 | HTML Table Parsing | `beautifulsoup4` | `BeautifulSoup(html, 'html.parser')`, `soup.find_all('table')`, `tr.find_all('td')` |
| | 1.3 | Unique IDs & Manifest | `urllib.parse`, `json`, `pathlib` | `parse_qs(url)`, `json.dumps()`, `Path.write_text()` |
| **Phase 2** | 2.1 | Checkpoint Skip Check | `json`, `pathlib` | `Path.exists()`, `dict.get('status') == 'RAW_STORED'` |
| | 2.2 | Concurrency & Jitter | `concurrent.futures`, `time`, `random` | `ThreadPoolExecutor(max_workers=2)`, `time.sleep(random.uniform(1, 2))` |
| | 2.3 | Two-Phase Download | `requests`, `pathlib` | `session.get(stream=True)`, `file.write(chunk)`, `Path.rename()` |
| | 2.4 | Size & Telemetry | `pathlib`, `hashlib`, `json` | `Path.stat().st_size`, `hashlib.sha256()`, human-readable size formatter |
| **Phase 3** | 3.1 | Format Selection | `beautifulsoup4`, `pymupdf` (`fitz`) | `soup.get_text()`, text length check ($< 2000$ chars check for covering letter) |
| **Phase 4** | 4.1 | UI Chrome Removal | `beautifulsoup4` | `soup.find(id='content_area')`, `tag.decompose()` |
| | 4.2 | Complex Table Matrix | `beautifulsoup4`, `pdfplumber` | `tag.get('rowspan')`, `tag.get('colspan')`, `pdf.extract_tables()` |
| | 4.3 | Image Extraction | `beautifulsoup4`, `pillow` | `soup.find_all('img')`, `img.find_previous('p')`, `<!-- EMBEDDED_IMAGE -->` |
| | 4.4 | Text Normalization | `re`, `unicodedata` | `unicodedata.normalize('NFKD')`, `re.sub(r'\s+', ' ')` |
| **Phase 5** | 5.1 | Metadata Injection | string formatting / `yaml` | Formats YAML frontmatter, injects `> [!WARNING]` alert |
| | 5.2 | Markdown Assembly | Standard Python | Joins metadata + headings + paragraphs + tables + signatory |
| | 5.3 | Atomic Markdown Save | `pathlib` | `write_text(encoding='utf-8')`, `.tmp` rename to `<doc_id>.md` |
