"""Role-based field filtering for Silver records, with an access audit log."""

from __future__ import annotations

import copy
from typing import Any

from common.storage import OLTPStore

# Role-Based Access Control (RBAC) visibility policy per sensitive HR/L&D field.
# Aligned with DPDP Act 2023 purpose limitation & data minimization principles.
RBAC_FIELD_POLICY: dict[str, set[str]] = {
    "employee": {
        "employee_id",
        "full_name",
        "track",
        "department",
        "target_jd_id",
        "target_jd_version",
        "current_skills",
        "reconciled_unstructured",
        "learning_plan_summary",
    },
    "hiring_manager": {
        "employee_id",
        "full_name",
        "track",
        "department",
        "target_jd_id",
        "target_jd_version",
        "current_skills",
        "interview_feedback",
        "week1_unsaid_notes",
        "reconciled_unstructured",
        "schedule_capacity_summary",
    },
    "reporting_manager": {
        "employee_id",
        "full_name",
        "track",
        "department",
        "current_jd_id",
        "target_jd_id",
        "target_jd_version",
        "current_skills",
        "appraisal_history",
        "feedback_360",
        "schedule_capacity_summary",
    },
    "poc_manager": {
        "employee_id",
        "full_name",
        "track",
        "department",
        "target_jd_id",
        "target_jd_version",
        "current_skills",
        "poc_brief",
        "reconciled_unstructured",
        "schedule_capacity_summary",
    },
    "ld_partner": {
        "employee_id",
        "track",
        "department",
        "target_jd_id",
        "target_jd_version",
        "reconciled_unstructured",
        "schedule_capacity_summary",
        # Notice: L&D Partner CANNOT read raw interview notes, 360 raw comments, or leave medical reasons.
    },
    "sme_assessor": {
        "employee_id",
        "full_name",
        "track",
        "target_jd_id",
        "current_skills",
        "reconciled_unstructured",
        # Notice: SME Assessor sees ONLY technical rubric/skill context; zero interview/appraisal/calendar details.
    },
}

DPDP_CONTROLS_SUMMARY: dict[str, Any] = {
    "act": "Digital Personal Data Protection (DPDP) Act, 2023 (India)",
    "lawful_basis": "Explicit notice + purpose-bound employee consent (`consent_dpdp_granted=true`) recorded with UTC timestamp.",
    "purpose_limitation": "Personal skill, feedback, and calendar signals used strictly for L&D planning and timeline adjustment; automated promotion approval or probation failure is prohibited.",
    "data_minimization": "Statutory IDs (Aadhaar, PAN) and personal contact info are scrubbed before Silver; calendar feeds ingest only numeric learning-hour capacity and coarse load tags, never medical/personal leave reasons.",
    "retention_and_erasure": "Bronze raw payloads retained 90 days; Silver/OLAP records retained 365 days post-cycle or purged upon employee erasure request via cryptographic tombstone.",
}


def apply_rbac_view(
    record: dict[str, Any],
    actor_role: str,
    actor_id: str,
    oltp: OLTPStore | None = None,
) -> dict[str, Any]:
    allowed = RBAC_FIELD_POLICY.get(actor_role)
    if allowed is None:
        if oltp:
            oltp.log_access(
                actor_role=actor_role,
                actor_id=actor_id,
                target_employee_id=record.get("employee_id", "UNKNOWN"),
                resource="silver_employee_profile",
                decision="DENY_UNKNOWN_ROLE",
                redacted_fields=list(record.keys()),
            )
        raise PermissionError(f"Unknown RBAC role: {actor_role}")

    projected: dict[str, Any] = {}
    redacted: list[str] = []
    for key, val in record.items():
        if key in allowed:
            projected[key] = copy.deepcopy(val)
        else:
            redacted.append(key)

    if oltp:
        oltp.log_access(
            actor_role=actor_role,
            actor_id=actor_id,
            target_employee_id=record.get("employee_id", "UNKNOWN"),
            resource="silver_employee_profile",
            decision="ALLOW_FILTERED",
            redacted_fields=sorted(redacted),
        )
    return projected
