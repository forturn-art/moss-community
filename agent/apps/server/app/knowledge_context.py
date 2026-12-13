"""Lossless projection of hosted knowledge documents for model consumption.

No retrieval, permissions or plugin contract changes: only exact redundant
text chunks are represented by their existing locator and the full raw text.
"""
from __future__ import annotations
import re

def knowledge_document_for_model(value):
    if not isinstance(value, dict) or value.get('ok') is not True:
        return value
    document = value.get('result')
    if not isinstance(document, dict):
        return value
    raw = document.get('raw_text')
    chunks = document.get('chunks')
    if not isinstance(raw, str) or not raw.strip() or not isinstance(chunks, list):
        return value
    normalized = re.sub(r'\s+', '', raw)
    projected = []
    removed = 0
    for chunk in chunks:
        if not isinstance(chunk, dict):
            projected.append(chunk)
            continue
        body = chunk.get('body')
        duplicate = (chunk.get('chunk_type') == 'text' and isinstance(body, str)
                     and bool(body.strip()) and re.sub(r'\s+', '', body) in normalized
                     and not chunk.get('table_header') and not chunk.get('table_rows'))
        if not duplicate:
            projected.append(chunk)
            continue
        item = {k:v for k,v in chunk.items() if k not in ('body', 'table_header', 'table_rows')}
        # Foreign locators and unrecognized metadata remain. Only repeated
        # document identity and prefix already present in raw text are omitted.
        if item.get('doc_id') == document.get('id'):
            item.pop('doc_id', None)
        prefix = item.get('context_prefix')
        if isinstance(prefix, str) and prefix and re.sub(r'\s+', '', prefix) in normalized:
            item.pop('context_prefix', None)
        item['body_in_raw_text'] = True
        projected.append(item)
        removed += 1
    if not removed:
        return value
    from .model_projection import with_metadata
    return with_metadata(value, result={**document, 'chunks': projected,
            'text_projection': {'complete_raw_text': True, 'duplicate_chunk_bodies': removed,
                'note': '完整原文见raw_text；chunks仅省略原文中已存在的重复正文，条款定位、独有分块和规则仍保留。无需为重复分块续读。'}})
