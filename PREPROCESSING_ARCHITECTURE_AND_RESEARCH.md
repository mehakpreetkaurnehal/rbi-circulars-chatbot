# Preprocessing Architecture & Research: Image, Table, and HTML Decomposition

**Author:** Deep Research & Document AI Engineering  
**Scope:** RBI Circulars Corpus Preprocessing (Active Notifications + Withdrawn Circulars)  
**Objective:** Honest evaluation of preprocessing sequence, modular design, image extraction & storage strategies, agent-based table handling, and concrete next steps.

---

## 1. Honest Critical Review: Is Your Mental Model in Sequential Order?

To be completely honest and direct: **Your conceptual ideas are spot on, but your listed steps are currently out of order.**

Here is why:
- You cannot **"save images"** or **"map images to circular positions"** before you have **parsed and isolated the HTML circular body** from the rest of the web clutter.
- You cannot **"decide on table strategies"** in isolation before you know whether a given circular actually contains tables, what kind of tables they are (simple vs complex merged), and where they sit relative to the text.
- If you process images first, tables second, and text third without a unified document model, you end up with disconnected files that cannot be re-anchored into a coherent narrative for the LLM.

### The Correct Industry-Standard Modular Sequence (ETL Pipeline)

```mermaid
flowchart TD
    subgraph Phase 1: DOM Isolation & Hygiene (Step 1 - NEXT STEP)
        A["Raw Stored HTML (#doublescroll / #NotificationUser)"] --> B["DOM Clean-Room Parser"]
        B --> C["Filter Out UI Noise (&lt;img src='pdf.gif'&gt;, headers, print scripts)"]
        B --> D["Identify Document Element Tree (Paragraphs, Tables, Images)"]
    end

    subgraph Phase 2: Structural Decomposition & Multi-Modal Extraction (Step 2)
        D --> E["Extract Substantive Images with DOM Path Anchor"]
        D --> F["Extract Table Containers with DOM Path Anchor"]
        D --> G["Extract Linear Text Blocks with Positional IDs"]
    end

    subgraph Phase 3: Specialized Transformation Workers (Step 3 - Modular)
        E --> H["Image Worker: Save to Disk + Vision LLM Captioning"]
        F --> I["Table Worker: Deterministic Parser OR Agent-Based Reasoner"]
    end

    subgraph Phase 4: Document Re-Assembly with In-Line Anchoring (Step 4)
        G & H & I --> J["Interleaved Master Markdown / Canonical Document"]
        J --> K["[FIGURE_ANCHOR: id='img_01' | Caption='...']<br/>[TABLE_BLOCK: id='tbl_01' | Markdown + JSON Summary]"]
    end

    subgraph Phase 5: Chunking & Vectorization (Step 5 - Downstream)
        K --> L["Context-Aware Semantic Chunking for RAG"]
    end
```

---

## 2. Core Question 1: Do You Need to Exclude Extra Content from HTML First?

### **Yes, Absolutely.**
In any robust ETL pipeline, **DOM Isolation and Noise Filtering MUST be the first step of preprocessing.**

#### Why?
When inspecting the raw stored files (e.g. `notification_12761.html` or `notification_13730.html`):
1. **The UI Icon Trap:** There are **646 `<img>` tags** across the active notifications. **600 of them (93%) are simply `../Images/pdf.gif`**—a tiny $16 \times 16$ pixel icon next to the "Download PDF" button.
2. If you blindly extract all images without container isolation and filtering, you will flood your storage and LLM context with hundreds of copies of the word "PDF" or red icon graphics.
3. Only **46 images across the active corpus** are legitimate informational diagrams (hosted at `https://www.rbi.org.in/scripts/images/...jpg`).

#### The Exact Clean-Room Rule:
1. Target strictly the circular body container (`#doublescroll` or `#NotificationUser`).
2. Scan all `<img>` tags inside the container:
   - If `src` contains `pdf.gif` or image dimensions are $< 50 \times 50\text{ px}$ $\rightarrow$ **Discard immediately**.
   - If `src` is hosted under `/scripts/images/` or represents an informational chart $\rightarrow$ **Keep, extract, and anchor**.

---

## 3. Core Question 2: Methods to Store Images (Comparison & Trade-offs)

You asked: *"Do we save the image as is or is there another method?"*

There are **5 distinct engineering methods** to store images for document retrieval. Below is an honest comparison:

