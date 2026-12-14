"""Bronze/Silver file writes, the TF-IDF search store, OLTP (SQLite), OLAP (DuckDB)."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

import duckdb

from common.config import (
    BRONZE_DIR,
    OLAP_DB_PATH,
    OLTP_DB_PATH,
    QUARANTINE_DIR,
    SILVER_DIR,
    VECTOR_DB_PATH,
    sha256_obj,
    utc_now_iso,
)

TOKEN_RE = re.compile(r"[a-z0-9_+#.-]{2,}")
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over",
    "must", "will", "have", "are", "was", "were", "has", "not", "all",
    "can", "using", "across", "their", "they", "per", "under", "about",
}


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]


def write_bronze_jsonl(category: str, records: list[dict[str, Any]], source_file: str, run_id: str) -> Path:
    BRONZE_DIR.mkdir(parents=True, exist_ok=True)
    out_path = BRONZE_DIR / f"{category}.jsonl"
    ingested_at = utc_now_iso()
    with out_path.open("w", encoding="utf-8") as fh:
        for idx, rec in enumerate(records):
            envelope = {
                "bronze_id": f"{category}-{idx + 1:04d}",
                "run_id": run_id,
                "category": category,
                "source_file": source_file,
                "ingested_at": ingested_at,
                "payload_sha256": sha256_obj(rec),
                "payload": rec,
            }
            fh.write(json.dumps(envelope, ensure_ascii=True) + "\n")
    return out_path


def write_silver_json(name: str, data: Any) -> Path:
    SILVER_DIR.mkdir(parents=True, exist_ok=True)
    out_path = SILVER_DIR / f"{name}.json"
    out_path.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf-8")
    return out_path


def write_quarantine_record(employee_id: str, envelope: dict[str, Any]) -> Path:
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    out_path = QUARANTINE_DIR / f"{employee_id}_quarantine.json"
    out_path.write_text(json.dumps(envelope, indent=2, ensure_ascii=True), encoding="utf-8")
    return out_path


class LocalVectorStore:
    # TF-IDF cosine over SQLite. Boring on purpose: same query, same ranking, every run.
    pass

    def __init__(self, db_path: Path = VECTOR_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    doc_id TEXT PRIMARY KEY,
                    doc_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    tf_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def clear(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM documents")
            conn.commit()

    def upsert_document(
        self,
        doc_id: str,
        doc_type: str,
        title: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        tokens = tokenize(f"{title} {content}")
        counts = Counter(tokens)
        total = max(len(tokens), 1)
        tf = {tok: round(cnt / total, 6) for tok, cnt in counts.items()}
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO documents
                (doc_id, doc_type, title, content, metadata_json, tf_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc_id,
                    doc_type,
                    title,
                    content,
                    json.dumps(metadata or {}, ensure_ascii=True),
                    json.dumps(tf, ensure_ascii=True),
                    utc_now_iso(),
                ),
            )
            conn.commit()

    def count(self) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) FROM documents").fetchone()
            return int(row[0]) if row else 0

    def search(
        self,
        query: str,
        doc_types: list[str] | None = None,
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        q_tokens = tokenize(query)
        if not q_tokens:
            return []

        with closing(self._connect()) as conn:
            if doc_types:
                placeholders = ",".join("?" for _ in doc_types)
                rows = conn.execute(
                    f"SELECT doc_id, doc_type, title, content, metadata_json, tf_json "
                    f"FROM documents WHERE doc_type IN ({placeholders})",
                    doc_types,
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT doc_id, doc_type, title, content, metadata_json, tf_json FROM documents"
                ).fetchall()

        if not rows:
            return []

        docs = []
        df: Counter[str] = Counter()
        for doc_id, doc_type, title, content, meta_s, tf_s in rows:
            tf_map = json.loads(tf_s)
            for tok in tf_map:
                df[tok] += 1
            docs.append((doc_id, doc_type, title, content, json.loads(meta_s), tf_map))

        n_docs = len(docs)
        idf = {tok: math.log((n_docs + 1) / (freq + 1)) + 1.0 for tok, freq in df.items()}

        q_counts = Counter(q_tokens)
        q_total = len(q_tokens)
        q_vec = {tok: (cnt / q_total) * idf.get(tok, 1.0) for tok, cnt in q_counts.items()}
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0

        scored = []
        for doc_id, doc_type, title, content, meta, tf_map in docs:
            d_vec = {tok: tf_val * idf.get(tok, 1.0) for tok, tf_val in tf_map.items()}
            d_norm = math.sqrt(sum(v * v for v in d_vec.values())) or 1.0
            dot = sum(q_vec[t] * d_vec.get(t, 0.0) for t in q_vec)
            sim = dot / (q_norm * d_norm)
            if sim > 0.0:
                scored.append(
                    {
                        "doc_id": doc_id,
                        "doc_type": doc_type,
                        "title": title,
                        "score": round(sim, 4),
                        "metadata": meta,
                        "snippet": content[:180],
                    }
                )
        scored.sort(key=lambda x: (-x["score"], x["doc_id"]))
        return scored[:top_k]


class OLTPStore:
    pass

    def __init__(self, db_path: Path = OLTP_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS learning_plans (
                    plan_id TEXT PRIMARY KEY,
                    employee_id TEXT NOT NULL,
                    track TEXT NOT NULL,
                    plan_version INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    human_approval_state TEXT NOT NULL,
                    approver_role TEXT NOT NULL,
                    total_hours REAL NOT NULL,
                    target_completion_week INTEGER NOT NULL,
                    rules_version TEXT NOT NULL,
                    plan_sha256 TEXT NOT NULL,
                    plan_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS timeline_diffs (
                    diff_id TEXT PRIMARY KEY,
                    employee_id TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    from_version INTEGER NOT NULL,
                    to_version INTEGER NOT NULL,
                    prerequisite_order_preserved INTEGER NOT NULL,
                    latency_ms REAL NOT NULL,
                    diff_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS access_audit_log (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    actor_role TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    target_employee_id TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    redacted_fields TEXT NOT NULL
                );
                """
            )
            conn.commit()

    def reset(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM learning_plans")
            conn.execute("DELETE FROM timeline_diffs")
            conn.execute("DELETE FROM access_audit_log")
            conn.commit()

    def save_plan(self, plan: dict[str, Any]) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO learning_plans
                (plan_id, employee_id, track, plan_version, status, human_approval_state,
                 approver_role, total_hours, target_completion_week, rules_version,
                 plan_sha256, plan_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan["plan_id"],
                    plan["employee_id"],
                    plan["track"],
                    plan["plan_version"],
                    plan["status"],
                    plan["human_approval_state"],
                    plan["approver_role"],
                    plan["total_hours"],
                    plan["estimated_completion_week"],
                    plan["rules_version"],
                    plan["plan_sha256"],
                    json.dumps(plan, ensure_ascii=True),
                    plan["created_at"],
                ),
            )
            conn.commit()

    def save_timeline_diff(self, diff: dict[str, Any]) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO timeline_diffs
                (diff_id, employee_id, event_id, from_version, to_version,
                 prerequisite_order_preserved, latency_ms, diff_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    diff["diff_id"],
                    diff["employee_id"],
                    diff["event_id"],
                    diff["from_version"],
                    diff["to_version"],
                    1 if diff["prerequisite_order_preserved"] else 0,
                    diff["recalc_latency_ms"],
                    json.dumps(diff, ensure_ascii=True),
                    diff["created_at"],
                ),
            )
            conn.commit()

    def log_access(
        self,
        actor_role: str,
        actor_id: str,
        target_employee_id: str,
        resource: str,
        decision: str,
        redacted_fields: list[str],
    ) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO access_audit_log
                (ts, actor_role, actor_id, target_employee_id, resource, decision, redacted_fields)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_now_iso(),
                    actor_role,
                    actor_id,
                    target_employee_id,
                    resource,
                    decision,
                    json.dumps(redacted_fields),
                ),
            )
            conn.commit()

    def get_latest_plan(self, employee_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT plan_json FROM learning_plans
                WHERE employee_id = ?
                ORDER BY plan_version DESC LIMIT 1
                """,
                (employee_id,),
            ).fetchone()
            return json.loads(row[0]) if row else None


class OLAPWarehouse:
    pass

    def __init__(self, db_path: Path = OLAP_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(str(self.db_path))

    def _init_schema(self) -> None:
        con = self._connect()
        try:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS silver_employees (
                    employee_id VARCHAR PRIMARY KEY,
                    track VARCHAR,
                    department VARCHAR,
                    target_jd_id VARCHAR,
                    target_jd_version VARCHAR,
                    shift_type VARCHAR,
                    approved_leave_days INTEGER,
                    pii_masked_count INTEGER,
                    unsaid_delta_count INTEGER,
                    event_ts TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS offline_features (
                    employee_id VARCHAR,
                    as_of_ts TIMESTAMP,
                    feature_schema_version VARCHAR,
                    track VARCHAR,
                    shift_type VARCHAR,
                    has_approved_leave BOOLEAN,
                    jd_match_score DOUBLE,
                    strength_score DOUBLE,
                    improvement_severity DOUBLE,
                    unsaid_responsibility_delta DOUBLE,
                    promotion_readiness_gap DOUBLE,
                    stack_poc_delta DOUBLE,
                    ramp_up_urgency DOUBLE,
                    weekly_available_hours DOUBLE,
                    fairness_normalized_capacity_ratio DOUBLE,
                    high_load_week_count INTEGER,
                    required_module_count INTEGER
                );
                CREATE TABLE IF NOT EXISTS plan_outcomes_analytics (
                    plan_id VARCHAR,
                    employee_id VARCHAR,
                    track VARCHAR,
                    plan_version INTEGER,
                    total_hours DOUBLE,
                    estimated_completion_week INTEGER,
                    deadline_weeks INTEGER,
                    deadline_slip_weeks INTEGER,
                    recalc_latency_ms DOUBLE
                );
                """
            ).fetchall()
        finally:
            con.close()

    def reset(self) -> None:
        con = self._connect()
        try:
            con.execute("DELETE FROM silver_employees").fetchall()
            con.execute("DELETE FROM offline_features").fetchall()
            con.execute("DELETE FROM plan_outcomes_analytics").fetchall()
        finally:
            con.close()

    def load_silver_employee(self, row: tuple[Any, ...]) -> None:
        con = self._connect()
        try:
            con.execute(
                "INSERT OR REPLACE INTO silver_employees VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                list(row),
            ).fetchall()
        finally:
            con.close()

    def load_offline_feature(self, row: tuple[Any, ...]) -> None:
        con = self._connect()
        try:
            con.execute(
                "INSERT INTO offline_features VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                list(row),
            ).fetchall()
        finally:
            con.close()

    def load_plan_metric(self, row: tuple[Any, ...]) -> None:
        con = self._connect()
        try:
            con.execute(
                "INSERT INTO plan_outcomes_analytics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                list(row),
            ).fetchall()
        finally:
            con.close()

    def query_fairness_parity(self) -> list[dict[str, Any]]:
        con = self._connect()
        try:
            rows = con.execute(
                """
                SELECT
                    CASE
                        WHEN shift_type != 'day_standard' THEN 'rotational_shift'
                        WHEN has_approved_leave THEN 'approved_leave'
                        ELSE 'standard_day'
                    END AS cohort,
                    COUNT(*) AS emp_count,
                    ROUND(AVG(weekly_available_hours), 2) AS avg_raw_hours,
                    ROUND(AVG(fairness_normalized_capacity_ratio), 3) AS avg_fairness_ratio,
                    ROUND(AVG(jd_match_score), 3) AS avg_jd_match
                FROM offline_features
                GROUP BY 1
                ORDER BY 1
                """
            ).fetchall()
            cols = ["cohort", "emp_count", "avg_raw_hours", "avg_fairness_ratio", "avg_jd_match"]
            return [dict(zip(cols, r)) for r in rows]
        finally:
            con.close()
