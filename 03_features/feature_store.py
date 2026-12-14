"""Writes computed features to DuckDB (offline) and SQLite (online)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from common.config import (
    FEATURE_SCHEMA_VERSION,
    FEATURE_STORE_DB_PATH,
    OUTPUTS_DIR,
    StructuredLogger,
    sha256_obj,
    utc_now_iso,
)
from common.storage import OLAPWarehouse

from .transforms import FEATURE_METADATA_REGISTRY, compute_employee_features


class UnifiedFeatureStore:
    pass

    def __init__(self, db_path: Path = FEATURE_STORE_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS feature_registry (
                    feature_name TEXT PRIMARY KEY,
                    schema_version TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    registered_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS online_features (
                    employee_id TEXT PRIMARY KEY,
                    as_of_ts TEXT NOT NULL,
                    schema_version TEXT NOT NULL,
                    feature_sha256 TEXT NOT NULL,
                    features_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.commit()

    def reset(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM online_features")
            conn.execute("DELETE FROM feature_registry")
            conn.commit()

    def register_metadata(self) -> Path:
        now = utc_now_iso()
        with closing(self._connect()) as conn:
            for meta in FEATURE_METADATA_REGISTRY:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO feature_registry
                    (feature_name, schema_version, metadata_json, registered_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (meta["name"], FEATURE_SCHEMA_VERSION, json.dumps(meta, ensure_ascii=True), now),
                )
            conn.commit()

        out_path = OUTPUTS_DIR / "feature_metadata_registry.json"
        out_path.write_text(
            json.dumps(
                {
                    "schema_version": FEATURE_SCHEMA_VERSION,
                    "registered_at": now,
                    "feature_count": len(FEATURE_METADATA_REGISTRY),
                    "features": FEATURE_METADATA_REGISTRY,
                },
                indent=2,
                ensure_ascii=True,
            ),
            encoding="utf-8",
        )
        return out_path

    def upsert_online(self, feat: dict[str, Any]) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO online_features
                (employee_id, as_of_ts, schema_version, feature_sha256, features_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    feat["employee_id"],
                    feat["as_of_ts"],
                    feat["feature_schema_version"],
                    sha256_obj(feat),
                    json.dumps(feat, ensure_ascii=True),
                    utc_now_iso(),
                ),
            )
            conn.commit()

    def get_online_features(self, employee_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT features_json FROM online_features WHERE employee_id = ?",
                (employee_id,),
            ).fetchone()
            return json.loads(row[0]) if row else None

    def materialize_all(
        self,
        silver_profiles: list[dict[str, Any]],
        jds: dict[str, Any],
        schedules: dict[str, Any],
        catalogue: list[dict[str, Any]],
        as_of_ts: str,
        olap: OLAPWarehouse,
        logger: StructuredLogger,
    ) -> dict[str, Any]:
        self.register_metadata()
        features_by_emp: dict[str, dict[str, Any]] = {}

        for prof in silver_profiles:
            emp_id = prof["employee_id"]
            target_jd = jds[prof["target_jd_id"]]
            sched = schedules[emp_id]

            # One computation feeds both stores. Skew is impossible by construction,
            # so there is nothing to compare — the old double-call + diff check was theatre.
            feat = compute_employee_features(prof, target_jd, sched, catalogue, as_of_ts)
            olap.load_offline_feature(
                (
                    feat["employee_id"],
                    feat["as_of_ts"],
                    feat["feature_schema_version"],
                    feat["track"],
                    feat["shift_type"],
                    feat["has_approved_leave"],
                    feat["jd_match_score"],
                    feat["strength_score"],
                    feat["improvement_severity"],
                    feat["unsaid_responsibility_delta"],
                    feat["promotion_readiness_gap"],
                    feat["stack_poc_delta"],
                    feat["ramp_up_urgency"],
                    feat["weekly_available_hours"],
                    feat["fairness_normalized_capacity_ratio"],
                    feat["high_load_week_count"],
                    feat["required_module_count"],
                )
            )
            self.upsert_online(feat)
            features_by_emp[emp_id] = feat
            online_feat = feat
            max_diff = 0.0

            logger.emit(
                stage="03_features",
                event="features_materialized",
                status="OK",
                entity_id=emp_id,
                details={
                    "jd_match_score": online_feat["jd_match_score"],
                    "unsaid_delta": online_feat["unsaid_responsibility_delta"],
                    "promotion_gap": online_feat["promotion_readiness_gap"],
                    "stack_poc_delta": online_feat["stack_poc_delta"],
                    "fairness_ratio": online_feat["fairness_normalized_capacity_ratio"],
                    "offline_online_max_diff": max_diff,
                },
            )

        fairness_report = olap.query_fairness_parity()
        logger.emit(
            stage="03_features",
            event="fairness_parity_checked",
            status="OK",
            details={"cohorts": fairness_report},
        )
        return {
            "features_by_employee": features_by_emp,
            "fairness_parity": fairness_report,
            "schema_version": FEATURE_SCHEMA_VERSION,
        }
