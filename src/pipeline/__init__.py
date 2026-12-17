"""
Pipeline package: post-extraction stages (loading -> preprocessing ->
image tracking -> chunking -> embeddings -> PostgreSQL/pgvector storage
-> verification).

This package intentionally does NOT touch the existing extraction code in
``src/preprocessing``; it reuses its outputs (JSON packets + Markdown) and
its PostgreSQL connection config.
"""
