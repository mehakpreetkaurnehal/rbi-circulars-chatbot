# Circular 13730 Extraction Benchmark & Method Comparison

An isolated, standalone evaluation workspace inside `experiments/circular_13730/` built to benchmark **five extraction approaches** on RBI Circular **13730**:

- **Target URL:** `https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13730&Mode=0`
- **Zero Impact on Main Codebase:** Nothing in root (`src/`, `data/`, `venv/`, `.env`, `requirements.txt`, or root ingestion scripts) is modified by this folder. Only the root `.env` file is read in read-only mode to load your API key pools.

---

## 1. Directory Layout

```text
experiments/circular_13730/
├── __init__.py
├── config.py                        # Isolated paths, .env key loaders, unified logger
├── key_manager.py                   # Thread-safe Gemini -> OpenRouter rotation & error classifier
├── requirements.txt                 # Isolated dependency list
├── 01_ingest_and_extract.py         # Fetch HTML + PDF + filtered images + HTML table snapshots
├── method_1_rapidocr.py             # Method 1: Lightweight CPU OCR (RapidOCR ONNX)
├── method_2_math_ocr.py             # Method 2: Specialized Math OCR (RapidLaTeXOCR / Pix2Tex ONNX)
├── method_3_tables_structured.py    # Method 3: Selectolax (Lexbor) + 2D HTML Grid + pdfplumber PDF tables
├── method_4_unified_vlm_api.py      # Method 4: Cloud Unified VLM (Gemini 2.5 Flash + OpenRouter failover)
├── method_5_local_ollama_vlm.py     # Method 5: Local Offline VLM (Ollama qwen2.5vl:3b)
├── compare_results.py               # Builds side-by-side outputs/COMPARISON_REPORT.md
├── .venv/                           # Isolated Python 3.12 virtual environment
├── local_models/ollama/             # Local LLM/VLM weights stored on D:\ (keeps C:\ clean)
├── raw_and_assets/
│   ├── html/circular_13730.html     # Scoped circular container HTML
│   ├── pdf/circular_13730.pdf       # Official attached RBI PDF
│   ├── images/13730_img_*.jpg       # Filtered circular images (logos/.gif excluded)
│   └── assets_manifest.json         # Manifest with dimensions, excluded log, and surrounding text
├── outputs/
│   ├── cache_vlm_api.json           # SHA-256 checkpoint cache for Cloud VLM calls
│   ├── cache_local_vlm.json         # SHA-256 checkpoint cache for Local Ollama VLM calls
│   ├── method_1_rapidocr.{json,md}
│   ├── method_2_math_ocr.{json,md}
│   ├── method_3_tables.{json,md}
│   ├── method_4_vlm_api.{json,md}
│   ├── method_5_local_vlm.{json,md}
│   └── COMPARISON_REPORT.md         # Master side-by-side comparison file
└── logs/
    └── circular_13730.log           # Execution telemetry for all steps (never prints API keys)
```

---

## 2. Environment & Dependency Setup (Windows PowerShell)

All commands below assume your working directory is `D:\rbi-circulars-chatbot`.

### Step A — Create and Populate Isolated Python Virtual Environment

```powershell
python -m venv experiments\circular_13730\.venv
.\experiments\circular_13730\.venv\Scripts\python.exe -m pip install --upgrade pip
.\experiments\circular_13730\.venv\Scripts\python.exe -m pip install -r experiments\circular_13730\requirements.txt
.\experiments\circular_13730\.venv\Scripts\python.exe -m pip check
```

**Dependency Notes:**
- `selectolax>=0.3.21`: Versions `1.0+` use the `Lexbor` C engine (`from selectolax.lexbor import LexborHTMLParser`) instead of the deprecated `Modest` backend.
- `rapid-latex-ocr>=0.0.9`: Pure-ONNX port of Pix2Tex (`LaTeXOCR`) pinning `numpy<2.0.0` (paired cleanly with `opencv-python==4.11.0.86` and `onnxruntime`) — runs on CPU without requiring PyTorch. On first initialization it caches `image_resizer.onnx`, `encoder.onnx`, `decoder.onnx`, and `tokenizer.json` inside `.venv\Lib\site-packages\rapid_latex_ocr\models`.

### Step B — Configure API Keys in Root `.env` (Key Rotation Ready)

`config.py` reads the root `.env` file (`D:\rbi-circulars-chatbot\.env`) without altering it:

```env
# Comma-separated Gemini API keys (Tier 1)
GEMINI_KEYS=key1,key2,key3,...

# Comma-separated OpenRouter API keys (Tier 2 automatic failover)
API_KEYS=sk-or-v1-...,sk-or-v1-...

# Optional model/endpoint overrides (defaults shown)
GEMINI_VLM_MODEL=gemini-2.5-flash
OPENROUTER_VLM_MODEL=google/gemini-2.5-flash
LOCAL_VLM_MODEL=qwen2.5vl:3b
OLLAMA_BASE_URL=http://localhost:11434
```

