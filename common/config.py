"""Paths, version strings, hashing helpers, and the JSONL logger."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RAW_INPUTS_DIR = DATA_DIR / "raw_inputs"
BRONZE_DIR = DATA_DIR / "bronze"
SILVER_DIR = DATA_DIR / "silver"
QUARANTINE_DIR = DATA_DIR / "quarantine"
STORES_DIR = DATA_DIR / "stores"
LOGS_DIR = PROJECT_ROOT / "logs"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"

OLTP_DB_PATH = STORES_DIR / "ld_oltp.db"
VECTOR_DB_PATH = STORES_DIR / "ld_vector.db"
OLAP_DB_PATH = STORES_DIR / "ld_olap.duckdb"
FEATURE_STORE_DB_PATH = STORES_DIR / "ld_feature_store.db"

PIPELINE_VERSION = "1.0.0"
RULES_VERSION = "rules-2026.04.v1"
FEATURE_SCHEMA_VERSION = "fs-2026.04.v1"


def ensure_directories() -> None:
    for folder in (BRONZE_DIR, SILVER_DIR, QUARANTINE_DIR, STORES_DIR, LOGS_DIR, OUTPUTS_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_obj(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class StructuredLogger:
    """Appends one JSON object per line to the run log."""

    def __init__(self, log_file: Path, run_id: str) -> None:
        self.log_file = log_file
        self.run_id = run_id
        self.log_file.parent.mkdir(parents=True, exist_ok=True)

    def emit(
        self,
        stage: str,
        event: str,
        status: str = "INFO",
        entity_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        entry = {
            "ts": utc_now_iso(),
            "run_id": self.run_id,
            "stage": stage,
            "event": event,
            "status": status,
            "entity_id": entity_id,
            "details": details or {},
        }
        with self.log_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=True) + "\n")
        return entry
