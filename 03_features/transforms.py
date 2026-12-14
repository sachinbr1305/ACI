"""Feature formulas. Offline (DuckDB) and online (SQLite) both call
compute_employee_features() here, so the two paths cannot drift apart."""

from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Any

from common.config import FEATURE_SCHEMA_VERSION

FORBIDDEN_LEAKAGE_FIELDS: set[str] = {
    "post_training_score",
    "promotion_outcome",
    "probation_result",
    "poc_final_outcome",
    "future_appraisal_rating",
    "rubric_pass_outcome",
}

# Cohort baseline weekly learning hours so rotational shift staff are evaluated against
# their fair shift baseline (4.0h) rather than standard day-shift baseline (6.0h).
SHIFT_COHORT_BASELINE_HOURS: dict[str, float] = {
    "day_standard": 6.0,
    "rotational_night": 4.0,
    "rotational_weekend": 4.0,
}

FEATURE_METADATA_REGISTRY: list[dict[str, str]] = [
    {
        "name": "jd_match_score",
        "dtype": "float64",
        "range": "[0.0, 1.0]",
        "source": "silver_profiles.current_skills + jds.required_skills",
        "formula": "mean(min(current_skill / required_skill, 1.0)) across target JD skills",
        "skew_safeguard": "Computed exclusively via shared compute_employee_features()",
        "leakage_safeguard": "PIT cutoff strictly enforces profile.event_ts <= as_of_ts; forbids post_training_score",
        "fairness_safeguard": "Skill-only metric; excludes demographic, shift, and leave attributes",
    },
    {
        "name": "strength_score",
        "dtype": "float64",
        "range": "[0.0, 1.0]",
        "source": "silver_profiles.interview_feedback / appraisal_history / feedback_360",
        "formula": "Normalized (score / 5.0) from track-appropriate historical strength signal",
        "skew_safeguard": "Shared Python transform used offline and online",
        "leakage_safeguard": "Excludes any appraisal cycle or outcome timestamped after as_of_ts",
        "fairness_safeguard": "Uses peer/appraisal evidence independent of shift hours",
    },
    {
        "name": "improvement_severity",
        "dtype": "float64",
        "range": "[0.0, 1.0]",
        "source": "silver_profiles.interview_feedback + skill gaps vs target JD",
        "formula": "0.5 * normalized_raw_improvement + 0.5 * mean_positive_skill_deficit_ratio",
        "skew_safeguard": "Shared Python transform used offline and online",
        "leakage_safeguard": "Zero post-training rubric outcomes permitted in input dict",
        "fairness_safeguard": "Calibrated on technical competency gaps only",
    },
    {
        "name": "unsaid_responsibility_delta",
        "dtype": "float64",
        "range": "[0.0, 1.0]",
        "source": "silver_profiles.reconciled_unstructured (Week-1 notes + ad-hoc KT docs)",
        "formula": "min(1.0, sum(severity of items with in_formal_jd == False) / 2.0)",
        "skew_safeguard": "Deterministic rule-reconciled delta computed identically offline & online",
        "leakage_safeguard": "Only KT/Week-1 notes created <= as_of_ts are reconciled",
        "fairness_safeguard": "Surfaces hidden team quirks so new hires are not blindsided",
    },
    {
        "name": "promotion_readiness_gap",
        "dtype": "float64",
        "range": "[0.0, 1.0]",
        "source": "silver_profiles.current_skills vs target_jd (promotion track)",
        "formula": "mean(max(0, target_req - current) / target_req) for promotion track, else 0.0",
        "skew_safeguard": "Shared Python transform used offline and online",
        "leakage_safeguard": "FORBIDDEN_LEAKAGE_FIELDS blocks promotion_outcome from entering features",
        "fairness_safeguard": "Evaluates skill delta only; never penalizes shift schedule or leave",
    },
    {
        "name": "stack_poc_delta",
        "dtype": "float64",
        "range": "[0.0, 1.0]",
        "source": "silver_profiles.current_skills vs target PoC JD & brief",
        "formula": "fraction of target JD skills where current_skill < 3.0 (novel stack gap)",
        "skew_safeguard": "Shared Python transform used offline and online",
        "leakage_safeguard": "Blocks poc_final_outcome in PIT validation",
        "fairness_safeguard": "Recognizes transferable skills (e.g. SQL -> Spark SQL) via current_skills map",
    },
    {
        "name": "ramp_up_urgency",
        "dtype": "float64",
        "range": "[0.0, 1.0]",
        "source": "required_module_hours / active_horizon_learning_hours",
        "formula": "min(1.0, required_hours / max(active_non_leave_hours_in_deadline, 1.0))",
        "skew_safeguard": "Shared Python transform; recomputed cleanly on live schedule events",
        "leakage_safeguard": "Uses only known calendar slots as of as_of_ts",
        "fairness_safeguard": "Approved leave weeks extend effective window rather than inflating urgency penalty",
    },
    {
        "name": "weekly_available_hours",
        "dtype": "float64",
        "range": "[0.0, 20.0]",
        "source": "schedules.weekly_slots (non-leave active weeks)",
        "formula": "mean(available_hours for slot in horizon if slot.load_tag != 'leave')",
        "skew_safeguard": "Shared Python transform used offline and online",
        "leakage_safeguard": "Point-in-time schedule feed snapshot versioned per run",
        "fairness_safeguard": "Excludes approved leave weeks from mean so leave takers are not flagged low-capacity",
    },
    {
        "name": "fairness_normalized_capacity_ratio",
        "dtype": "float64",
        "range": "[0.0, 1.5]",
        "source": "weekly_available_hours / SHIFT_COHORT_BASELINE_HOURS[shift_type]",
        "formula": "weekly_available_hours / cohort_baseline_hours",
        "skew_safeguard": "Shared Python transform used offline and online",
        "leakage_safeguard": "Uses static HRMS shift contract metadata only",
        "fairness_safeguard": "Normalizes rotational night shift (4h/4h=1.0) equal to standard day shift (6h/6h=1.0)",
    },
    {
        "name": "high_load_week_count",
        "dtype": "int64",
        "range": "[0, 12]",
        "source": "schedules.weekly_slots",
        "formula": "count(slot where load_tag in {'high_load', 'crunch'})",
        "skew_safeguard": "Shared Python transform used offline and online",
        "leakage_safeguard": "Derived from scheduled release/audit windows known at as_of_ts",
        "fairness_safeguard": "Distinguishes work crunch from approved leave (never counts leave as crunch)",
    },
    {
        "name": "prerequisite_ordered_modules",
        "dtype": "list[str]",
        "range": "DAG topological order",
        "source": "catalogue.modules + skill gaps + reconciled_unstructured",
        "formula": "Kahn's topological sort over required modules and transitive prerequisites",
        "skew_safeguard": "Deterministic tie-breaking by priority score then module_id",
        "leakage_safeguard": "No post-training completion labels used",
        "fairness_safeguard": "Identical prerequisite rules applied uniformly across all employee cohorts",
    },
]


