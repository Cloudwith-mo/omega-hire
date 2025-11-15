"""Logic for choosing the best resume profile per job."""
from __future__ import annotations

import logging
from typing import Dict, Tuple

from .scoring import ScoreResult

logger = logging.getLogger(__name__)


def _default_resume(resumes: Dict[str, Dict], default_key: str | None = None) -> Tuple[str, Dict]:
    if not resumes:
        raise ValueError("No resumes configured in profile.yaml")
    if default_key and default_key in resumes:
        return default_key, resumes[default_key]
    key = next(iter(resumes))
    return key, resumes[key]


def _keyword_match(job: Dict, keywords) -> bool:
    text = " ".join(
        filter(None, [job.get("title"), job.get("summary_text"), job.get("company"), job.get("location")])
    ).lower()
    return any(kw.lower() in text for kw in keywords or [])


def select_resume_profile(
    job: Dict,
    profile: Dict,
    score_result: ScoreResult,
    config: Dict,
) -> Tuple[str, Dict]:
    """Return the resume profile key + metadata best aligned with the job."""

    resumes = profile.get("resumes") or {}
    single_resume_path = profile.get("resume_path")
    if not resumes and single_resume_path:
        resume_info = {
            "path": single_resume_path,
            "persona": profile.get("summary", ""),
            "keywords": profile.get("default_skills", []),
        }
        return "default", resume_info

    if not resumes:
        raise ValueError("profile.yaml must include at least one resume entry in 'resumes'")

    if len(resumes) == 1:
        key = next(iter(resumes))
        return key, resumes[key]

    selection_conf = config.get("resume_selection", {})
    default_key = selection_conf.get("default_profile")
    default_resume = _default_resume(resumes, default_key)

    ai_keywords = selection_conf.get("ai_trigger_keywords", [])
    if ai_keywords and "ai" in resumes and _keyword_match(job, ai_keywords):
        logger.info("Selecting AI resume for %s at %s based on keyword triggers", job.get("title"), job.get("company"))
        return "ai", resumes["ai"]

    return default_resume
