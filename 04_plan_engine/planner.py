"""Builds the v1 plan: ordered modules, rubric attached, manager approval pending."""

from __future__ import annotations

from typing import Any

from common.config import RULES_VERSION, StructuredLogger, sha256_obj, utc_now_iso
from common.storage import LocalVectorStore, OLAPWarehouse, OLTPStore

from .scheduler import allocate_modules_to_weeks, assert_prerequisites_preserved


def generate_initial_plan(
    profile: dict[str, Any],
    features: dict[str, Any],
    schedule: dict[str, Any],
    catalogue_by_id: dict[str, dict[str, Any]],
    active_rubrics: dict[str, dict[str, Any]],
    vector_store: LocalVectorStore,
    oltp: OLTPStore,
    olap: OLAPWarehouse,
    logger: StructuredLogger,
) -> dict[str, Any]:
    emp_id = profile["employee_id"]
    ordered_ids: list[str] = features["prerequisite_ordered_modules"]

    # Retrieve supporting ad-hoc KT / JD context from the local Vector Store
    query_terms = " ".join(features["skill_deficits"].keys())
    if profile.get("week1_unsaid_notes"):
        query_terms += " " + profile["week1_unsaid_notes"]
    if profile.get("poc_brief"):
        query_terms += " " + profile["poc_brief"]
    vector_hits = vector_store.search(query_terms, doc_types=["adhoc_doc", "jd", "module"], top_k=5)
    vec_score_by_mod = {
        h["metadata"].get("module_id"): h["score"]
        for h in vector_hits
        if h["doc_type"] == "module"
    }

    enriched_modules: list[dict[str, Any]] = []
    for idx, mid in enumerate(ordered_ids, start=1):
        mod = catalogue_by_id[mid]
        rubric = active_rubrics[mod["rubric_id"]]
        # Explain why this module was selected (gap-driven, prerequisite-driven, or unsaid-delta-driven)
        reasons = []
        for sk in mod["target_skills"]:
            if sk in features["skill_deficits"]:
                reasons.append(f"Closes JD skill deficit in '{sk}' (gap={features['skill_deficits'][sk]:.0%})")
        for unsaid in profile.get("reconciled_unstructured", []):
            if unsaid.get("recommended_module") == mid:
                tag = "Week-1 unsaid delta" if not unsaid["in_formal_jd"] else "Ad-hoc/PoC reinforcement"
                refs = [p["source_ref"] for p in unsaid["provenance_sources"]]
                reasons.append(f"{tag}: {unsaid['label']} (provenance: {', '.join(refs)})")
        if not reasons:
            reasons.append("Required foundational prerequisite for downstream target module")

        enriched_modules.append(
            {
                "sequence_order": idx,
                "module_id": mid,
                "title": mod["title"],
                "delivery_mode": mod["delivery_mode"],
                "duration_hours": float(mod["duration_hours"]),
                "prerequisites": list(mod["prerequisites"]),
                "target_skills": list(mod["target_skills"]),
                "vector_relevance_score": vec_score_by_mod.get(mid, 0.0),
                "selection_rationale": reasons,
                "evaluation_criteria": {
                    "rubric_id": rubric["rubric_id"],
                    "rubric_version": rubric["version"],
                    "practical_task": rubric["practical_task"],
                    "pass_threshold_pct": rubric["pass_threshold_pct"],
                    "reviewer_role": rubric["reviewer_role"],
                    "human_signoff_required": True,
                    "scoring_dimensions": rubric["scoring_dimensions"],
                },
            }
        )

    scheduled_modules, est_completion_week = allocate_modules_to_weeks(
        enriched_modules, schedule["weekly_slots"]
    )
    if not assert_prerequisites_preserved(scheduled_modules):
        raise RuntimeError(f"Initial plan violated prerequisite order for {emp_id}")

    total_hours = round(sum(m["duration_hours"] for m in scheduled_modules), 2)
    deadline_weeks = int(profile["target_deadline_weeks"])

    plan_body = {
        "plan_id": f"PLAN-{emp_id}-v1",
        "employee_id": emp_id,
        "employee_name": profile["full_name"],
        "track": profile["track"],
        "department": profile["department"],
        "target_jd_id": profile["target_jd_id"],
        "target_jd_version": profile["target_jd_version"],
        "plan_version": 1,
        "status": "DRAFT_AWAITING_APPROVAL",
        "human_approval_state": "PENDING_MANAGER_APPROVAL",
        "approver_role": profile["manager_role"],
        "guardrails": {
            "ai_posture": "RECOMMEND_AND_DRAFT_ONLY",
            "auto_approve_promotion": False,
            "auto_fail_probation": False,
            "human_review_required_for_signoff": True,
        },
        "rules_version": RULES_VERSION,
        "feature_schema_version": features["feature_schema_version"],
        "total_hours": total_hours,
        "target_deadline_weeks": deadline_weeks,
        "estimated_completion_week": est_completion_week,
        "retrieved_supporting_docs": [
            {"doc_id": h["doc_id"], "title": h["title"], "score": h["score"]}
            for h in vector_hits
            if h["doc_type"] in {"adhoc_doc", "jd"}
        ],
        "modules": scheduled_modules,
    }
    plan_body["plan_sha256"] = sha256_obj(plan_body)
    plan_body["created_at"] = utc_now_iso()

    oltp.save_plan(plan_body)
    olap.load_plan_metric(
        (
            plan_body["plan_id"],
            emp_id,
            plan_body["track"],
            1,
            total_hours,
            est_completion_week,
            deadline_weeks,
            max(0, est_completion_week - deadline_weeks),
            0.0,
        )
    )

    logger.emit(
        stage="04_plan_engine",
        event="plan_generated",
        status="OK",
        entity_id=emp_id,
        details={
            "plan_id": plan_body["plan_id"],
            "track": plan_body["track"],
            "module_count": len(scheduled_modules),
            "total_hours": total_hours,
            "estimated_completion_week": est_completion_week,
            "human_approval_state": plan_body["human_approval_state"],
        },
    )
    return plan_body