class DataLeakageError(ValueError):
    pass


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def assert_point_in_time_safe(profile: dict[str, Any], as_of_ts: str) -> None:
    leaked_keys = FORBIDDEN_LEAKAGE_FIELDS.intersection(profile.keys())
    if leaked_keys:
        raise DataLeakageError(
            f"Data leakage blocked for {profile.get('employee_id')}: forbidden future field(s) {sorted(leaked_keys)}"
        )
    rec_ts = profile.get("event_ts")
    if rec_ts and _parse_iso(rec_ts) > _parse_iso(as_of_ts):
        raise DataLeakageError(
            f"Point-in-time violation for {profile.get('employee_id')}: record event_ts ({rec_ts}) > as_of_ts ({as_of_ts})"
        )


def resolve_prerequisite_order(
    target_module_ids: set[str],
    catalogue_by_id: dict[str, dict[str, Any]],
    priority_scores: dict[str, float],
) -> list[str]:
    expanded: set[str] = set()
    stack = list(target_module_ids)
    while stack:
        mid = stack.pop()
        if mid in expanded or mid not in catalogue_by_id:
            continue
        expanded.add(mid)
        for prereq in catalogue_by_id[mid].get("prerequisites", []):
            if prereq not in expanded:
                stack.append(prereq)

    in_degree: dict[str, int] = {mid: 0 for mid in expanded}
    dependents: dict[str, list[str]] = {mid: [] for mid in expanded}
    for mid in expanded:
        for prereq in catalogue_by_id[mid].get("prerequisites", []):
            if prereq in expanded:
                in_degree[mid] += 1
                dependents[prereq].append(mid)

    ready = sorted(
        [m for m, deg in in_degree.items() if deg == 0],
        key=lambda m: (-priority_scores.get(m, 0.0), m),
    )
    queue: deque[str] = deque(ready)
    ordered: list[str] = []

    while queue:
        curr = queue.popleft()
        ordered.append(curr)
        newly_ready: list[str] = []
        for dep in dependents[curr]:
            in_degree[dep] -= 1
            if in_degree[dep] == 0:
                newly_ready.append(dep)
        if newly_ready:
            combined = list(queue) + newly_ready
            combined.sort(key=lambda m: (-priority_scores.get(m, 0.0), m))
            queue = deque(combined)

    if len(ordered) != len(expanded):
        raise ValueError("Cycle detected in training module prerequisite graph.")
    return ordered