**How `key_manager.py` Handles Key Rotation Safely:**
1. Round-robin distributes requests across active `GEMINI_KEYS` (`gemini_key_1`, `gemini_key_2`, ... — raw keys are **never** written to logs or outputs).
2. Classifies failures before deciding action:
   - **`INVALID_KEY`** (`api_key_invalid`, `API key not valid`, `api key expired`, `401`, `403`): Marks that key slot `EXHAUSTED` and immediately rotates to the next valid key (checked *before* generic `400`, because Gemini returns `HTTP 400 INVALID_ARGUMENT` for invalid keys).
   - **`QUOTA_EXHAUSTED`** (`402`, `insufficient credits`, `daily limit`, `exhausted`): Marks slot `EXHAUSTED` and rotates.
   - **`RATE_LIMIT`** (`429`, `resource_exhausted`): Applies a `30s` cooldown and rotates.
   - **`TRANSIENT`** (`500`/`502`/`503`/`504`, timeout, connection error): Applies a `5s` cooldown and rotates.
   - **`BAD_REQUEST`**: Genuine payload `400` errors abort without burning healthy keys.
3. If every Gemini key is exhausted or cooling down, calls automatically fail over to the OpenRouter `API_KEYS` pool (`openrouter_key_1`, ...).
4. SHA-256 caching in `outputs/cache_vlm_api.json` prevents re-paying tokens when re-running after a partial interruption.

---

## 3. Local LLM / VLM Setup (Ollama + `qwen2.5vl:3b` on Drive `D:\`)

To run a 100% offline multimodal Vision-Language Model on hardware with `~4 GB` VRAM (e.g., GeForce GTX 1650) and `16 GB` system RAM:

1. **Install Ollama:**
   ```powershell
   winget install --id Ollama.Ollama --exact --silent --accept-source-agreements --accept-package-agreements
   ```
   *(Default install location: `%LOCALAPPDATA%\Programs\Ollama\ollama.exe`.)*

2. **Point `OLLAMA_MODELS` to `D:\` (avoids filling `C:\`):**
   ```powershell
   New-Item -ItemType Directory -Force -Path 'D:\rbi-circulars-chatbot\experiments\circular_13730\local_models\ollama' | Out-Null
   $env:OLLAMA_MODELS = 'D:\rbi-circulars-chatbot\experiments\circular_13730\local_models\ollama'
   ```

3. **Start the Ollama server (`127.0.0.1:11434`) and pull `qwen2.5vl:3b` (~3.2 GB):**
   ```powershell
   # Terminal 1 (keep running)
   $env:OLLAMA_MODELS = 'D:\rbi-circulars-chatbot\experiments\circular_13730\local_models\ollama'
   & "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" serve

   # Terminal 2
   $env:OLLAMA_MODELS = 'D:\rbi-circulars-chatbot\experiments\circular_13730\local_models\ollama'
   & "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" pull qwen2.5vl:3b
   & "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" list
   ```

---

## 4. Asset & `.gif` / Logo Exclusion Logic (`01_ingest_and_extract.py`)

When fetching `Id=13730&Mode=0`:
1. **Container Scoping:** Parses strictly inside `<div id="doublescroll">` (fallback `#NotificationUser` / `table.tablebg`), ignoring outer RBI site headers, navigation bars, *Beti Bachao*, Ashoka emblem, and *Swachh Bharat* site graphics.
2. **Session-Authenticated PDF Fetch:** Acquires F5 session cookies from `NotificationUser.aspx` and downloads the official PDF using `Referer` + `Accept: application/pdf,*/*`, verifying `%PDF` magic bytes.
3. **UI Icon & Logo Filter:** Excludes any `<img>` matching:
   - empty `src`
   - `.gif` URLs (e.g., `../Images/pdf.gif`)
   - download buttons inside `<a id="APDF_...">`
   - Chrome/logo keywords (`utkarsh`, `accessibility`, `beti`, `swachh`, `ashoka`, `emblem`, `spacer`)
   - micro-badges where **both** `width < 45` and `height < 45` pixels (carefully preserving slim horizontal equations such as `207x45` px).
4. **Context Grounding:** Saves each remaining image sequentially (`13730_img_01.jpg` ... `13730_img_NN.jpg`) together with preceding and following text snippets and leaf HTML `<table>` snapshots in `raw_and_assets/assets_manifest.json`.

---

## 5. Step-by-Step Execution Commands

Run scripts in order using the isolated `.venv` interpreter:

