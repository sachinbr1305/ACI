"""Stage 1: load the four input categories into Bronze, index docs for search,
and reconcile Week-1 / PoC notes against the formal JD."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from common.config import PROJECT_ROOT, RAW_INPUTS_DIR, StructuredLogger, sha256_file
from common.storage import LocalVectorStore, write_bronze_jsonl

# Deterministic keyword-to-competency reconciliation rules for unstructured notes & ad-hoc docs.
UNSAID_AND_POC_PATTERNS: list[dict[str, Any]] = [
    {
        "skill_key": "legacy_jenkins_ops",
        "label": "Legacy Jenkins Lock-File & Rollback Quirk",
        "keywords": ["pay_deploy.lock", "jenkins", "rollback", "lock file"],
        "severity": 0.85,
        "recommended_module": "MOD-OPS-UNSAID-101",
    },
    {
        "skill_key": "finance_ops_reconciliation",
        "label": "Informal Tuesday Finance Ops CSV Settlement Digest",
        "keywords": ["finance ops", "tuesday", "csv", "settlement", "reconciliation"],
        "severity": 0.80,
        "recommended_module": "MOD-OPS-UNSAID-101",
    },
    {
        "skill_key": "kafka_dlq_patterns",
        "label": "Kafka Poison-Pill DLQ Replay Runbook",
        "keywords": ["dlq", "poison-pill", "dead-letter", "replay"],
        "severity": 0.75,
        "recommended_module": "MOD-KAFKA-101",
    },
    {
        "skill_key": "delta_lake_medallion",
        "label": "Databricks Delta Lake Medallion (Bronze/Silver/Gold)",
        "keywords": ["delta lake", "medallion", "unity catalog", "bronze", "silver"],
        "severity": 0.90,
        "recommended_module": "MOD-DELTA-201",
    },
    {
        "skill_key": "aws_s3_iam_security",
        "label": "AWS S3 Least-Privilege IAM Role Boundary",
        "keywords": ["iam", "least-privilege", "s3", "kms"],
        "severity": 0.85,
        "recommended_module": "MOD-AWS-101",
    },
    {
        "skill_key": "vector_rag_eval",
        "label": "Vector RAG Groundedness & Citation Evaluation",
        "keywords": ["vector rag", "grounded", "groundedness", "citation", "faithfulness"],
        "severity": 0.90,
        "recommended_module": "MOD-RAG-301",
    },
]


def load_with_retry(
    loader: Callable[[], Any],
    logger: StructuredLogger,
    source_name: str,
    max_attempts: int = 3,
    base_delay_sec: float = 0.05,
) -> Any:
    last_err: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            result = loader()
            logger.emit(
                stage="01_ingestion",
                event="source_loaded",
                status="OK",
                entity_id=source_name,
                details={"attempt": attempt},
            )
            return result
        except Exception as exc:  # pragma: no cover - defensive retry path
            last_err = exc
            logger.emit(
                stage="01_ingestion",
                event="source_load_retry",
                status="WARN",
                entity_id=source_name,
                details={"attempt": attempt, "error": str(exc)},
            )
            time.sleep(base_delay_sec * attempt)
    raise RuntimeError(f"Failed to ingest {source_name} after {max_attempts} attempts") from last_err


def parse_adhoc_document(path: Path) -> dict[str, Any]:
    raw_text = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    for line in raw_text.splitlines()[:15]:
        m = re.match(r"^\s*[-*]?\s*([a-zA-Z_-]+)\s*:\s*(.+?)\s*$", line)
        if m:
            key = m.group(1).strip().lower().replace("-", "_")
            val = m.group(2).strip().strip("`*")
            if key in {"doc_id", "linked_jd", "linked_employee", "author_role", "created_date", "title"}:
                meta[key] = val

    return {
        "doc_id": meta.get("doc_id", path.stem.upper()),
        "filename": path.name,
        "doc_format": path.suffix.lstrip("."),
        "linked_jd": meta.get("linked_jd", "UNKNOWN"),
        "linked_employee": meta.get("linked_employee", "UNKNOWN"),
        "author_role": meta.get("author_role", "Unknown"),
        "created_date": meta.get("created_date", "2026-04-04"),
        "content": raw_text,
        "source_sha256": sha256_file(path),
    }


def reconcile_unstructured_against_jd(
    profile: dict[str, Any],
    jd_registry: dict[str, Any],
    adhoc_docs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    # Keyword-match Week-1 notes, PoC briefs, and linked KT docs against the JD.
    # Anything not in the JD's required_skills comes back as an unsaid delta.
    emp_id = profile["employee_id"]
    target_jd = jd_registry.get(profile.get("target_jd_id") or "", {})
    formal_skills = set(target_jd.get("required_skills", {}).keys())

    sources: list[tuple[str, str, str]] = []
    if profile.get("week1_unsaid_notes"):
        sources.append(("week1_unsaid_notes", f"{emp_id}:week1_notes", profile["week1_unsaid_notes"]))
    if profile.get("poc_brief"):
        sources.append(("poc_brief", f"{emp_id}:poc_brief", profile["poc_brief"]))
    for doc in adhoc_docs:
        if doc.get("linked_employee") == emp_id:
            sources.append(("adhoc_doc", doc["doc_id"], doc["content"]))

    extracted: dict[str, dict[str, Any]] = {}
    for source_type, source_ref, text in sources:
        lower = text.lower()
        for rule in UNSAID_AND_POC_PATTERNS:
            matched_kw = [kw for kw in rule["keywords"] if kw in lower]
            if len(matched_kw) >= 2 or (len(matched_kw) == 1 and rule["skill_key"] in {"legacy_jenkins_ops", "aws_s3_iam_security"}):
                sk = rule["skill_key"]
                in_formal_jd = sk in formal_skills
                reconciliation_status = (
                    "reinforces_formal_jd" if in_formal_jd else "unsaid_delta_not_in_jd"
                )
                if sk not in extracted:
                    extracted[sk] = {
                        "skill_key": sk,
                        "label": rule["label"],
                        "reconciliation_status": reconciliation_status,
                        "in_formal_jd": in_formal_jd,
                        "severity": rule["severity"],
                        "recommended_module": rule["recommended_module"],
                        "matched_keywords": matched_kw,
                        "provenance_sources": [{"source_type": source_type, "source_ref": source_ref}],
                    }
                else:
                    existing_refs = {p["source_ref"] for p in extracted[sk]["provenance_sources"]}
                    if source_ref not in existing_refs:
                        extracted[sk]["provenance_sources"].append(
                            {"source_type": source_type, "source_ref": source_ref}
                        )

    return list(extracted.values())


def run_ingestion(
    run_id: str,
    logger: StructuredLogger,
    vector_store: LocalVectorStore,
    raw_dir: Path = RAW_INPUTS_DIR,
) -> dict[str, Any]:
    profiles_raw = load_with_retry(
        lambda: json.loads((raw_dir / "profiles.json").read_text(encoding="utf-8")),
        logger,
        "profiles.json",
    )
    jds_raw = load_with_retry(
        lambda: json.loads((raw_dir / "jds.json").read_text(encoding="utf-8")),
        logger,
        "jds.json",
    )
    catalogue_raw = load_with_retry(
        lambda: json.loads((raw_dir / "catalogue.json").read_text(encoding="utf-8")),
        logger,
        "catalogue.json",
    )
    rubrics_raw = load_with_retry(
        lambda: json.loads((raw_dir / "rubrics.json").read_text(encoding="utf-8")),
        logger,
        "rubrics.json",
    )
    schedules_raw = load_with_retry(
        lambda: json.loads((raw_dir / "schedules.json").read_text(encoding="utf-8")),
        logger,
        "schedules.json",
    )
    schedule_events_raw = load_with_retry(
        lambda: json.loads((raw_dir / "schedule_events.json").read_text(encoding="utf-8")),
        logger,
        "schedule_events.json",
    )

    adhoc_dir = raw_dir / "adhoc_docs"
    adhoc_docs: list[dict[str, Any]] = []
    if adhoc_dir.exists():
        for doc_path in sorted(adhoc_dir.iterdir()):
            if doc_path.is_file():
                adhoc_docs.append(
                    load_with_retry(lambda p=doc_path: parse_adhoc_document(p), logger, doc_path.name)
                )

    # 1. Persist immutable Bronze JSONL landing files for all 4 categories
    def _rel(p: Path) -> str:
        return p.relative_to(PROJECT_ROOT).as_posix()

    bronze_paths = {
        "employee_profiles": _rel(
            write_bronze_jsonl("employee_profiles", profiles_raw["records"], "profiles.json", run_id)
        ),
        "jds": _rel(
            write_bronze_jsonl("jds", list(jds_raw["active_jds"].values()), "jds.json", run_id)
        ),
        "learning_catalogue": _rel(
            write_bronze_jsonl("learning_catalogue", catalogue_raw["modules"], "catalogue.json", run_id)
        ),
        "rubrics": _rel(
            write_bronze_jsonl("rubrics", list(rubrics_raw["rubrics"].values()), "rubrics.json", run_id)
        ),
        "schedule_signals": _rel(
            write_bronze_jsonl(
                "schedule_signals",
                [{"employee_id": k, **v} for k, v in schedules_raw["employees"].items()],
                "schedules.json",
                run_id,
            )
        ),
        "schedule_events": _rel(
            write_bronze_jsonl("schedule_events", schedule_events_raw["events"], "schedule_events.json", run_id)
        ),
        "adhoc_documents": _rel(
            write_bronze_jsonl("adhoc_documents", adhoc_docs, "adhoc_docs/*", run_id)
        ),
    }

    # 2. Index JDs, training modules, rubrics, and ad-hoc docs into the Vector Store
    vector_store.clear()
    for jd_id, jd in jds_raw["active_jds"].items():
        if jd.get("status") == "active":
            skills_text = " ".join(jd["required_skills"].keys())
            vector_store.upsert_document(
                doc_id=f"JD::{jd_id}",
                doc_type="jd",
                title=jd["title"],
                content=f"{jd['summary']} Required skills: {skills_text}",
                metadata={"jd_id": jd_id, "version": jd["version"], "level": jd["level"]},
            )

    for mod in catalogue_raw["modules"]:
        skills_text = " ".join(mod["target_skills"])
        vector_store.upsert_document(
            doc_id=f"MOD::{mod['module_id']}",
            doc_type="module",
            title=mod["title"],
            content=f"{mod['description']} Skills: {skills_text} Tracks: {' '.join(mod['track_tags'])}",
            metadata={
                "module_id": mod["module_id"],
                "rubric_id": mod["rubric_id"],
                "duration_hours": mod["duration_hours"],
                "prerequisites": mod["prerequisites"],
            },
        )

    for rub_id, rub in rubrics_raw["rubrics"].items():
        if rub.get("status") == "active":
            dims = " ".join(d["dimension"] + " " + d["pass_criteria"] for d in rub["scoring_dimensions"])
            vector_store.upsert_document(
                doc_id=f"RUB::{rub_id}",
                doc_type="rubric",
                title=f"Rubric {rub_id} for {rub['module_id']}",
                content=f"{rub['practical_task']} {dims}",
                metadata={"rubric_id": rub_id, "module_id": rub["module_id"], "version": rub["version"]},
            )

    for doc in adhoc_docs:
        vector_store.upsert_document(
            doc_id=f"DOC::{doc['doc_id']}",
            doc_type="adhoc_doc",
            title=doc["filename"],
            content=doc["content"],
            metadata={
                "doc_id": doc["doc_id"],
                "linked_jd": doc["linked_jd"],
                "linked_employee": doc["linked_employee"],
                "source_sha256": doc["source_sha256"],
            },
        )

    # 3. Reconcile unstructured notes & ad-hoc docs against formal JDs (pre-Silver enrichment)
    reconciled_by_emp: dict[str, list[dict[str, Any]]] = {}
    for prof in profiles_raw["records"]:
        reconciled_by_emp[prof["employee_id"]] = reconcile_unstructured_against_jd(
            prof, jds_raw["active_jds"], adhoc_docs
        )

    logger.emit(
        stage="01_ingestion",
        event="ingestion_complete",
        status="OK",
        details={
            "profiles_ingested": len(profiles_raw["records"]),
            "jds_ingested": len(jds_raw["active_jds"]),
            "modules_ingested": len(catalogue_raw["modules"]),
            "rubrics_ingested": len(rubrics_raw["rubrics"]),
            "schedules_ingested": len(schedules_raw["employees"]),
            "adhoc_docs_ingested": len(adhoc_docs),
            "vector_docs_indexed": vector_store.count(),
            "bronze_files": list(bronze_paths.keys()),
        },
    )

    return {
        "profiles": profiles_raw["records"],
        "dataset_version": profiles_raw["dataset_version"],
        "jds": jds_raw["active_jds"],
        "catalogue": catalogue_raw["modules"],
        "catalogue_version": catalogue_raw["catalogue_version"],
        "rubrics": rubrics_raw["rubrics"],
        "rubric_version": rubrics_raw["rubric_catalogue_version"],
        "schedules": schedules_raw["employees"],
        "schedule_feed_version": schedules_raw["feed_version"],
        "schedule_events": schedule_events_raw["events"],
        "adhoc_docs": adhoc_docs,
        "reconciled_unstructured": reconciled_by_emp,
        "bronze_paths": bronze_paths,
    }