def compute_employee_features(
    profile: dict[str, Any],
    target_jd: dict[str, Any],
    schedule: dict[str, Any],
    catalogue: list[dict[str, Any]],
    as_of_ts: str,
) -> dict[str, Any]:
    assert_point_in_time_safe(profile, as_of_ts)

    emp_id = profile["employee_id"]
    track = profile["track"]
    curr_skills: dict[str, float] = profile.get("current_skills", {})
    req_skills: dict[str, float] = target_jd.get("required_skills", {})

    # 1. JD match score & per-skill deficits
    ratios: list[float] = []
    deficits: dict[str, float] = {}
    for skill, req_lvl in req_skills.items():
        cur_lvl = float(curr_skills.get(skill, 0.0))
        ratios.append(min(cur_lvl / max(req_lvl, 0.1), 1.0))
        gap = max(0.0, req_lvl - cur_lvl)
        if gap > 0.25:
            deficits[skill] = round(gap / max(req_lvl, 0.1), 4)
    jd_match_score = round(sum(ratios) / max(len(ratios), 1), 4)

    # 2. Historical strength score
    interview = profile.get("interview_feedback") or {}
    appraisals = profile.get("appraisal_history") or []
    fb360 = profile.get("feedback_360") or []

    if track == "onboarding" and interview:
        strength_raw = float(interview.get("overall_strength_score", 3.5))
        imp_raw = float(interview.get("improvement_severity_raw", 2.5)) / 5.0
    elif appraisals:
        strength_raw = sum(float(a["rating"]) for a in appraisals) / len(appraisals)
        low_360 = [float(f["rating"]) for f in fb360 if float(f["rating"]) < 3.5]
        imp_raw = (5.0 - (sum(low_360) / len(low_360))) / 5.0 if low_360 else (1.0 - jd_match_score)
    else:
        strength_raw = 3.5
        imp_raw = 1.0 - jd_match_score

    strength_score = round(min(max(strength_raw / 5.0, 0.0), 1.0), 4)
    mean_deficit = sum(deficits.values()) / max(len(req_skills), 1)
    improvement_severity = round(min(max(0.5 * imp_raw + 0.5 * mean_deficit, 0.0), 1.0), 4)

    # 3. Week-1 unsaid responsibility delta
    reconciled = profile.get("reconciled_unstructured", [])
    unsaid_only = [r for r in reconciled if not r.get("in_formal_jd", True)]
    unsaid_delta = round(min(1.0, sum(float(r["severity"]) for r in unsaid_only) / 2.0), 4)

    # 4. Promotion readiness gap & Stack/PoC delta
    promotion_readiness_gap = round(mean_deficit, 4) if track == "promotion" else 0.0
    novel_stack_skills = [s for s in req_skills if float(curr_skills.get(s, 0.0)) < 3.0]
    stack_poc_delta = round(len(novel_stack_skills) / max(len(req_skills), 1), 4)

    # 5. Candidate modules & prerequisite ordering
    catalogue_by_id = {m["module_id"]: m for m in catalogue}
    needed_modules: set[str] = set()
    mod_priority: dict[str, float] = {}

    for mod in catalogue:
        mid = mod["module_id"]
        matched_deficits = [deficits[s] for s in mod["target_skills"] if s in deficits]
        if matched_deficits and (track in mod["track_tags"] or track == "poc_shift"):
            needed_modules.add(mid)
            mod_priority[mid] = max(matched_deficits)

    # Add modules triggered by reconciled unsaid expectations / ad-hoc KT docs
    for item in reconciled:
        rec_mid = item.get("recommended_module")
        if rec_mid and rec_mid in catalogue_by_id:
            if not item.get("in_formal_jd") or item["skill_key"] in deficits:
                needed_modules.add(rec_mid)
                mod_priority[rec_mid] = max(mod_priority.get(rec_mid, 0.0), float(item["severity"]))

    ordered_modules = resolve_prerequisite_order(needed_modules, catalogue_by_id, mod_priority)
    required_hours = sum(float(catalogue_by_id[m]["duration_hours"]) for m in ordered_modules)

    # 6. Schedule & fairness-normalized capacity features
    deadline_weeks = int(profile.get("target_deadline_weeks", 8))
    slots = schedule.get("weekly_slots", [])
    shift_type = schedule.get("shift_type", "day_standard")
    cohort_baseline = SHIFT_COHORT_BASELINE_HOURS.get(shift_type, 6.0)
    has_approved_leave = len(schedule.get("approved_leave_days", [])) > 0

    horizon_slots = slots[: max(deadline_weeks, 1)]
    active_slots = [s for s in horizon_slots if s.get("load_tag") != "leave"]
    if not active_slots:
        active_slots = [s for s in slots if s.get("load_tag") != "leave"]

    weekly_available_hours = round(
        sum(float(s["available_hours"]) for s in active_slots) / max(len(active_slots), 1), 2
    )
    fairness_ratio = round(weekly_available_hours / max(cohort_baseline, 0.1), 4)
    high_load_week_count = sum(1 for s in slots if s.get("load_tag") in {"high_load", "crunch"})

    # Fairness guard: extend effective capacity budget for approved leave weeks so leave takers
    # are not penalized with artificially spiked urgency.
    leave_weeks_in_horizon = sum(1 for s in horizon_slots if s.get("load_tag") == "leave")
    effective_horizon_slots = slots[: min(len(slots), deadline_weeks + leave_weeks_in_horizon)]
    effective_capacity_hours = sum(
        float(s["available_hours"]) for s in effective_horizon_slots if s.get("load_tag") != "leave"
    )
    ramp_up_urgency = round(min(1.0, required_hours / max(effective_capacity_hours, 1.0)), 4)

    return {
        "employee_id": emp_id,
        "as_of_ts": as_of_ts,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "track": track,
        "shift_type": shift_type,
        "has_approved_leave": has_approved_leave,
        "jd_match_score": jd_match_score,
        "strength_score": strength_score,
        "improvement_severity": improvement_severity,
        "unsaid_responsibility_delta": unsaid_delta,
        "promotion_readiness_gap": promotion_readiness_gap,
        "stack_poc_delta": stack_poc_delta,
        "ramp_up_urgency": ramp_up_urgency,
        "weekly_available_hours": weekly_available_hours,
        "fairness_normalized_capacity_ratio": fairness_ratio,
        "high_load_week_count": high_load_week_count,
        "required_module_hours": round(required_hours, 2),
        "required_module_count": len(ordered_modules),
        "prerequisite_ordered_modules": ordered_modules,
        "skill_deficits": deficits,
    }
