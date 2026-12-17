"""
========================================================================================
STEP 1: ISOLATED INGESTION & ASSET EXTRACTION (CIRCULAR 13730)
File: experiments/circular_13730/01_ingest_and_extract.py
========================================================================================
PURPOSE:
Fetches https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13730&Mode=0 directly
from RBI inside the isolated experiment folder:
1. Establishes RBI session cookies and downloads both pure HTML body and official PDF.
2. Strictly excludes website headers, Beti Bachao/Ashoka/RBI logos outside #doublescroll.
3. Strictly excludes UI .gif icons (pdf.gif) and micro-icons (<45x45px) while preserving
   all 38 mathematical equation / diagram .jpg images.
4. Saves images locally into raw_and_assets/images/ with exact before/after paragraph
   context, plus HTML table snapshots for Method 3 & Method 4 comparison.
"""

import io
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import pymupdf
import requests
from bs4 import BeautifulSoup, Tag
from PIL import Image

try:
    from .config import (
        ASSET_MANIFEST_PATH,
        HTTP_HEADERS,
        IMAGES_DIR,
        RAW_HTML_PATH,
        RAW_PDF_PATH,
        TARGET_CIRCULAR_ID,
        TARGET_URL,
        ensure_experiment_dirs,
        setup_logger,
    )
except ImportError:
    from config import (
        ASSET_MANIFEST_PATH,
        HTTP_HEADERS,
        IMAGES_DIR,
        RAW_HTML_PATH,
        RAW_PDF_PATH,
        TARGET_CIRCULAR_ID,
        TARGET_URL,
        ensure_experiment_dirs,
        setup_logger,
    )


def _is_excluded_image(img: Tag) -> Tuple[bool, str]:
    """Determines whether an HTML <img> tag is a UI .gif, download button, or logo."""
    src = (img.get("src") or "").strip().lower()
    if not src:
        return True, "empty_src"
    if src.endswith(".gif") or ".gif?" in src or "pdf.gif" in src:
        return True, "gif_icon_excluded"
    parent_a = img.find_parent("a")
    if parent_a and str(parent_a.get("id") or "").startswith("APDF_"):
        return True, "apdf_download_button"
    if any(k in src for k in ("utkarsh", "accessibility", "beti", "swachh", "ashoka", "emblem", "spacer")):
        return True, "logo_or_ui_chrome"
    return False, "candidate"


def _get_surrounding_text(img: Tag) -> Tuple[str, str]:
    """Finds nearest real text blocks before and after an inline image tag."""
    ancestors = set(img.parents)
    prev_text, next_text = "", ""

    for el in img.find_all_previous(["p", "li", "h1", "h2", "h3", "h4", "td", "blockquote"]):
        if el in ancestors:
            continue
        txt = " ".join(el.get_text(" ", strip=True).split())
        if txt:
            prev_text = txt[:320]
            break

    for el in img.find_all_next(["p", "li", "h1", "h2", "h3", "h4", "td", "blockquote"]):
        if el in ancestors:
            continue
        txt = " ".join(el.get_text(" ", strip=True).split())
        if txt:
            next_text = txt[:320]
            break

    return prev_text, next_text


