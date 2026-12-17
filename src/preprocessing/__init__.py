"""
Modular Preprocessing Package for RBI Circulars & Notifications.

Pipeline stages:
1. source_router: Filters target circulars (Active HTML + Withdrawn 2025-2026) and routes source formats.
2. image_extractor: Separates real images from UI noise, saves per circular, anchors exact DOM positions.
3. table_extractor: Unwraps layout boxes, converts simple/complex tables, anchors exact DOM positions.
4. text_cleaner: Deterministic DOM/PDF text extraction preserving exact regulatory wording.
5. markdown_assembler: Synthesizes human-inspectable .md files + structured JSON packets.
6. checkpoint: Thread-safe logging, atomic JSON state machine, and per-circular audit telemetry.
7. pg_loader: Idempotent PostgreSQL persistence layer (circulars, circular_images, circular_tables).
"""