| Storage Method | How It Works | Pros | Cons | Verdict / Recommendation |
| :--- | :--- | :--- | :--- | :--- |
| **Method 1: Raw Binary on Disk (As-Is)** | Download original `.jpg`/`.png` to `data/notifications/images/<circ_id>_<idx>.<ext>`. Save file path in DB. | 100% original fidelity; zero re-encoding loss; trivial to implement. | Inconsistent file formats, color spaces, and bloated file sizes for uncompressed scans. | **Good baseline, but incomplete for LLMs.** |
| **Method 2: Standardized Optimized Binary (WebP)** | Re-encode all extracted images to `.webp` with standardized quality (85%) and max bounding box ($1200\text{ px}$). | 40–60% disk space savings; uniform format; fast loading in frontend chat apps. | Requires image conversion dependency (`Pillow`). | **Best physical file storage method on disk.** |
| **Method 3: Base64 String in Database** | Convert image bytes into base64 text and store directly in SQLite column. | Self-contained single file; no broken local paths if DB is moved. | **Bloats database size by 33%**; exhausts SQLite memory; causes massive RAM consumption when querying text. | **Strongly NOT Recommended** (Your DB is already 201 MB; Base64 will balloon it to >1 GB). |
| **Method 4: Vector-Only Embedding** | Pass image through CLIP/SigLIP to generate image vector embeddings without saving text. | Cross-modal image-to-text search. | LLMs cannot "read" or explain the numbers inside charts from pure vectors; hallucinations. | Ineffective for regulatory compliance auditing. |
| **Method 5: Dual Hybrid Storage (The Industry Gold Standard)** | **1.** Save optimized `.webp` file on disk.<br>**2.** Run a lightweight Vision LLM (e.g. Gemini 1.5 Flash) to generate a **structured markdown caption** (describing axes, flow steps, numbers).<br>**3.** Store the caption directly in the text stream at the image anchor point. | **100% text-searchable via standard RAG**; LLM can answer regulatory questions about diagrams; original image can be rendered to the user in the chatbot UI. | Requires an initial 1-time Vision LLM pass. | **RECOMMENDED BEST PRACTICE.** |

---

## 4. Core Question 3: How to Map Images to the Correct Position in the Circular

Positional mapping must be **deterministic and reproducible**.

### Algorithm: DOM Token Replacement
1. Locate the valid `<img>` tag in the BeautifulSoup DOM tree.
2. Generate a deterministic anchor ID:
   $$\text{Anchor ID} = \text{doc\_id} + \text{"\_fig\_"} + \text{index}$$
   *(Example: `doc_rbi_notif_13730_fig_01`)*.
3. Download the image and save to: `data/notifications/images/13730_fig_01.webp`.
4. Replace the `<img>` tag in the DOM with a semantic anchor block:
   ```markdown
   [[IMAGE_REF: id="doc_rbi_notif_13730_fig_01" path="data/notifications/images/13730_fig_01.webp" alt="Process flow for outward remittance under LRS"]]
   ```
5. When the document text is extracted, this anchor block stays **naturally and precisely located** between the preceding paragraph and succeeding paragraph.

---

## 5. Core Question 4: Table Decision-Making Strategies & Agent-Based Methods

Tables in RBI circulars are notoriously complex: they contain nested headers, merged cells (`rowspan` and `colspan`), footnotes, and multi-tier regulatory ratios (e.g., Basel III Capital tables, Risk-Weight schedules).

### 5.1 What are all possible ways to store Table Information?

| Table Storage Format | How It Works | Strengths | Weaknesses | Best Fit For |
| :--- | :--- | :--- | :--- | :--- |
| **1. Raw HTML (`<table>`)** | Keep `<table class="tablebg">...</table>` as raw HTML inside the markdown text. | Lossless. Preserves every `rowspan`, `colspan`, and CSS border perfectly. | Extremely token-heavy for LLMs; LLMs often fail to parse column alignments when merged cells exist. | Archival & visual web rendering only. |
| **2. Markdown Table (`\| col1 \| col2 \|`)** | Convert `<tr><td>` to Markdown pipe syntax. | Highly readable for LLMs; very low token overhead; native markdown support. | **Catastrophically breaks** when cells have `rowspan` or `colspan` (cells shift right, corrupting columns). | Simple flat tables (no merged cells). |
| **3. Structured Row-Wise JSON** | Convert table into list of key-value objects: `[{"Category": "Commercial Banks", "Ratio": "9%"}]`. | Perfect for exact programmatic filtering, SQL queries, and deterministic lookup. | Destroys hierarchical multi-level headers (e.g., Parent Header: "Tier 1", Child Headers: "CET1", "AT1"). | Relational database storage / Tabular RAG. |
| **4. Dual Narrative + Matrix Format** | A Markdown table preceded by a 2-sentence natural language summary explaining what the table regulates. | Highest retrieval score; vector search matches both textual queries and tabular lookups. | Requires an LLM or Agent to generate the narrative summary. | Production RAG systems. |

---

### 5.2 Can We Include an Agent-Based Method for Tables?

**YES.** In fact, using a **Table-Reasoning Agent** is the current state-of-the-art approach for financial and regulatory compliance documents.

