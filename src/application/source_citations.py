def evidence_excerpt(text: str, limit: int = 600) -> str:
    """Hide generated ingestion metadata, preserving the actual source wording."""
    head, separator, body = text.partition('\n\n')
    if separator and head.startswith('Документ:') and 'Область применения:' in head:
        text = body
    return text[:limit]
