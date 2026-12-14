"""Regex PII masking. Runs before anything reaches Silver."""

from __future__ import annotations

import copy
import re
from typing import Any

PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("AADHAAR", re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[MASKED_AADHAAR]"),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[MASKED_PAN]"),
    ("PHONE_IN", re.compile(r"(?:\+91[\s-]?|0)?[6-9]\d{9}\b"), "[MASKED_PHONE]"),
    (
        "PERSONAL_EMAIL",
        re.compile(r"\b[a-zA-Z0-9._%+-]+@(?:gmail|yahoo|outlook|hotmail|rediffmail)\.[a-zA-Z]{2,}\b", re.IGNORECASE),
        "[MASKED_PERSONAL_EMAIL]",
    ),
]


def scan_and_mask_text(text: str, field_path: str) -> tuple[str, list[dict[str, str]]]:
    findings: list[dict[str, str]] = []
    scrubbed = text
    for pii_type, pattern, replacement in PII_PATTERNS:
        matches = pattern.findall(scrubbed)
        if matches:
            for _ in matches:
                findings.append({"pii_type": pii_type, "field": field_path, "action": "masked"})
            scrubbed = pattern.sub(replacement, scrubbed)
    return scrubbed, findings


def scrub_profile_pii(profile: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    cleaned = copy.deepcopy(profile)
    all_findings: list[dict[str, str]] = []

    def _walk(obj: Any, path: str) -> Any:
        if isinstance(obj, str):
            # Preserve corporate email identifier; scrub free-text and personal emails everywhere else
            if path == "corporate_email":
                return obj
            masked, hits = scan_and_mask_text(obj, path)
            all_findings.extend(hits)
            return masked
        if isinstance(obj, list):
            return [_walk(item, f"{path}[{idx}]") for idx, item in enumerate(obj)]
        if isinstance(obj, dict):
            return {k: _walk(v, f"{path}.{k}" if path else k) for k, v in obj.items()}
        return obj

    cleaned = _walk(cleaned, "")
    return cleaned, all_findings
