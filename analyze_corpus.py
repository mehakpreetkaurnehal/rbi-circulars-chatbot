"""
RBI Circulars Corpus Storage & Data Analysis
File: analyze_corpus.py

Performs comprehensive analysis of storage metrics for both:
1. Active Notifications (2025-2026)
2. Withdrawn Circulars (Historical 10,800)

Classifies into 4 format states:
- Both (HTML + PDF present)
- Only PDF
- Only HTML
- None (Unlinked / Metadata only)

Calculates total sizes, average sizes, min/max sizes, and text volumes.
"""

import os
import json
import sqlite3

DB_PATH = "data/rbi_withdrawn_circulars.db"
OUTPUT_JSON = "data/corpus_storage_analysis.json"

def format_bytes(b: int) -> str:
    """Formats bytes into human-readable string."""
    if b < 1024:
        return f"{b} B"
    elif b < 1024 * 1024:
        return f"{b / 1024:.2f} KB"
    elif b < 1024 * 1024 * 1024:
        return f"{b / (1024 * 1024):.2f} MB"
    else:
        return f"{b / (1024 * 1024 * 1024):.2f} GB"

def run_analysis():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    # =========================================================================
    # PART 1: ACTIVE NOTIFICATIONS (2025 - 2026)
    # =========================================================================
    cur.execute("""
        SELECT circular_id, year, notification_date, circular_number, title,
               url, pdf_url, pdf_size, html_local_path, pdf_local_path,
               length(raw_html), length(html_text), length(pdf_text)
        FROM active_notifications
    """)
    active_rows = cur.fetchall()

    active_both = []
    active_only_pdf = []
    active_only_html = []
    active_none = []

    for r in active_rows:
        cid, yr, dt, cnum, title, url, pdf_url, pdf_size, hpath, ppath, rlen, htlen, ptlen = r
        
        has_html_file = os.path.isfile(hpath) if hpath else False
        has_pdf_file = os.path.isfile(ppath) if ppath else False
        
        html_size = os.path.getsize(hpath) if has_html_file else 0
        pdf_size_bytes = os.path.getsize(ppath) if has_pdf_file else 0

        item = {
            "circular_id": cid,
            "year": yr,
            "title": title,
            "has_html_file": has_html_file,
            "has_pdf_file": has_pdf_file,
            "html_path": hpath,
            "pdf_path": ppath,
            "html_bytes": html_size,
            "pdf_bytes": pdf_size_bytes,
            "html_text_len": htlen or 0,
            "pdf_text_len": ptlen or 0
        }

        if has_html_file and has_pdf_file:
            active_both.append(item)
        elif has_pdf_file and not has_html_file:
            active_only_pdf.append(item)
        elif has_html_file and not has_pdf_file:
            active_only_html.append(item)
        else:
            active_none.append(item)

    # Compute stats for Active
    def compute_stats(items):
        if not items:
            return {
                "count": 0,
                "total_html_bytes": 0, "avg_html_bytes": 0, "min_html_bytes": 0, "max_html_bytes": 0,
                "total_pdf_bytes": 0, "avg_pdf_bytes": 0, "min_pdf_bytes": 0, "max_pdf_bytes": 0,
                "total_combined_bytes": 0,
                "total_html_text_chars": 0, "total_pdf_text_chars": 0
            }
        count = len(items)
        html_sizes = [x["html_bytes"] for x in items if x["has_html_file"]]
        pdf_sizes = [x["pdf_bytes"] for x in items if x["has_pdf_file"]]

        tot_h = sum(html_sizes)
        tot_p = sum(pdf_sizes)

        return {
            "count": count,
            "total_html_bytes": tot_h,
            "avg_html_bytes": tot_h / len(html_sizes) if html_sizes else 0,
            "min_html_bytes": min(html_sizes) if html_sizes else 0,
            "max_html_bytes": max(html_sizes) if html_sizes else 0,
            "total_pdf_bytes": tot_p,
            "avg_pdf_bytes": tot_p / len(pdf_sizes) if pdf_sizes else 0,
            "min_pdf_bytes": min(pdf_sizes) if pdf_sizes else 0,
            "max_pdf_bytes": max(pdf_sizes) if pdf_sizes else 0,
            "total_combined_bytes": tot_h + tot_p,
            "total_html_text_chars": sum(x["html_text_len"] for x in items),
            "total_pdf_text_chars": sum(x["pdf_text_len"] for x in items)
        }

    stats_active_both = compute_stats(active_both)
    stats_active_only_pdf = compute_stats(active_only_pdf)
    stats_active_only_html = compute_stats(active_only_html)
    stats_active_none = compute_stats(active_none)
    stats_active_all = compute_stats(active_both + active_only_pdf + active_only_html + active_none)

    # =========================================================================
    # PART 2: WITHDRAWN CIRCULARS (10,800 Total)
    # =========================================================================
    # 1. Total withdrawn records
    cur.execute("SELECT count(1) FROM withdrawn_circulars")
    total_withdrawn_records = cur.fetchone()[0]

    cur.execute("""
        SELECT count(1) FROM withdrawn_circulars 
        WHERE (url != '' AND url IS NOT NULL) 
           OR (pdf_url != '' AND pdf_url IS NOT NULL)
           OR (circular_number_url != '' AND circular_number_url IS NOT NULL)
           OR (subject_url != '' AND subject_url IS NOT NULL)
    """)
    withdrawn_hyperlinked_count = cur.fetchone()[0]
    withdrawn_unlinked_count = total_withdrawn_records - withdrawn_hyperlinked_count

    # Category breakdown for withdrawn
    cur.execute("""
        SELECT section, count(1), 
               sum(CASE WHEN (url != '' OR pdf_url != '' OR circular_number_url != '' OR subject_url != '') THEN 1 ELSE 0 END)
        FROM withdrawn_circulars 
        GROUP BY section
    """)
    withdrawn_subcats = cur.fetchall()

    # 2. Detailed link records (circular_link_details)
    cur.execute("""
        SELECT id, circular_id, url, pdf_url, pdf_size, html_local_path, pdf_local_path,
               title, length(raw_html), length(content_text), length(html_text), length(pdf_text)
        FROM circular_link_details
    """)
    link_rows = cur.fetchall()

    withdrawn_both = []
    withdrawn_only_pdf = []
    withdrawn_only_html = []
    withdrawn_none = []

    # Files on disk in data/html/
    html_dir = "data/html"
    disk_html_files = os.listdir(html_dir) if os.path.isdir(html_dir) else []
    disk_html_map = {f: os.path.getsize(os.path.join(html_dir, f)) for f in disk_html_files}

    # Files on disk in data/pdfs/ (if any)
    pdf_dir = "data/pdfs"
    disk_pdf_files = os.listdir(pdf_dir) if os.path.isdir(pdf_dir) else []
    disk_pdf_map = {f: os.path.getsize(os.path.join(pdf_dir, f)) for f in disk_pdf_files}

    # Map details
    for r in link_rows:
        lid, cid, url, pdf_url, pdf_fsize, hpath, ppath, ctitle, rlen, ctlen, htlen, ptlen = r
        
        has_html = False
        html_bytes = 0
        if hpath and os.path.isfile(hpath):
            has_html = True
            html_bytes = os.path.getsize(hpath)
        elif cid:
            candidate_name = f"circular_{cid}.html"
            if candidate_name in disk_html_map:
                has_html = True
                html_bytes = disk_html_map[candidate_name]

        # PDF presence:
        has_pdf_link = bool(pdf_url and pdf_url.strip())
        
        # Check if PDF downloaded to disk
        pdf_bytes = 0
        has_pdf_disk = False
        if ppath and os.path.isfile(ppath):
            has_pdf_disk = True
            pdf_bytes = os.path.getsize(ppath)
        elif cid:
            candidate_pdf = f"circular_{cid}.pdf"
            if candidate_pdf in disk_pdf_map:
                has_pdf_disk = True
                pdf_bytes = disk_pdf_map[candidate_pdf]

        item = {
            "id": lid,
            "circular_id": cid,
            "title": ctitle,
            "url": url,
            "pdf_url": pdf_url,
            "has_html_file": has_html,
            "has_pdf_link": has_pdf_link,
            "has_pdf_disk": has_pdf_disk,
            "html_bytes": html_bytes,
            "pdf_bytes": pdf_bytes,
            "content_text_len": ctlen or htlen or 0,
            "pdf_text_len": ptlen or 0
        }

        # Format classification:
        # A circular is:
        # Both: if it has an HTML circular body AND an attached PDF
        # Only PDF: if it is a direct PDF link with no HTML page
        # Only HTML: if it is an HTML webpage with no attached PDF
        # None: unlinked or empty
        if has_html and has_pdf_link:
            withdrawn_both.append(item)
        elif has_pdf_link and not has_html:
            withdrawn_only_pdf.append(item)
        elif has_html and not has_pdf_link:
            withdrawn_only_html.append(item)
        else:
            withdrawn_none.append(item)

    # Note on unlinked withdrawn records (7,370 records with zero hyperlink in RBI portal)
    unlinked_withdrawn_count = withdrawn_unlinked_count

    stats_withdrawn_both = {
        "count": len(withdrawn_both),
        "html_files_on_disk": sum(1 for x in withdrawn_both if x["has_html_file"]),
        "total_html_bytes": sum(x["html_bytes"] for x in withdrawn_both),
        "avg_html_bytes": sum(x["html_bytes"] for x in withdrawn_both) / len(withdrawn_both) if withdrawn_both else 0,
        "pdf_links_count": sum(1 for x in withdrawn_both if x["has_pdf_link"]),
        "pdf_files_on_disk": sum(1 for x in withdrawn_both if x["has_pdf_disk"]),
        "total_pdf_bytes_on_disk": sum(x["pdf_bytes"] for x in withdrawn_both),
        "avg_pdf_bytes_on_disk": sum(x["pdf_bytes"] for x in withdrawn_both) / max(1, sum(1 for x in withdrawn_both if x["has_pdf_disk"]))
    }

    stats_withdrawn_only_pdf = {
        "count": len(withdrawn_only_pdf),
        "pdf_links_count": len(withdrawn_only_pdf),
        "pdf_files_on_disk": sum(1 for x in withdrawn_only_pdf if x["has_pdf_disk"]),
        "total_pdf_bytes_on_disk": sum(x["pdf_bytes"] for x in withdrawn_only_pdf),
        "avg_pdf_bytes_on_disk": sum(x["pdf_bytes"] for x in withdrawn_only_pdf) / max(1, sum(1 for x in withdrawn_only_pdf if x["has_pdf_disk"]))
    }

    stats_withdrawn_only_html = {
        "count": len(withdrawn_only_html),
        "html_files_on_disk": len(withdrawn_only_html),
        "total_html_bytes": sum(x["html_bytes"] for x in withdrawn_only_html),
        "avg_html_bytes": sum(x["html_bytes"] for x in withdrawn_only_html) / len(withdrawn_only_html) if withdrawn_only_html else 0
    }

    # All withdrawn HTML on disk
    total_withdrawn_html_on_disk_bytes = sum(disk_html_map.values())
    total_withdrawn_html_on_disk_count = len(disk_html_map)
    avg_withdrawn_html_bytes = total_withdrawn_html_on_disk_bytes / total_withdrawn_html_on_disk_count if total_withdrawn_html_on_disk_count else 0
    min_withdrawn_html_bytes = min(disk_html_map.values()) if disk_html_map else 0
    max_withdrawn_html_bytes = max(disk_html_map.values()) if disk_html_map else 0

    # Total corpus rollup
    total_corpus_html_files = len(disk_html_map) + stats_active_all["count"]
    total_corpus_html_bytes = total_withdrawn_html_on_disk_bytes + stats_active_all["total_html_bytes"]
    total_corpus_pdf_files = len(active_rows) + len(disk_pdf_files)
    total_corpus_pdf_bytes = stats_active_all["total_pdf_bytes"] + sum(disk_pdf_map.values())

    conn.close()

    result = {
        "active_notifications": {
            "total_records": len(active_rows),
            "by_category": {
                "both_html_and_pdf": stats_active_both,
                "only_pdf": stats_active_only_pdf,
                "only_html": stats_active_only_html,
                "none": stats_active_none
            },
            "overall_summary": stats_active_all
        },
        "withdrawn_circulars": {
            "total_master_records": total_withdrawn_records,
            "hyperlinked_count": withdrawn_hyperlinked_count,
            "unlinked_count": withdrawn_unlinked_count,
            "sub_categories": [
                {"name": s[0], "total": s[1], "hyperlinked": s[2], "unlinked": s[1] - s[2]}
                for s in withdrawn_subcats
            ],
            "scraped_details_count": len(link_rows),
            "by_category": {
                "both_html_and_pdf": stats_withdrawn_both,
                "only_pdf": stats_withdrawn_only_pdf,
                "only_html": stats_withdrawn_only_html,
                "none_unlinked": {
                    "count": unlinked_withdrawn_count + len(withdrawn_none),
                    "unlinked_table_rows": unlinked_withdrawn_count,
                    "hyperlink_broken_or_empty": len(withdrawn_none)
                }
            },
            "disk_html_storage": {
                "total_files": total_withdrawn_html_on_disk_count,
                "total_bytes": total_withdrawn_html_on_disk_bytes,
                "total_formatted": format_bytes(total_withdrawn_html_on_disk_bytes),
                "avg_bytes": avg_withdrawn_html_bytes,
                "avg_formatted": format_bytes(avg_withdrawn_html_bytes),
                "min_bytes": min_withdrawn_html_bytes,
                "min_formatted": format_bytes(min_withdrawn_html_bytes),
                "max_bytes": max_withdrawn_html_bytes,
                "max_formatted": format_bytes(max_withdrawn_html_bytes)
            }
        },
        "grand_totals": {
            "total_records": len(active_rows) + total_withdrawn_records,
            "total_html_files_on_disk": total_corpus_html_files,
            "total_html_storage_bytes": total_corpus_html_bytes,
            "total_html_storage_formatted": format_bytes(total_corpus_html_bytes),
            "total_pdf_files_on_disk": total_corpus_pdf_files,
            "total_pdf_storage_bytes": total_corpus_pdf_bytes,
            "total_pdf_storage_formatted": format_bytes(total_corpus_pdf_bytes),
            "total_combined_storage_bytes": total_corpus_html_bytes + total_corpus_pdf_bytes,
            "total_combined_storage_formatted": format_bytes(total_corpus_html_bytes + total_corpus_pdf_bytes)
        }
    }

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print(f"Data analysis complete. Results saved to {OUTPUT_JSON}")
    return result

if __name__ == "__main__":
    res = run_analysis()
    print(json.dumps(res, indent=2))