```powershell
$py = '.\experiments\circular_13730\.venv\Scripts\python.exe'

# Step 1: Download HTML, PDF, and filtered circular images + manifest
& $py experiments\circular_13730\01_ingest_and_extract.py

# Step 2: Method 1 — Lightweight CPU ONNX OCR baseline (RapidOCR)
& $py experiments\circular_13730\method_1_rapidocr.py

# Step 3: Method 2 — Specialized Math Formula OCR (RapidLaTeXOCR / Pix2Tex ONNX)
& $py experiments\circular_13730\method_2_math_ocr.py

# Step 4: Method 3 — Deterministic HTML 2D Grid + Selectolax vs BS4 + pdfplumber PDF tables
& $py experiments\circular_13730\method_3_tables_structured.py

# Step 5: Method 4 — Cloud Unified VLM (Gemini 2.5 Flash + OpenRouter Key Rotation)
& $py experiments\circular_13730\method_4_unified_vlm_api.py

# Step 6: Method 5 — Local Offline VLM via Ollama (ensure `ollama serve` is running)
& $py experiments\circular_13730\method_5_local_ollama_vlm.py

# Step 7: Build Side-by-Side Comparison Report
& $py experiments\circular_13730\compare_results.py
```

---

## 6. How to Validate & Select Methods

Open `experiments/circular_13730/outputs/COMPARISON_REPORT.md` and inspect:
1. **Section 1 — Executive Scorecard:** Compare execution time, API token cost (`$0.00` for Methods 1, 2, 3, and 5 vs Cloud VLM cost for Method 4), HTML parser speed (`Selectolax` vs `BeautifulSoup4`), excluded non-circular images, and key-rotation telemetry.
2. **Section 2 — HTML & PDF Table Comparison:** Compare deterministic 2D grid unfolding (`Method 3`) against VLM semantic table normalization (`Method 4`) on merged `rowspan`/`colspan` tables (`13730_tbl_01`, `13730_tbl_02`).
3. **Section 3 — Image-by-Image Comparison:** Inspect each of the extracted images alongside its thumbnail across all four structural categories:
   - **Plain text blocks** (OCR vs VLM spacing/hyphenation fidelity)
   - **Standalone equations** (`RapidOCR` vs `RapidLaTeXOCR` vs Local VLM vs Cloud VLM)
   - **Dense multi-paragraph math & prose blocks** (where single-formula `max_dims=[672, 192]` degrades and Cloud vs Local VLM clause completeness differs)
   - **Tables with embedded math formulas** (grid structure + inline LaTeX cell accuracy)

Audit execution traces anytime in `experiments/circular_13730/logs/circular_13730.log`.

---

## 7. Observed Benchmark Summary on Circular `13730`

Ingestion extracted **38 images** (classified by Method 4 as `31` `mixed_text_and_formulas`, `3` `standalone_formula`, `3` `table_with_formulas`, `1` `plain_text`), **2 HTML tables** (`13730_tbl_01`, `13730_tbl_02`), and **83 PDF pages**, while filtering out `../Images/pdf.gif` and external site header logos.

| Method | Engine / Model | Time | Cost | Observed Result & Takeaways |
| :--- | :--- | :--- | :--- | :--- |
| **Method 1** | `RapidOCR` (ONNX CPU) | `138.85s` | `$0.00` | `38/38 OK`. Usable on plain English text (with minor dropped spaces), but mangles fractions, `\delta` (`8`), and tables (`13730_img_02` -> `A}xvu`). |
| **Method 2** | `RapidLaTeXOCR` (Pix2Tex ONNX) | `927.27s` | `$0.00` | `38/38 OK`. Fast & accurate on cropped standalone equations (`13730_img_02` in `0.219s`, `13730_img_27` `\sqrt` fraction in `2.235s`), but hallucinates/slows on dense multi-line images and tables (`13730_img_23` took `95.992s`). |
| **Method 3** | `Selectolax` (`Lexbor`) + 2D Grid + `pdfplumber` | `<0.1s` HTML / `6.87s` PDF | `$0.00` | `Selectolax` parsed HTML in `<0.001 ms` vs `BS4` `51.088 ms`. Deterministic 2D grid matched `Table 1`, duplicated `colspan="2"` on `Table 2` (`Asset Class \| Asset Class`), and `pdfplumber` detected `28` PDF bordered boxes (including 1-column text frames). |
| **Method 4** | Unified VLM (`gemini-2.5-flash` + key rotation) | `123.09s` initial (`14.72s` warm repair) | `$0.04593` (`56,664` in + `11,574` out tok) | `38/38` images + `2/2` HTML tables cleanly extracted with exact inline/block LaTeX, clean GFM formula-tables (`13730_img_24`), and semantic deduplication of merged HTML `colspan="2"` headers (`13730_tbl_02`). |
| **Method 5** | Local Ollama (`qwen2.5vl:3b` Q4_K_M on GTX 1650) | `1025.87s` | `$0.00` | `37/38 OK` (`13730_img_36` returned HTTP `500`). Accurate on basic equations (`13730_img_02`), but omitted definitions `(i)-(iii)` on `13730_img_01`, dropped `\sqrt` on `13730_img_27`, and hit a newline repetition loop (`116.19s`) on formula-table `13730_img_24`. |

