"""
========================================================================================
CANONICAL MARKDOWN ASSEMBLER & STRUCTURED PACKET WRITER
File: src/preprocessing/markdown_assembler.py
========================================================================================
PURPOSE:
Assembles frontmatter metadata, regulatory status banners, clean verbatim text,
unfolded Markdown tables, and relative-linked image blocks into inspectable .md files
and structured JSON packets ready for PostgreSQL persistence.
"""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from .checkpoint import sha256_text
from .config import PROCESSED_JSON_DIR, PROCESSED_MARKDOWN_DIR, PROJECT_ROOT
from .image_extractor import ExtractedImage
from .source_router import CircularTask
from .table_extractor import ExtractedTable


@dataclass
class PreprocessedDocument:
    """Complete self-contained preprocessed circular packet ready for PostgreSQL."""

    doc_uid: str
    circular_id: Optional[str]
    lifecycle_status: str
    sub_category: str
    year: int
    issue_date: str
    circular_number: str
    rbi_circular_no: str
    title: str
    department: str
    addressed_to: str
    source_url: str
    pdf_url: str
    format_classification: str
    source_strategy: str
    has_withdrawn_watermark: bool
    withdrawn_watermark_url: Optional[str]
    pdf_page_count: Optional[int]
    has_images: bool
    image_count: int
    has_tables: bool
    has_complex_tables: bool
    table_count: int
    clean_markdown: str
    plain_text: str
    markdown_path: str
    json_path: str
    content_sha256: str
    images: List[Dict[str, Any]]
    tables: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _atomic_write_text(target_path: Path, text: str) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, target_path)


def assemble_and_save_document(
    task: CircularTask,
    body_with_anchors: str,
    plain_text_clean: str,
    images: List[ExtractedImage],
    tables: List[ExtractedTable],
    watermark_url: Optional[str] = None,
    pdf_page_count: Optional[int] = None,
) -> PreprocessedDocument:
    """Renders final Markdown with in-line tables and images, then saves .md and .json."""
    lifecycle_folder = "active" if task.lifecycle_status == "ACTIVE" else "withdrawn"
    md_path = PROCESSED_MARKDOWN_DIR / lifecycle_folder / f"{task.doc_uid}.md"
    json_path = PROCESSED_JSON_DIR / lifecycle_folder / f"{task.doc_uid}.json"

    resolved_body = body_with_anchors

    # 1. Inject formatted Markdown tables at exact [[TABLE_REF]] markers
    for tbl in tables:
        summary_line = f"\n> *Table Summary ({tbl.extraction_method}):* {tbl.agent_summary}" if tbl.agent_summary else ""
        block = (
            f"<!-- TABLE: {tbl.table_id} | rows={tbl.row_count} cols={tbl.col_count} merged={tbl.is_complex_merged} -->\n"
            f"{tbl.table_markdown}"
            f"{summary_line}"
        )
        resolved_body = resolved_body.replace(tbl.anchor_marker, block)

    # 2. Inject mapped image blocks (relative link for VS Code Preview + folder path + description)
    for img in images:
        abs_img = PROJECT_ROOT / img.local_path
        rel_from_md = os.path.relpath(abs_img, md_path.parent).replace("\\", "/")
        block = (
            f"<!-- IMAGE: {img.image_id} | path={img.local_path} | size={img.width_px}x{img.height_px} -->\n"
            f"> **[Figure: {img.image_id}]** (`{img.local_path}`)\n>\n"
            f"> ![{img.image_id}]({rel_from_md})\n>\n"
            f"> *Context / Agent Notes ({img.agent_status}):* {img.agent_description}"
        )
        resolved_body = resolved_body.replace(img.anchor_marker, block)

    # 3. Build clean YAML frontmatter
    frontmatter_dict = {
        "doc_uid": task.doc_uid,
        "circular_id": task.circular_id,
        "lifecycle_status": task.lifecycle_status,
        "sub_category": task.sub_category,
        "year": task.year,
        "issue_date": task.issue_date,
        "rbi_circular_no": task.rbi_circular_no,
        "circular_number": task.circular_number,
        "title": task.title,
        "department": task.department,
        "source_url": task.source_url,
        "pdf_url": task.pdf_url,
        "format_classification": task.format_classification,
        "source_strategy": task.source_strategy,
        "has_withdrawn_watermark": bool(watermark_url),
        "images_count": len(images),
        "tables_count": len(tables),
    }
    yaml_header = "---\n" + yaml.safe_dump(frontmatter_dict, sort_keys=False, allow_unicode=True).strip() + "\n---"

    status_banner = ""
    if task.lifecycle_status == "WITHDRAWN":
        status_banner = (
            f"\n\n> [!WARNING]\n"
            f"> **REGULATORY STATUS: WITHDRAWN** ({task.sub_category} | Listed: {task.issue_date})"
        )

    final_markdown = f"{yaml_header}{status_banner}\n\n{resolved_body.strip()}\n"
    content_hash = sha256_text(final_markdown)

    _atomic_write_text(md_path, final_markdown)

    rel_md = md_path.relative_to(PROJECT_ROOT).as_posix()
    rel_json = json_path.relative_to(PROJECT_ROOT).as_posix()

    packet = PreprocessedDocument(
        doc_uid=task.doc_uid,
        circular_id=task.circular_id,
        lifecycle_status=task.lifecycle_status,
        sub_category=task.sub_category,
        year=task.year,
        issue_date=task.issue_date,
        circular_number=task.circular_number,
        rbi_circular_no=task.rbi_circular_no,
        title=task.title,
        department=task.department,
        addressed_to=task.addressed_to,
        source_url=task.source_url,
        pdf_url=task.pdf_url,
        format_classification=task.format_classification,
        source_strategy=task.source_strategy,
        has_withdrawn_watermark=bool(watermark_url),
        withdrawn_watermark_url=watermark_url,
        pdf_page_count=pdf_page_count,
        has_images=len(images) > 0,
        image_count=len(images),
        has_tables=len(tables) > 0,
        has_complex_tables=any(t.is_complex_merged for t in tables),
        table_count=len(tables),
        clean_markdown=final_markdown,
        plain_text=plain_text_clean,
        markdown_path=rel_md,
        json_path=rel_json,
        content_sha256=content_hash,
        images=[i.to_dict() for i in images],
        tables=[t.to_dict() for t in tables],
    )

    _atomic_write_text(json_path, json.dumps(packet.to_dict(), indent=2, ensure_ascii=False))
    return packet