def run_ingestion_and_extraction() -> Dict[str, Any]:
    """Fetches Id=13730 HTML + PDF + genuine images and writes assets_manifest.json."""
    ensure_experiment_dirs()
    logger = setup_logger()
    t0 = time.time()
    logger.info("=== STEP 1: Starting isolated ingestion for Circular %s ===", TARGET_CIRCULAR_ID)

    session = requests.Session()
    session.headers.update(HTTP_HEADERS)

    # 1. Fetch Circular Webpage (acquires F5 BIG-IP session cookies for PDF host)
    resp = session.get(TARGET_URL, timeout=30)
    resp.raise_for_status()
    full_soup = BeautifulSoup(resp.content, "html.parser")

    # 2. Scope strictly to circular container (excludes header logos, navbar, Beti Bachao)
    container = (
        full_soup.find("div", id="doublescroll")
        or full_soup.find("div", id="NotificationUser")
        or full_soup.find("table", class_="tablebg")
    )
    if not container:
        raise RuntimeError("Could not locate #doublescroll circular container on RBI page.")

    for s in container.find_all("script"):
        s.decompose()

    raw_container_html = str(container)
    RAW_HTML_PATH.write_text(raw_container_html, encoding="utf-8")
    logger.info("Saved isolated circular HTML container (%d bytes) -> %s", len(raw_container_html), RAW_HTML_PATH.name)

    # 3. Extract & download genuine attached PDF using session Referer header
    pdf_url = ""
    pdf_size_label = ""
    for a in container.find_all("a"):
        href = (a.get("href") or "").strip()
        if ".pdf" in href.lower() and "notification/pdfs" in href.lower():
            pdf_url = urljoin(TARGET_URL, href)
            parent_txt = a.parent.get_text(" ", strip=True) if a.parent else ""
            m_sz = re.search(r"\((\d+\s*[kmb]+)\)", parent_txt, re.IGNORECASE)
            if m_sz:
                pdf_size_label = m_sz.group(1)
            break

    pdf_pages = 0
    if pdf_url:
        pdf_resp = session.get(
            pdf_url,
            headers={"Referer": TARGET_URL, "Accept": "application/pdf,*/*"},
            timeout=35,
        )
        if pdf_resp.status_code == 200 and pdf_resp.content.startswith(b"%PDF"):
            RAW_PDF_PATH.write_bytes(pdf_resp.content)
            doc = pymupdf.open(str(RAW_PDF_PATH))
            pdf_pages = len(doc)
            logger.info("Saved official binary PDF (%d bytes, %d pages) -> %s", len(pdf_resp.content), pdf_pages, RAW_PDF_PATH.name)
        else:
            logger.warning("PDF download check failed (status=%s)", pdf_resp.status_code)

    # 4. Extract genuine content images (filtering out .gif UI icons & micro logos)
    excluded_images: List[Dict[str, str]] = []
    extracted_images: List[Dict[str, Any]] = []
    seq = 0

    for img in container.find_all("img"):
        src = (img.get("src") or "").strip()
        is_excl, reason = _is_excluded_image(img)
        if is_excl:
            excluded_images.append({"src": src, "reason": reason})
            logger.info("Excluded image [%s]: %s", reason, src)
            continue

        abs_url = urljoin(TARGET_URL, src)
        prev_txt, next_txt = _get_surrounding_text(img)

        img_resp = session.get(abs_url, headers={"Referer": TARGET_URL}, timeout=20)
        img_resp.raise_for_status()
        img_bytes = img_resp.content

        with Image.open(io.BytesIO(img_bytes)) as pil_im:
            w, h = pil_im.size

        # Exclude tiny UI badges (<45x45 on both dimensions)
        if w < 45 and h < 45:
            excluded_images.append({"src": abs_url, "reason": f"micro_icon_{w}x{h}"})
            logger.info("Excluded tiny icon (%dx%d): %s", w, h, abs_url)
            continue

        seq += 1
        ext = Path(urlparse(abs_url).path).suffix.lower() or ".jpg"
        image_id = f"13730_img_{seq:02d}"
        out_path = IMAGES_DIR / f"{image_id}{ext}"
        out_path.write_bytes(img_bytes)

        extracted_images.append({
            "image_id": image_id,
            "sequence_no": seq,
            "filename": out_path.name,
            "local_path": str(out_path),
            "source_url": abs_url,
            "width_px": w,
            "height_px": h,
            "bytes": len(img_bytes),
            "preceding_context": prev_txt,
            "following_context": next_txt,
        })

    # 5. Catalog real leaf data tables (excluding class='td' outer layout shells)
    real_tables: List[Dict[str, Any]] = []
    tbl_seq = 0
    for tbl in container.find_all("table"):
        if len(tbl.find_all("table")) > 0:
            continue
        classes = [c.lower() for c in (tbl.get("class") or [])]
        trs = tbl.find_all("tr")
        if "td" in classes and len(trs) <= 1:
            continue
        if len(trs) == 1 and tbl.find("a", id=re.compile(r"^APDF_")):
            continue
        max_cols = max((len(tr.find_all(["td", "th"], recursive=False)) for tr in trs), default=0)
        if max_cols >= 2 or ("tablebg" in classes and len(trs) >= 2):
            tbl_seq += 1
            real_tables.append({
                "table_id": f"13730_tbl_{tbl_seq:02d}",
                "sequence_no": tbl_seq,
                "raw_html": str(tbl),
                "rows_count": len(trs),
                "cols_approx": max_cols,
            })

    manifest = {
        "circular_id": TARGET_CIRCULAR_ID,
        "source_url": TARGET_URL,
        "pdf_url": pdf_url,
        "pdf_stated_size": pdf_size_label,
        "pdf_pages": pdf_pages,
        "raw_html_path": str(RAW_HTML_PATH),
        "raw_pdf_path": str(RAW_PDF_PATH) if RAW_PDF_PATH.exists() else None,
        "excluded_images_count": len(excluded_images),
        "excluded_images": excluded_images,
        "extracted_images_count": len(extracted_images),
        "images": extracted_images,
        "tables_count": len(real_tables),
        "tables": real_tables,
        "elapsed_seconds": round(time.time() - t0, 2),
    }

    ASSET_MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info(
        "STEP 1 COMPLETE: extracted_images=%d (excluded=%d .gif/logos), tables=%d, elapsed=%.2fs",
        len(extracted_images),
        len(excluded_images),
        len(real_tables),
        manifest["elapsed_seconds"],
    )
    return manifest


if __name__ == "__main__":
    run_ingestion_and_extraction()
