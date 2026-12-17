"""
========================================================================================
IMAGE FILTER, FOLDER ARCHIVER & POSITIONAL MAPPER
File: src/preprocessing/image_extractor.py
========================================================================================
PURPOSE:
1. Scans HTML DOM (or PDF pages) for visual assets.
2. Filters out UI noise (pdf.gif, APDF_ button icons, micro-icons < 45x45px) and flags
   CSS withdrawn watermarks without treating them as content diagrams.
3. Saves genuine diagrams/formulas into a separate circular-mapped folder:
      data/processed/images/<active|withdrawn>/<doc_key>/<doc_uid>_img_<seq>.<ext>
4. Captures exact preceding/following text context and replaces the <img> in-place
   with a deterministic [[IMAGE_REF: <image_id>]] anchor token.
"""

import io
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests
from bs4 import Tag
from PIL import Image

from .agent_router import AgentRouter
from .config import HTTP_HEADERS, PROCESSED_IMAGES_DIR, PROJECT_ROOT


@dataclass
class ExtractedImage:
    """Metadata and enrichment record for a single genuine circular image."""

    image_id: str
    doc_uid: str
    circular_id: Optional[str]
    sequence_no: int
    source_type: str  # "HTML" or "PDF"
    original_src: str
    local_path: str  # Workspace-relative path
    width_px: int
    height_px: int
    file_bytes: int
    page_number: Optional[int]
    anchor_marker: str
    preceding_context: str
    following_context: str
    image_category: str
    agent_status: str
    agent_description: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _is_noise_img_tag(img: Tag) -> bool:
    """Identifies website UI icons and PDF download buttons."""
    src = (img.get("src") or "").strip().lower()
    if not src:
        return True
    if "pdf.gif" in src or re.search(r"_img_0\.gif$", src):
        return True
    parent_a = img.find_parent("a")
    if parent_a and str(parent_a.get("id") or "").startswith("APDF_"):
        return True
    if any(skip in src for skip in ("utkarsh", "accessibility", "print.gif", "spacer.gif")):
        return True
    return False


def detect_css_watermark(soup: Tag) -> Optional[str]:
    """Detects RBI's Withdrawn background watermark image URL if present in wrapper CSS."""
    for tag in soup.find_all(style=True):
        style = str(tag.get("style") or "")
        m = re.search(r"url\(([^)]*Withdrawn[^)]*)\)", style, re.IGNORECASE)
        if m:
            return m.group(1).strip("'\" ")
    return None


def _get_surrounding_text(img: Tag) -> Tuple[str, str]:
    """Safely extracts nearest real text block before and after an inline image tag."""
    ancestors = set(img.parents)
    prev_text = ""
    for el in img.find_all_previous(["p", "li", "h1", "h2", "h3", "h4", "blockquote", "td"]):
        if el in ancestors:
            continue
        txt = " ".join(el.get_text(" ", strip=True).split())
        if txt and not txt.startswith("[["):
            prev_text = txt[:280]
            break

    next_text = ""
    for el in img.find_all_next(["p", "li", "h1", "h2", "h3", "h4", "blockquote", "td"]):
        if el in ancestors:
            continue
        txt = " ".join(el.get_text(" ", strip=True).split())
        if txt and not txt.startswith("[["):
            next_text = txt[:280]
            break

    return prev_text, next_text


def _download_image_bytes(src_url: str, session: requests.Session) -> Optional[bytes]:
    try:
        resp = session.get(src_url, headers=HTTP_HEADERS, timeout=20)
        if resp.status_code == 200 and resp.content:
            return resp.content
    except Exception:
        return None
    return None


def extract_images_from_html(
    soup: Tag,
    doc_uid: str,
    circular_id: Optional[str],
    lifecycle_status: str,
    circular_title: str,
    base_url: str,
    agent_router: AgentRouter,
    session: Optional[requests.Session] = None,
) -> List[ExtractedImage]:
    """
    Finds, downloads, stores, and anchors all substantive images in an HTML circular.
    Modifies `soup` in place by replacing valid <img> tags with [[IMAGE_REF: ...]].
    """
    session = session or requests.Session()
    lifecycle_folder = "active" if lifecycle_status == "ACTIVE" else "withdrawn"
    doc_folder_name = circular_id or doc_uid
    target_dir = PROCESSED_IMAGES_DIR / lifecycle_folder / doc_folder_name

    extracted: List[ExtractedImage] = []
    seq = 0

    for img in list(soup.find_all("img")):
        if _is_noise_img_tag(img):
            img.decompose()
            continue

        raw_src = (img.get("src") or "").strip()
        abs_url = urljoin(base_url or "https://www.rbi.org.in/Scripts/", raw_src)
        alt_text = (img.get("alt") or "").strip()
        prev_txt, next_txt = _get_surrounding_text(img)

        parsed_ext = Path(urlparse(abs_url).path).suffix.lower()
        if parsed_ext not in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"):
            parsed_ext = ".jpg"

        seq += 1
        image_id = f"{doc_uid}_img_{seq:02d}"
        target_path = target_dir / f"{image_id}{parsed_ext}"

        img_bytes: Optional[bytes] = None
        if target_path.is_file() and target_path.stat().st_size > 0:
            img_bytes = target_path.read_bytes()
        elif abs_url.startswith("http"):
            img_bytes = _download_image_bytes(abs_url, session)

        if not img_bytes:
            # Keep deterministic anchor notice even if network image fetch failed
            seq -= 1
            continue

        # Validate dimensions via Pillow; skip micro UI bullets (<45x45px)
        width, height = 0, 0
        try:
            with Image.open(io.BytesIO(img_bytes)) as pil_img:
                width, height = pil_img.size
        except Exception:
            seq -= 1
            continue

        if width < 45 and height < 45:
            img.decompose()
            seq -= 1
            continue

        # Atomic write to dedicated circular image folder
        target_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
        tmp_path.write_bytes(img_bytes)
        os.replace(tmp_path, target_path)

        rel_path = target_path.relative_to(PROJECT_ROOT).as_posix()
        anchor = f"[[IMAGE_REF: {image_id}]]"

        agent_info = agent_router.describe_image(
            image_path=target_path,
            circular_title=circular_title,
            preceding_text=prev_txt,
            following_text=next_txt,
            alt_text=alt_text,
        )

        # Replace <img> (or wrapping alignment <div>) in place with semantic anchor
        marker_tag = soup.new_tag("p")
        marker_tag.string = anchor
        parent = img.parent
        if parent and parent.name == "div" and len(list(parent.contents)) <= 2 and not parent.get_text(strip=True):
            parent.replace_with(marker_tag)
        else:
            img.replace_with(marker_tag)

        extracted.append(
            ExtractedImage(
                image_id=image_id,
                doc_uid=doc_uid,
                circular_id=circular_id,
                sequence_no=seq,
                source_type="HTML",
                original_src=abs_url,
                local_path=rel_path,
                width_px=width,
                height_px=height,
                file_bytes=len(img_bytes),
                page_number=None,
                anchor_marker=anchor,
                preceding_context=prev_txt,
                following_context=next_txt,
                image_category=agent_info.get("image_category", "regulatory_visual"),
                agent_status=agent_info.get("agent_status", "OFFLINE_CONTEXT_ONLY"),
                agent_description=agent_info.get("description", ""),
            )
        )

    return extracted
