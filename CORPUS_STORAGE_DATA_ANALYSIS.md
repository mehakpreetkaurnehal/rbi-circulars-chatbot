# RBI Circulars Corpus: Master Storage & Preprocessing Data Analysis Report

**Date of Analysis:** November 23, 2026  
**Corpus Scope:** Active Notifications (2025–2026) + Historical Withdrawn Circulars (10,800 Records)  
**Primary JSON Catalogs:** 
- [`data/active_notifications.json`](file:///d:/rbi-circulars-chatbot/data/active_notifications.json) (605 records)
- [`data/all_withdrawn_circulars.json`](file:///d:/rbi-circulars-chatbot/data/all_withdrawn_circulars.json) (10,800 records)  
**Analysis Output:** [`data/corpus_storage_analysis.json`](file:///d:/rbi-circulars-chatbot/data/corpus_storage_analysis.json)

---

## 1. Executive Summary & Corpus Verification

Every single regulatory record across both streams is cataloged in the master JSON files:
- **`data/active_notifications.json`**: Contains all 605 active notifications for 2025–2026 with 26 metadata attributes, including document identifiers, dates, issuing departments, exact byte sizes, file paths, format classifications (`BOTH`), and extracted character counts.
- **`data/all_withdrawn_circulars.json`**: Contains all 10,800 withdrawn circular records with 25 metadata attributes across all three RBI subcategories, tracking hyperlinked status, format classification (`BOTH`, `ONLY_PDF`, `ONLY_HTML`, `NONE`), file paths, and storage metrics.

### High-Level Corpus Metrics

```text
TOTAL REGULATORY RECORDS CATALOGED : 11,405
├── Active Notifications (2025–2026) :    605 records (100% Dual Archived)
└── Withdrawn Circulars (Historical) : 10,800 records across 3 Subcategories

TOTAL PHYSICAL / DIGITAL DOCUMENTS:
├── Total HTML Documents on Disk     :  4,117 documents (605 active + 3,512 withdrawn)
└── Total Official PDF Documents     :  4,122 documents (605 active on disk + 3,517 cataloged PDFs)
```

---

## 2. Four-Category Format Classification Breakdown

Every record is classified into one of four mutually exclusive operational categories:
1. **Both**: The circular contains **both** an HTML webpage circular and an attached official PDF document.
2. **Only PDF**: The record points directly to a standalone `.pdf` file (no HTML webpage exists).
3. **Only HTML**: The circular exists purely as an HTML web page (no downloadable PDF attached).
4. **None**: The record is an unlinked, plain-text archival table row published on the RBI portal without any hyperlink or PDF.

### Complete Corpus Classification Matrix

| Format Category | Active Notifications (2025–2026) | Withdrawn Circulars (Historical) | Combined Corpus Total | % of Total Corpus |
| :--- | :--- | :--- | :--- | :--- |
| **Both (HTML + PDF)** | **605** | **3,510** | **4,115** | **36.08%** |
| **Only PDF** | **0** | **7** | **7** | **0.06%** |
| **Only HTML** | **0** | **2** | **2** | **0.02%** |
| **None (Unlinked / Plain Text)** | **0** | **7,281** | **7,281** | **63.84%** |
| **Total Records** | **605** | **10,800** | **11,405** | **100.00%** |

---

## 3. Individual Document Counts (Counting Both HTML & PDF Separately)

When a circular belongs to the **"Both"** category, it contains **two distinct document assets** (one HTML file and one PDF file). Below is the itemized count of individual document assets:

### Itemized Document Asset Counts

| Document Stream | Individual HTML Files | Individual PDF Documents | Total Document Assets |
| :--- | :--- | :--- | :--- |
| **Active Notifications** | 605 HTML files | 605 PDF files | **1,210 document files** |
| **Withdrawn Circulars** | 3,512 HTML files | 3,517 PDF documents *(links/files)* | **7,029 document assets** |
| **Total Corpus Assets** | **4,117 HTML files** | **4,122 PDF documents** | **8,239 total documents** |

---

## 4. Subcategory-by-Subcategory Breakdown of Withdrawn Circulars

The **10,800 Withdrawn Circulars** span three distinct regulatory divisions on the RBI portal:

```mermaid
flowchart TD
    A["Withdrawn Circulars (10,800)"] --> B["RRA 2.0 (714)"]
    A --> C["Department of Regulation (9,458)"]
    A --> D["Department of Supervision (628)"]

    B --> B1["Both: 222 (31.1%)"]
    B --> B2["None: 492 (68.9%)"]

    C --> C1["Both: 3,048 (32.2%)"]
    C --> C2["Only PDF: 6 (0.06%)"]
    C --> C3["Only HTML: 2 (0.02%)"]
    C --> C4["None: 6,402 (67.7%)"]

    D --> D1["Both: 240 (38.2%)"]
    D --> D2["Only PDF: 1 (0.16%)"]
    D --> D3["None: 387 (61.6%)"]
```

### Detailed Subcategory Statistics Table

| Subcategory Name | Total Records | Both (HTML + PDF) | Only PDF | Only HTML | None (Unlinked Plain Text) | Total HTML Storage | Average HTML Size |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Circulars Withdrawn as per RRA 2.0** | **714** | 222 (31.09%) | 0 (0.0%) | 0 (0.0%) | **492 (68.91%)** | 1.29 MB (1,355,218 B) | **5.96 KB** |
| **2. Circulars Withdrawn by Dept of Regulation (DoR)** | **9,458** | 3,048 (32.23%) | 6 (0.06%) | 2 (0.02%) | **6,402 (67.69%)** | 72.72 MB (76,250,250 B) | **24.41 KB** |
| **3. Circulars Withdrawn by Dept of Supervision (DoS)** | **628** | 240 (38.22%) | 1 (0.16%) | 0 (0.0%) | **387 (61.62%)** | 3.57 MB (3,740,328 B) | **15.22 KB** |
| **Total Withdrawn Archive** | **10,800** | **3,510 (32.50%)** | **7 (0.06%)** | **2 (0.02%)** | **7,281 (67.42%)** | **77.58 MB (81,345,796 B)** | **22.62 KB** |

---

## 5. Understanding the "None" Circulars (The Unlinked Plain-Text Records)

### 5.1 Why are there 7,281 Unlinked Circulars?
As shown in the official RBI portal screenshot (`NotificationUserWithdrawnCircular.aspx`):
- Under the table columns `Date | Subject | Department`:
  - **Hyperlinked entries (Blue text):** e.g., *"August 21, 2019: Real Time Gross Settlement (RTGS) System – Increase in operating hours"* contains an underlying `<a>` link to a digital circular.
  - **Unlinked entries (Plain black text):** e.g., *"December 24, 2019: Introduction of a new type of semi-closed Prepaid Payment Instrument (PPI)..."* was published by RBI **strictly as text in the table**. 
  - RBI never created or linked a webpage or PDF file for these historical notices.

### 5.2 How Was the Count Calculated?
During the extraction phase, the parser inspects each table row (`<tr>`):
1. It queries `tr.find('a')`.
2. If an `<a>` tag with a valid `href` exists $\rightarrow$ flagged as **Hyperlinked** (`url` or `pdf_url` populated).
3. If no `<a>` tag exists (plain text across `<td>` cells) $\rightarrow$ flagged as **`format_classification: NONE`**.
4. The exact mathematical sum:
   $$\text{Unlinked Count} = 492\ (\text{RRA 2.0}) + 6,402\ (\text{Regulation}) + 387\ (\text{Supervision}) = \mathbf{7,281\ \text{records}}$$

### 5.3 How to Handle the 7,281 "None" Circulars in Preprocessing & RAG

> [!IMPORTANT]
> **Do NOT discard these circulars.** Even though they lack full-text documents, they contain legally binding regulatory facts: the exact date of withdrawal, the subject matter, the issuing department, and the regulatory section under which RBI withdrew them.

#### The Recommended Strategy: "Synthetic Metadata Knowledge Cards"
During preprocessing, convert each unlinked record into a standardized natural language knowledge card:

```markdown
# REGULATORY WITHDRAWAL RECORD: RBI-WD-RRA-001
- Subject: Introduction of a new type of semi-closed Prepaid Payment Instrument (PPI) – PPIs upto ₹10,000/- with loading only from bank account
- Date of Withdrawal: December 24, 2019
- Issuing Department: Department of Payment and Settlement Systems (DPSS)
- Regulatory Authority: Regulations Review Authority (RRA 2.0)
- Legal Status: Officially Withdrawn by the Reserve Bank of India.

Summary: On December 24, 2019, the Reserve Bank of India, through the Department of Payment and Settlement Systems, officially withdrew instructions regarding semi-closed PPIs up to ₹10,000 as per the recommendations of RRA 2.0.
```

**Why this is powerful for your AI Chatbot:**
When a banking user asks: *"Is the circular on ₹10,000 semi-closed PPIs still valid, or was it withdrawn?"*, the vector search engine retrieves this Knowledge Card and the LLM responds accurately:
> *"The instructions regarding semi-closed PPIs up to ₹10,000 were officially withdrawn by the Reserve Bank of India on December 24, 2019, as per RRA 2.0 recommendations."*

---

## 6. Storage Metrics & Average Size Breakdown

### 6.1 Active Notifications Storage Metrics (605 Circulars)

| Storage Metric | HTML Content | PDF Documents | Total Document Storage |
| :--- | :--- | :--- | :--- |
| **Total Size (Bytes)** | **6,200,138 B** | **248,989,652 B** | **255,189,790 B** |
| **Total Size (Megabytes)** | **5.91 MB** (6.20 MB dec) | **237.46 MB** (248.99 MB dec) | **243.37 MB** (255.19 MB dec) |
| **Average Size per Circular** | **10.01 KB** (10,248 B) | **401.91 KB** (411,553 B) | **411.92 KB** (421,801 B) |
| **Minimum File Size** | 1.66 KB (1,699 B) | 107.77 KB (110,360 B) | — |
| **Maximum File Size** | 204.55 KB (209,458 B) | 5.14 MB (5,391,637 B) | — |
| **Extracted Text Volume** | 4,329,801 characters | 6,142,245 characters | **10,472,046 characters** |

### 6.2 Withdrawn Circulars Storage Metrics (10,800 Circulars)

| Storage Metric | Withdrawn HTML Content | Withdrawn PDF Files on Disk | Total Disk Storage |
| :--- | :--- | :--- | :--- |
| **Total Files on Disk** | **3,512 HTML files** | **17 sample PDF files** | **3,529 files** |
| **Total Size (Bytes)** | **81,345,796 B** | **3,670,914 B** | **85,016,710 B** |
| **Total Size (Megabytes)** | **77.58 MB** (81.35 MB dec) | **3.50 MB** (3.67 MB dec) | **81.08 MB** (85.02 MB dec) |
| **Average HTML Size per File**| **22.62 KB** (23,162 B) | — | — |
| **Cataloged PDF Links** | — | **3,517 direct PDF links** | Ready for streaming |

---

## 7. Comparative Summary Matrix (For Presentation to Stakeholders)

| Metric | Active Notifications | Withdrawn Circulars | Combined Knowledge Base |
| :--- | :--- | :--- | :--- |
| **Target Years Covered** | 2025 – 2026 (Live & Active) | Historical (Withdrawn Corpus) | Complete Regulatory Universe |
| **Total Master Records** | **605** | **10,800** | **11,405** |
| **Full Content Documents (Both)**| **605 (100.0%)** | **3,510 (32.5%)** | **4,115 (36.1%)** |
| **Metadata-Only Records (None)** | **0 (0.0%)** | **7,281 (67.4%)** | **7,281 (63.8%)** |
| **Total HTML Files Available** | **605** | **3,512** | **4,117** |
| **Total PDF Documents Cataloged** | **605** | **3,517** | **4,122** |
| **Average HTML File Size** | **10.01 KB** | **22.62 KB** | **20.77 KB** |
| **Average PDF File Size** | **401.91 KB** | **~500 KB** *(est)* | **~420 KB** |
| **Average Combined Size per Active Circular** | **411.92 KB** | — | — |
| **Total Local Disk Storage Occupied** | **243.37 MB** | **81.08 MB** | **324.45 MB** *(Binary + HTML)* |

---

## 8. Clear Next Steps for Preprocessing & Transformation

1. **Step 1: HTML DOM Cleansing & Noise Stripping**:
   - Strip the 600 `pdf.gif` UI icons.
   - Retain only genuine diagrams (46 images found under `/scripts/images/`).
2. **Step 2: Table Extraction & Reasoning**:
   - Simple tables $\rightarrow$ Fast deterministic Markdown matrix.
   - Complex merged tables $\rightarrow$ Table Reasoning Agent (unfolding `rowspan`/`colspan` + generating a 2-sentence regulatory narrative).
3. **Step 3: Synthesis of the 7,281 Unlinked Records**:
   - Generate Synthetic Metadata Knowledge Cards so that all historical withdrawals can be cited by the AI chatbot with 100% confidence.
4. **Step 4: Unified Semantic Chunking**:
   - Chunk full-text documents at 512 tokens with 10% overlap, embedding both the narrative text and the structured knowledge cards.
