"""Packs modules into weekly slots and re-packs them when a schedule event lands.
Leave weeks get 0 hours; prerequisite order is checked after every re-pack."""

from __future__ import annotations

import copy
import time
from datetime import date, timedelta
from typing import Any

from common.config import StructuredLogger, sha256_obj, utc_now_iso
from common.storage import OLAPWarehouse, OLTPStore


def _add_days(iso_date: str, days: int) -> str:
    return (date.fromisoformat(iso_date) + timedelta(days=days)).isoformat()


def allocate_modules_to_weeks(
    ordered_modules: list[dict[str, Any]],
    weekly_slots: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    # Runs past the supplied slots get extra 6h weeks appended, so a module
    # is never silently dropped just because the horizon was short.
    slots = [copy.deepcopy(s) for s in weekly_slots]
    last_week_idx = slots[-1]["week_index"] if slots else 0
    last_week_start = slots[-1]["week_start"] if slots else "2026-04-06"
    remaining_cap: dict[int, float] = {
        s["week_index"]: (0.0 if s.get("load_tag") == "leave" else float(s["available_hours"]))
        for s in slots
    }
    slot_meta: dict[int, dict[str, Any]] = {s["week_index"]: s for s in slots}

    def _ensure_week(w_idx: int) -> None:
        nonlocal last_week_idx, last_week_start
        while w_idx > last_week_idx:
            last_week_idx += 1
            last_week_start = _add_days(last_week_start, 7)
            new_slot = {
                "week_index": last_week_idx,
                "week_start": last_week_start,
                "available_hours": 6.0,
                "load_tag": "normal",
                "calendar_notes": "Auto-extended planning horizon",
            }
            slot_meta[last_week_idx] = new_slot
            remaining_cap[last_week_idx] = 6.0

    scheduled: list[dict[str, Any]] = []
    completion_week_by_mod: dict[str, int] = {}
    cursor_week = 1

    for mod in ordered_modules:
        # Enforce prerequisite floor: cannot begin earlier than the week in which all prereqs finish
        prereqs = mod.get("prerequisites", [])
        prereq_floor = max((completion_week_by_mod[p] for p in prereqs if p in completion_week_by_mod), default=1)
        w = max(cursor_week, prereq_floor)

        hours_left = float(mod["duration_hours"])
        allocations: list[dict[str, Any]] = []
        start_week: int | None = None
        end_week: int | None = None

        while hours_left > 1e-6:
            _ensure_week(w)
            avail = remaining_cap[w]
            if avail <= 1e-6:
                w += 1
                continue
            take = round(min(avail, hours_left), 2)
            remaining_cap[w] = round(avail - take, 2)
            hours_left = round(hours_left - take, 2)
            if start_week is None:
                start_week = w
            end_week = w
            allocations.append(
                {
                    "week_index": w,
                    "week_start": slot_meta[w]["week_start"],
                    "allocated_hours": take,
                    "load_tag": slot_meta[w]["load_tag"],
                }
            )
            if hours_left > 1e-6:
                w += 1

        assert start_week is not None and end_week is not None
        completion_week_by_mod[mod["module_id"]] = end_week
        cursor_week = end_week

        start_date = slot_meta[start_week]["week_start"]
        end_date = _add_days(slot_meta[end_week]["week_start"], 4)  # Friday of completion week
        eval_checkpoint_date = _add_days(slot_meta[end_week]["week_start"], 5)  # Next business checkpoint

        scheduled.append(
            {
                **mod,
                "start_week": start_week,
                "end_week": end_week,
                "start_date": start_date,
                "end_date": end_date,
                "evaluation_checkpoint_date": eval_checkpoint_date,
                "weekly_allocations": allocations,
            }
        )

    final_week = max((m["end_week"] for m in scheduled), default=0)
    return scheduled, final_week


def assert_prerequisites_preserved(scheduled_modules: list[dict[str, Any]]) -> bool:
    pos = {m["module_id"]: idx for idx, m in enumerate(scheduled_modules)}
    end_w = {m["module_id"]: m["end_week"] for m in scheduled_modules}
    for m in scheduled_modules:
        for prereq in m.get("prerequisites", []):
            if prereq in pos:
                if pos[prereq] >= pos[m["module_id"]]:
                    return False
                if m["start_week"] < end_w[prereq]:
                    return False
    return True


def apply_schedule_change_event(
    existing_plan: dict[str, Any],
    schedule_record: dict[str, Any],
    event: dict[str, Any],
    oltp: OLTPStore,
    olap: OLAPWarehouse,
    logger: StructuredLogger,
) -> tuple[dict[str, Any], dict[str, Any]]:
    t0 = time.perf_counter()
    emp_id = event["employee_id"]
    updated_schedule = copy.deepcopy(schedule_record)

    affected_weeks = set(event["affected_weeks"])
    new_hours = float(event["new_available_hours"])
    old_hours_samples: list[float] = []

    for slot in updated_schedule["weekly_slots"]:
        if slot["week_index"] in affected_weeks and slot.get("load_tag") != "leave":
            old_hours_samples.append(float(slot["available_hours"]))
            slot["available_hours"] = new_hours
            slot["load_tag"] = "crunch"
            slot["calendar_notes"] = f"[EVENT {event['event_id']}] {event['reason']}"

    # Strip old schedule fields before re-running allocator
    base_modules = []
    for mod in existing_plan["modules"]:
        clean_mod = {
            k: v
            for k, v in mod.items()
            if k not in {"start_week", "end_week", "start_date", "end_date", "evaluation_checkpoint_date", "weekly_allocations"}
        }
        base_modules.append(clean_mod)

    recalculated_modules, new_completion_week = allocate_modules_to_weeks(
        base_modules, updated_schedule["weekly_slots"]
    )
    prereq_ok = assert_prerequisites_preserved(recalculated_modules)
    if not prereq_ok:
        raise RuntimeError(f"Prerequisite invariant violated during recalculation for {emp_id}")

    new_version = int(existing_plan["plan_version"]) + 1
    new_plan = copy.deepcopy(existing_plan)
    new_plan["plan_version"] = new_version
    new_plan["plan_id"] = f"PLAN-{emp_id}-v{new_version}"
    new_plan["modules"] = recalculated_modules
    new_plan["estimated_completion_week"] = new_completion_week
    new_plan["trigger_event_id"] = event["event_id"]
    new_plan["status"] = "RECALCULATED_ACTIVE"
    new_plan["human_approval_state"] = "PENDING_MANAGER_RECONFIRMATION"
    new_plan["created_at"] = utc_now_iso()
    new_plan["plan_sha256"] = sha256_obj(
        {k: v for k, v in new_plan.items() if k not in {"plan_sha256", "created_at"}}
    )

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    old_by_id = {m["module_id"]: m for m in existing_plan["modules"]}
    module_diffs = []
    for new_m in recalculated_modules:
        old_m = old_by_id[new_m["module_id"]]
        module_diffs.append(
            {
                "module_id": new_m["module_id"],
                "title": new_m["title"],
                "prerequisites": new_m["prerequisites"],
                "before_weeks": f"W{old_m['start_week']}-W{old_m['end_week']}",
                "after_weeks": f"W{new_m['start_week']}-W{new_m['end_week']}",
                "before_eval_date": old_m["evaluation_checkpoint_date"],
                "after_eval_date": new_m["evaluation_checkpoint_date"],
                "shift_weeks": new_m["end_week"] - old_m["end_week"],
            }
        )

    deadline_weeks = int(existing_plan["target_deadline_weeks"])
    diff_record = {
        "diff_id": f"DIFF-{emp_id}-v{existing_plan['plan_version']}-to-v{new_version}",
        "employee_id": emp_id,
        "employee_name": existing_plan["employee_name"],
        "track": existing_plan["track"],
        "event_id": event["event_id"],
        "event_type": event["event_type"],
        "reason": event["reason"],
        "affected_weeks": sorted(affected_weeks),
        "bandwidth_change": f"{old_hours_samples[0] if old_hours_samples else 6.0}h/wk -> {new_hours}h/wk",
        "from_version": existing_plan["plan_version"],
        "to_version": new_version,
        "before_completion_week": existing_plan["estimated_completion_week"],
        "after_completion_week": new_completion_week,
        "completion_delta_weeks": new_completion_week - existing_plan["estimated_completion_week"],
        "target_deadline_weeks": deadline_weeks,
        "deadline_breach_risk": new_completion_week > deadline_weeks,
        "prerequisite_order_preserved": prereq_ok,
        "recalc_latency_ms": latency_ms,
        "module_diffs": module_diffs,
        "created_at": utc_now_iso(),
    }

    oltp.save_plan(new_plan)
    oltp.save_timeline_diff(diff_record)
    olap.load_plan_metric(
        (
            new_plan["plan_id"],
            emp_id,
            new_plan["track"],
            new_version,
            new_plan["total_hours"],
            new_completion_week,
            deadline_weeks,
            max(0, new_completion_week - deadline_weeks),
            latency_ms,
        )
    )

    logger.emit(
        stage="04_plan_engine",
        event="schedule_recalculated",
        status="OK",
        entity_id=emp_id,
        details={
            "event_id": event["event_id"],
            "from_version": existing_plan["plan_version"],
            "to_version": new_version,
            "before_week": existing_plan["estimated_completion_week"],
            "after_week": new_completion_week,
            "prerequisite_order_preserved": prereq_ok,
            "recalc_latency_ms": latency_ms,
        },
    )
    return new_plan, diff_record
