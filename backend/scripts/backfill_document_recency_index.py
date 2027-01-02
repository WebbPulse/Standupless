"""Give every existing document summary row the attribute the workspace documents index reads, then switch to it.

The workspace documents list reads one page at a time off the planning table's
`workspace_id-document_recency-index`, which a row joins only when it carries
`document_recency`. Summary rows saved from the release that added the index
carry it; this stamps the rows saved before. Body, version and backlink rows are
not summaries and stay out of the index.

Once every row is stamped and the index is active, the run writes the marker
that switches the list from the document prefix onto the index. Until that
marker exists, readers keep the prefix read, so deploying the release before
this runs changes nothing a caller sees.

Idempotent: a row already carrying the right value is skipped, so a second run
writes nothing. Run it once per environment after the release is deployed there.

Usage, from backend/:
    python scripts/backfill_document_recency_index.py --stage staging --dry-run
    python scripts/backfill_document_recency_index.py --stage staging

It prints counts only, never ids or values.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if TYPE_CHECKING:
    from app.common.db.dynamo.documents import DocumentRepository
    from scripts.backfill_project_order_index import Tally


def run(documents: DocumentRepository, items: Iterable[Mapping[str, Any]], *, dry_run: bool) -> Tally:
    """Stamp each document summary row that lacks the right `document_recency`.

    Args:
        documents: The repository whose rows are stamped.
        items: The stored planning rows to consider.
        dry_run: Count what would be written and write nothing.

    Returns:
        What the run read and wrote; `rows` counts rows under the summary prefix.
    """
    from app.common.db.dynamo.documents import (
        DOCUMENT,
        DOCUMENT_KEY_PREFIX,
        DOCUMENT_RECENCY_ATTRIBUTE,
        Document,
        document_recency,
    )
    from scripts.backfill_project_order_index import Tally

    tally = Tally()
    for item in items:
        if not str(item.get("planning_key", "")).startswith(DOCUMENT_KEY_PREFIX):
            continue
        tally.rows += 1
        if item.get("kind") != DOCUMENT or item.get(DOCUMENT_RECENCY_ATTRIBUTE) == document_recency(
            Document.model_validate(dict(item))
        ):
            tally.skipped += 1
            continue
        if dry_run:
            tally.stamped += 1
        else:
            tally.stamp(item, documents.stamp_recency, documents.reread)
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables, stamp every row and write the marker.

    Args:
        argv: The command line arguments, or `None` for the process's own.

    Returns:
        0 on success, 1 when the marker was not written because an index is not active yet
        or rows were left unstamped.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.db.dynamo.documents import DOCUMENT_RECENCY_INDEX, DocumentRepository
    from scripts.backfill_project_order_index import ACTIVE, index_status, stored_rows

    documents = DocumentRepository()
    tally = run(documents, stored_rows(), dry_run=arguments.dry_run)
    status = index_status(DOCUMENT_RECENCY_INDEX)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"rows={tally.rows} stamped={tally.stamped} skipped={tally.skipped}"
        + f" changed={tally.changed} unstamped={tally.unstamped} index={status}"
    )
    if status != ACTIVE:
        print("index not active: marker not written, rerun once it is")
        return 1
    if tally.unstamped:
        print("rows kept changing: marker not written, rerun to finish them")
        return 1
    if not arguments.dry_run:
        documents.mark_recency_ready()
        print("marker written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