#### What are the Requirements for Table Processing?
1. **Header Context Inheritance:** If a table has a top header *"Minimum Capital Requirements"* and sub-headers *"CET 1"*, *"Tier 1"*, the cell under *"CET 1"* must inherit the parent context: `"Minimum Capital Requirements -> CET 1"`.
2. **Row Atomic Integrity:** Chunking algorithms must never slice a table across rows. A chunk must contain the full table or full row sets with headers repeated.
3. **Footnote Binding:** Tables in RBI circulars frequently end with asterisks (`*`, `**`) referencing exemptions at the bottom. These must be tied to the table block, not lost in the next paragraph.

---

### 5.3 Step-by-Step Architecture for an Agent-Based Table Worker

Instead of using an expensive LLM agent for every single table, use a **Dual-Stage Router (Deterministic Classifier + Agent Specialist)**:

```mermaid
flowchart TD
    A["Extracted &lt;table&gt; Block"] --> B{"Complexity Classifier (Deterministic)"}
    
    B -- "Simple Flat Table<br/>(No rowspan, No colspan, &lt; 10 rows)" --> C["Fast Deterministic Worker<br/>(BeautifulSoup / Pandas -> Markdown)"]
    
    B -- "Complex Table<br/>(rowspan > 1, colspan > 1, nested headers, footnotes)" --> D["Table Reasoning Agent"]
    
    subgraph Table Reasoning Agent Pipeline
        D --> E["Step 1: Header Normalization & Cell Unfolding"]
        E --> F["Step 2: Generate Canonical Markdown Matrix"]
        E --> G["Step 3: Extract Footnotes & Bind to Cells"]
        E --> H["Step 4: Generate Executive Table Summary (3-4 bullet points)"]
    end
    
    C --> I["Unified Table Object: [TABLE_BLOCK: id='tbl_01']"]
    F & G & H --> I
```

#### Detailed Steps the Agent Executes:
- **Step 1 (Inspection):** The Agent reads the raw `<table>` HTML and checks for `rowspan` and `colspan`.
- **Step 2 (Cell Unfolding):** If Row 1 spans 3 rows, the agent fills the spanning value into all 3 rows so every data cell has a complete `(Row Name, Column Name, Value)` tuple.
- **Step 3 (Dual Output Generation):** The Agent outputs two assets:
  1. A clean, valid Markdown matrix.
  2. A natural language summary:
     > *"Table 2 outlines the Risk Weights for commercial bank exposures. Commercial real estate carries a 150% risk weight, residential housing carries a 75% risk weight, and sovereign exposures carry 0%."*
- **Step 4 (In-line Insertion):** The output is wrapped in a structured tag and placed back into the circular text stream.

---

## 6. Which Step Do You Need to Continue With NEXT, and Why?

### The Immediate Next Step:
> **Step 2.1: DOM Isolation, Image Filtering & Positional Tagging Module**

#### Why this step must be done first:
1. **It establishes ground truth:** You cannot save images or parse tables until you have isolated them from the DOM and known their surrounding text.
2. **It eliminates 93% of the noise upfront:** Filtering out the 600 `pdf.gif` icons immediately cleans your dataset before any downloading or AI processing happens.
3. **It guarantees 100% modularity:** If you later decide to change how tables are converted (e.g. switching from Markdown to an Agent), your document text and image positions remain completely unaffected because they are linked via immutable anchor tags (`[[IMAGE_REF: ...]]` and `[[TABLE_REF: ...]]`).

---

## 7. Comparative Roadmap & Alternatives

| Phase | Recommended Primary Approach | Alternative Approach (Fallback) | Trade-Off / Why Primary is Better |
| :--- | :--- | :--- | :--- |
| **1. HTML Isolation** | Target `#doublescroll` / `#NotificationUser` and strip `pdf.gif`. | Process raw HTML directly without stripping. | Alternative bloats text with navigation menus and 600 fake image references. |
| **2. Image Storage** | Optimized `.webp` on disk + Vision LLM Caption in text. | Save `.jpg` as-is with no caption. | Without captions, vector search cannot retrieve diagrams; the chatbot remains blind to visual flows. |
| **3. Table Extraction** | Router: Fast Pandas for simple tables + Agent for merged tables. | Use LLM Agent for all tables. | Router saves 80% of API cost and runs 10x faster; simple tables do not need an LLM. |
| **4. In-Line Mapping** | Semantic DOM token replacement (`[[IMAGE_REF:...]]`). | Separate text file and separate image folder with no links. | Decoupled files lose the exact paragraph where the chart was referenced. |

---

## 8. Summary Checklist Before Any Implementation

- [x] **Raw Archival Completed:** 605 active circulars and 10,800 withdrawn records safely stored.
- [ ] **Next Action:** Build `preprocess_html.py` in test mode on a 5-circular slice.
- [ ] **Rule 1:** Strip `pdf.gif` icons and keep only real diagram URLs.
- [ ] **Rule 2:** Detect tables and classify them as `SIMPLE` or `COMPLEX`.
- [ ] **Rule 3:** Inject `[[IMAGE_REF]]` and `[[TABLE_REF]]` positional anchors into the text stream.
- [ ] **Rule 4:** Keep code completely modular with zero modifications to raw archival tables.
