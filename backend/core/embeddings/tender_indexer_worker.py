"""Isolated worker for tender vector indexing.

Large crawler batches run through this worker so the API process survives
provider/API failures and can retry smaller chunks.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from backend.core.embeddings.embedder import embed_texts
from backend.core.embeddings.tender_indexer import (
    _doc_text,
    _embedding_id,
    _metadata,
    dedupe_tenders_by_embedding_id,
)
from backend.db.chroma import TENDER_COLLECTION, get_collection
from backend.models.tender import Tender


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print(json.dumps({"error": "expected payload path"}, ensure_ascii=False), file=sys.stderr)
        return 2

    payload_path = Path(args[0])
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    tenders = dedupe_tenders_by_embedding_id(
        Tender.model_validate(item) for item in payload
    )
    documents = [_doc_text(tender) for tender in tenders]
    embeddings = embed_texts(documents)
    get_collection(TENDER_COLLECTION).upsert(
        ids=[_embedding_id(tender) for tender in tenders],
        embeddings=embeddings,
        documents=documents,
        metadatas=[_metadata(tender) for tender in tenders],
    )
    indexed = len(tenders)
    print(json.dumps({"indexed": indexed}, ensure_ascii=False), flush=True)
    return 0 if indexed == len(tenders) else 1


if __name__ == "__main__":
    raise SystemExit(main())