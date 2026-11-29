"""Bounded file adapters. Regulatory headers are normalized by an explicit local contract."""

import csv
from collections.abc import Iterable
from typing import Protocol

from apps.core.controls import Denied

from .schemas import Candidate, History

MAX_ROWS = 1000
MAX_LINE = 8192
CANDIDATE_HEADERS = frozenset(Candidate.model_fields) - {"authority_raw"}
HISTORY_HEADERS = frozenset(History.model_fields)
FMCSA_FIELDS = frozenset(
    {
        "record_id",
        "legal_name",
        "dba_name",
        "website_domain",
        "country",
        "state",
        "city",
        "usdot_number",
        "docket_number",
        "authority_label",
    }
)


class Discovery(Protocol):
    def candidates(self) -> Iterable[Candidate]: ...


def rows(stream, allowed, required):
    def bounded_lines():
        for line in stream:
            if len(line.encode()) > MAX_LINE or "\x00" in line:
                raise Denied("invalid_csv_line")
            yield line

    try:
        source = csv.DictReader(bounded_lines(), strict=True)
        cols = source.fieldnames or []
        if (
            len(set(cols)) != len(cols)
            or set(cols) - allowed
            or not required <= set(cols)
        ):
            raise Denied("invalid_csv_schema")
        for index, row in enumerate(source, start=1):
            if (
                index > MAX_ROWS
                or None in row
                or any(value is None for value in row.values())
            ):
                raise Denied("invalid_csv_row_or_limit")
            yield {k: v.strip() for k, v in row.items()}
    except csv.Error:
        raise Denied("invalid_csv") from None


class CSVDiscovery:
    def __init__(self, stream):
        self.stream = stream

    def candidates(self):
        for row in rows(self.stream, CANDIDATE_HEADERS, {"key", "legal_name"}):
            yield Candidate.model_validate({k: v for k, v in row.items() if v})


class FMCSAFile:
    """Accepts a curator-normalized export, preserving raw authority notation."""

    def __init__(self, stream):
        self.stream = stream

    def candidates(self):
        for row in rows(
            self.stream, FMCSA_FIELDS, {"record_id", "legal_name", "usdot_number"}
        ):
            raw = row.get("authority_label", "")
            # These are explicit English labels in our intake schema, not agency codes.
            attempt = raw.casefold()
            authority = (
                attempt
                if attempt in {"active", "inactive", "pending", "not_applicable"}
                else "unknown"
            )
            yield Candidate(
                key=row["record_id"],
                legal_name=row["legal_name"],
                trading_name=row.get("dba_name", ""),
                domain=row.get("website_domain", ""),
                country=row.get("country", ""),
                region=row.get("state", ""),
                city=row.get("city", ""),
                usdot=row["usdot_number"],
                docket=row.get("docket_number", ""),
                authority=authority,
                authority_raw=raw,
            )


class ApprovedSeeds(CSVDiscovery):
    def candidates(self):
        for candidate in super().candidates():
            if not candidate.domain:
                raise Denied("approved_domain_required")
            yield candidate


def history_rows(stream):
    for row in rows(stream, HISTORY_HEADERS, set()):
        yield History.model_validate({k: v for k, v in row.items() if v})
