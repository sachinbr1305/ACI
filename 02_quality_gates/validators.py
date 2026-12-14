"""Schema check plus the domain gates (consent, JD version, conflicts, PII, schedule)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator


class EmployeeProfileSchema(BaseModel):
    employee_id: str = Field(..., min_length=4)
    full_name: str = Field(..., min_length=2)
    corporate_email: str = Field(..., pattern=r"^[^@\s]+@acmecorp\.example$")
    track: Literal["onboarding", "promotion", "poc_shift"]
    department: str = Field(..., min_length=2)
    manager_id: str = Field(..., min_length=3)
    manager_role: str = Field(..., min_length=3)
    current_jd_id: str = Field(..., min_length=3)
    current_jd_version: str = Field(..., min_length=1)
    target_jd_id: str = Field(..., min_length=3)
    target_jd_version: str = Field(..., min_length=1)
    years_experience: float = Field(..., ge=0.0, le=50.0)
    consent_dpdp_granted: bool
    event_ts: str = Field(..., min_length=10)
    resume_text: str = Field(..., min_length=10)
    current_skills: dict[str, float] = Field(..., min_length=1)
    target_deadline_weeks: int = Field(..., ge=1, le=52)

    @field_validator("current_skills")
    @classmethod
    def check_skill_bounds(cls, v: dict[str, float]) -> dict[str, float]:
        for skill, score in v.items():
            if not (0.0 <= score <= 5.0):
                raise ValueError(f"Skill '{skill}' score {score} outside [0.0, 5.0]")
        return v


def evaluate_profile_gates(
    profile: dict[str, Any],
    jds: dict[str, Any],
    rubrics: dict[str, Any],
    schedules: dict[str, Any],
    pii_findings: list[dict[str, str]],
) -> dict[str, Any]:
    # BLOCK = quarantine. WARN = still goes to Silver, noted in quality_metadata.
    emp_id = profile.get("employee_id", "UNKNOWN")
    block_errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    # Gate 1: Schema & mandatory fields via Pydantic
    try:
        EmployeeProfileSchema.model_validate(profile)
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(p) for p in err["loc"])
            block_errors.append(
                {
                    "gate": "SCHEMA_AND_MANDATORY_FIELDS",
                    "severity": "BLOCK",
                    "field": loc,
                    "message": err["msg"],
                }
            )

    # Gate 2: DPDP Act 2023 explicit consent verification
    if not profile.get("consent_dpdp_granted"):
        block_errors.append(
            {
                "gate": "DPDP_CONSENT_REQUIRED",
                "severity": "BLOCK",
                "field": "consent_dpdp_granted",
                "message": "Explicit DPDP purpose-bound consent is missing or false.",
            }
        )

    # Gate 3: Active & current JD version check
    target_jd_id = profile.get("target_jd_id")
    target_jd_ver = profile.get("target_jd_version")
    jd_meta = jds.get(target_jd_id or "")
    if not jd_meta:
        block_errors.append(
            {
                "gate": "JD_REGISTRY_CHECK",
                "severity": "BLOCK",
                "field": "target_jd_id",
                "message": f"Target JD '{target_jd_id}' does not exist in active JD registry.",
            }
        )
    else:
        if jd_meta.get("status") != "active":
            block_errors.append(
                {
                    "gate": "OUTDATED_JD_VERSION",
                    "severity": "BLOCK",
                    "field": "target_jd_id",
                    "message": f"JD '{target_jd_id}' is '{jd_meta.get('status')}' (superseded by {jd_meta.get('superseded_by')}).",
                }
            )
        if not target_jd_ver or str(target_jd_ver) != str(jd_meta.get("version")):
            block_errors.append(
                {
                    "gate": "OUTDATED_JD_VERSION",
                    "severity": "BLOCK",
                    "field": "target_jd_version",
                    "message": f"Provided JD version '{target_jd_ver}' does not match active registry version '{jd_meta.get('version')}'.",
                }
            )

    # Gate 4: Rubric catalogue freshness check (ensure no deprecated rubrics referenced)
    deprecated_rubrics = [rid for rid, r in rubrics.items() if r.get("status") != "active"]
    if deprecated_rubrics:
        warnings.append(
            {
                "gate": "RUBRIC_CATALOGUE_HYGIENE",
                "severity": "WARN",
                "field": "rubrics",
                "message": f"Excluded {len(deprecated_rubrics)} deprecated rubric(s) from active mapping: {deprecated_rubrics}",
            }
        )

    # Gate 5: Sharp feedback conflict detection (rating spread >= 2.5 on same competency or panel)
    interview = profile.get("interview_feedback") or {}
    panel_scores = interview.get("panel_scores") or {}
    if len(panel_scores) >= 2:
        vals = list(panel_scores.values())
        spread = max(vals) - min(vals)
        if spread >= 2.5:
            block_errors.append(
                {
                    "gate": "SHARP_FEEDBACK_CONFLICT",
                    "severity": "BLOCK",
                    "field": "interview_feedback.panel_scores",
                    "message": f"Interviewer panel score spread is {spread:.1f} (>=2.5 threshold): {panel_scores}. Requires human calibration.",
                }
            )

    fb360 = profile.get("feedback_360") or []
    by_comp: dict[str, list[float]] = {}
    for entry in fb360:
        by_comp.setdefault(entry.get("competency", "general"), []).append(float(entry.get("rating", 0.0)))
    for comp, ratings in by_comp.items():
        if len(ratings) >= 2 and (max(ratings) - min(ratings)) >= 2.5:
            block_errors.append(
                {
                    "gate": "SHARP_FEEDBACK_CONFLICT",
                    "severity": "BLOCK",
                    "field": f"feedback_360.{comp}",
                    "message": f"360 feedback ratings for '{comp}' conflict sharply ({min(ratings)} vs {max(ratings)}).",
                }
            )

    # Gate 6: Missing schedule feed check
    if emp_id not in schedules:
        block_errors.append(
            {
                "gate": "MISSING_SCHEDULE_FEED",
                "severity": "BLOCK",
                "field": "schedules",
                "message": f"No HRMS schedule/capacity feed found for '{emp_id}'. Fallback: hold plan generation pending HRMS sync.",
            }
        )

    # Gate 7: Sensitive PII exposure policy
    # High-sensitivity statutory IDs (Aadhaar/PAN) trigger quarantine + mandatory masking;
    # casual phone/email in free text are auto-masked with a WARN audit entry.
    high_risk_pii = [f for f in pii_findings if f["pii_type"] in {"AADHAAR", "PAN"}]
    if high_risk_pii:
        block_errors.append(
            {
                "gate": "SENSITIVE_PII_EXPOSURE",
                "severity": "BLOCK",
                "field": ",".join(sorted({f["field"] for f in high_risk_pii})),
                "message": f"Detected {len(high_risk_pii)} statutory PII token(s) ({sorted({f['pii_type'] for f in high_risk_pii})}). Masked and quarantined per DPDP minimization.",
            }
        )
    elif pii_findings:
        warnings.append(
            {
                "gate": "PII_AUTO_MASKED",
                "severity": "WARN",
                "field": ",".join(sorted({f["field"] for f in pii_findings})),
                "message": f"Auto-masked {len(pii_findings)} personal contact token(s) before Silver write.",
            }
        )

    passed = len(block_errors) == 0
    return {
        "employee_id": emp_id,
        "passed": passed,
        "decision": "PASS_TO_SILVER" if passed else "QUARANTINE",
        "block_errors": block_errors,
        "warnings": warnings,
        "pii_findings_count": len(pii_findings),
        "fallback_action": (
            None
            if passed
            else {
                "route": "data/quarantine/",
                "notify_roles": ["L&D Partner", "HR Data Steward"],
                "plan_engine_behavior": "BLOCKED — fallback static onboarding checklist only; excluded from feature store & KPIs",
                "remediation_required": list(dict.fromkeys(e["gate"] for e in block_errors)),
            }
        ),
    }
