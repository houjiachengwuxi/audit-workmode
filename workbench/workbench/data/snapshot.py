import hashlib
from dataclasses import dataclass


class SnapshotIsolationError(ValueError):
    pass


@dataclass(frozen=True)
class LedgerSnapshot:
    project_id: str
    entity_id: str
    entity_name: str
    accounting_standard: str
    fiscal_year: int
    period_from: str
    period_to: str
    source_path: str
    source_hash: str
    snapshot_id: str
    currency: str = "CNY"
    adjustment_version: int = 0

    @property
    def cache_key(self) -> str:
        return f"{self.project_id}:{self.snapshot_id}"


def make_snapshot_id(entity_id: str, fiscal_year: int, source_hash: str,
                     adjustment_version: int) -> str:
    raw = f"{entity_id}|{fiscal_year}|{source_hash}|{adjustment_version}"
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()
