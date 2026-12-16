"""Regression: "What was my salary in April 2025?" surfaces the April payslip.

A date-scoped query must return the April payslip and not the January and
February decoys. All three share one embedding axis, so only the ``date()``
filter can tell them apart.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from search.models import FilterCandidates, PlannedSpec, RetrievalPlan
from search.retriever import Retriever, resolve_specs
from store.models import ChunkInput, DocumentMeta
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.integration.conftest import (
    AXIS_BOILER as _AXIS_SALARY,
    make_axis_embedding_client as _make_embedding_client,
    make_pipeline_settings as _make_settings,
)

# Shared by all three docs and the query, so only the date filter separates them.
_AXIS = _AXIS_SALARY

# Document ids for the three seeded payslips.
_DOC_APRIL = 101  # "Northwind Payslip ... 04/2025", created 2025-04-17
_DOC_FEB = 102  # "Northwind Payslip 02/2025",   created 2025-02-12
_DOC_JAN = 103  # "Northwind Payslip 01/2025",   created 2025-01-14


def _seed_payslip(
    store_writer: StoreWriter,
    *,
    document_id: int,
    title: str,
    text: str,
    created: str,
) -> None:
    """Upsert one payslip document with its own ``created`` date."""
    meta = DocumentMeta(
        id=document_id,
        title=title,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
        created=created,
        modified="2025-06-10T00:00:00+00:00",
        content_hash=f"hash-{document_id}",
        page_count=1,
    )
    chunk = ChunkInput(
        chunk_index=0,
        text=text,
        page_hint=1,
        embedding=list(_AXIS),
    )
    store_writer.upsert_document(meta, [chunk])


def _seed_all(store_writer: StoreWriter) -> None:
    """Seed the three payslip documents used by every test in this module."""
    _seed_payslip(
        store_writer,
        document_id=_DOC_APRIL,
        title="Northwind Payslip ... 04/2025",
        created="2025-04-17T00:00:00+00:00",
        text="Reg Salary 1875.40 Gross Pay 11875.40",
    )
    _seed_payslip(
        store_writer,
        document_id=_DOC_FEB,
        title="Northwind Payslip 02/2025",
        created="2025-02-12T00:00:00+00:00",
        text="Basic Salary 100.00",
    )
    _seed_payslip(
        store_writer,
        document_id=_DOC_JAN,
        title="Northwind Payslip 01/2025",
        created="2025-01-14T00:00:00+00:00",
        text="Basic Salary 100.00",
    )


class TestDateFilterExcludesDecoys:
    """Date-scoped specs retrieve only the April doc, not the decoys."""

    def test_date_scoped_specs_include_april_and_exclude_decoys(
        self, tmp_path: Any
    ) -> None:
        """The ``2025-04-01..2025-04-30`` filter keeps #101 and drops the decoys."""
        settings = _make_settings(tmp_path)
        store_writer = StoreWriter(settings)
        try:
            _seed_all(store_writer)
        finally:
            store_writer.close()

        store_reader = StoreReader(settings)
        try:
            retriever = Retriever(
                settings,
                store_reader,
                _make_embedding_client(_AXIS),
            )

            # Build two date-scoped planned specs mirroring the planner output
            # for "What was my salary in April 2025?".
            april_filter = FilterCandidates(
                correspondent=None,
                document_type=None,
                tags=(),
                date_from="2025-04-01",
                date_to="2025-04-30",
            )
            planned_specs = (
                PlannedSpec(
                    mode="semantic",
                    semantic="my salary gross pay April 2025",
                    keywords=(),
                    filter_guess=april_filter,
                    rationale="primary date-scoped salary spec",
                ),
                PlannedSpec(
                    mode="semantic",
                    semantic="my income April 2025",
                    keywords=(),
                    filter_guess=april_filter,
                    rationale="secondary date-scoped income spec",
                ),
            )
            plan = RetrievalPlan(specs=planned_specs)
            facets = store_reader.list_facets()
            specs = resolve_specs(
                plan,
                facets,
                ui_filters=None,
                today=date(2025, 6, 10),
            )

            chunks, _signal = retriever.retrieve(specs)

            returned_doc_ids = {chunk.document_id for chunk in chunks}

            # Boundary: April doc is included by the date filter.
            assert _DOC_APRIL in returned_doc_ids, (
                f"doc #{_DOC_APRIL} (created 2025-04-17) must be within "
                "the 2025-04-01..2025-04-30 window"
            )
            # Decoys are excluded by the date filter.
            assert _DOC_FEB not in returned_doc_ids, (
                f"doc #{_DOC_FEB} (created 2025-02-12) must be excluded "
                "by the April date filter"
            )
            assert _DOC_JAN not in returned_doc_ids, (
                f"doc #{_DOC_JAN} (created 2025-01-14) must be excluded "
                "by the April date filter"
            )
        finally:
            store_reader.close()
