"""Structured scoring utilities for job fit assessment."""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Dict, Iterable, Optional

logger = logging.getLogger(__name__)

TECH_WEIGHT = 0.45
SENIORITY_WEIGHT = 0.2
LOCATION_WEIGHT = 0.1
REMOTE_WEIGHT = 0.25


@dataclass
class ScoreResult:
    overall: float
    tech_match: float
    seniority_match: float
    location_match: float
    remote_match: float
    llm_score: Optional[float] = None


def _normalize_keywords(keywords: Iterable[str]) -> Iterable[str]:
    return [kw.strip().lower() for kw in keywords if kw]


def _keyword_fraction(text: str, keywords: Iterable[str]) -> float:
    keywords = list(_normalize_keywords(keywords))
    if not keywords:
        return 0.0
    hits = sum(1 for kw in keywords if kw in text)
    return hits / len(keywords)


def _avoid_penalty(text: str, keywords: Iterable[str]) -> float:
    keywords = list(_normalize_keywords(keywords))
    if not keywords:
        return 0.0
    hits = sum(1 for kw in keywords if kw in text)
    return min(0.5, hits * 0.1)


def _compute_tech_match(job_text: str, scoring_conf: Dict) -> float:
    must_have = scoring_conf.get("must_have_keywords") or scoring_conf.get("keywords", {}).get("must_have", [])
    nice_to_have = scoring_conf.get("nice_to_have_keywords") or scoring_conf.get("keywords", {}).get("nice_to_have", [])
    avoid = scoring_conf.get("avoid_keywords", [])

    must_score = _keyword_fraction(job_text, must_have)
    nice_score = _keyword_fraction(job_text, nice_to_have)
    penalty = _avoid_penalty(job_text, avoid)

    tech = (0.7 * must_score) + (0.3 * nice_score) - penalty
    return max(0.0, min(1.0, tech))


def _compute_seniority_match(job_text: str, scoring_conf: Dict) -> float:
    seniority_conf = scoring_conf.get("seniority_keywords", {})
    junior_hits = any(kw in job_text for kw in _normalize_keywords(seniority_conf.get("junior", [])))
    mid_hits = any(kw in job_text for kw in _normalize_keywords(seniority_conf.get("mid", [])))
    senior_hits = any(kw in job_text for kw in _normalize_keywords(seniority_conf.get("senior", [])))

    if senior_hits:
        return 1.0
    if mid_hits:
        return 0.8
    if junior_hits:
        return 0.25
    return 0.6  # neutral when seniority not specified


def _compute_location_match(job_location: str, config: Dict) -> float:
    preferred = [loc.lower() for loc in config.get("search", {}).get("locations", [])]
    if not preferred:
        return 0.5
    location_lower = job_location.lower()
    for loc in preferred:
        if loc and loc in location_lower:
            return 1.0
    if "remote" in location_lower:
        return 0.8
    return 0.2


def _compute_remote_match(job_text: str, scoring_conf: Dict, job_location: str) -> float:
    remote_indicators = _normalize_keywords(
        scoring_conf.get(
            "remote_indicators",
            ["remote", "work from home", "fully remote", "100% remote", "anywhere"],
        )
    )
    onsite_indicators = _normalize_keywords(
        scoring_conf.get(
            "onsite_indicators",
            ["on-site only", "on site only", "must be onsite", "relocation required"],
        )
    )

    text = f"{job_text} {job_location or ''}".lower()
    has_remote = any(kw in text for kw in remote_indicators)
    has_onsite = any(kw in text for kw in onsite_indicators)
    if has_remote:
        return 0.95
    if has_onsite and not has_remote:
        return 0.3
    return 0.65


def _call_llm(job: Dict, profile_summary: str, scoring_conf: Dict) -> Optional[float]:
    use_llm = scoring_conf.get("use_llm")
    if not use_llm:
        return None

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        logger.debug("OPENAI_API_KEY not set; skipping LLM scoring")
        return None

    try:
        from openai import OpenAI  # type: ignore
    except ImportError:
        logger.warning("openai package not installed; cannot use LLM scoring")
        return None

    client = OpenAI(api_key=api_key)
    prompt = (
        "You are assessing how well a candidate fits a role. Return ONLY a decimal between 0 and 1."
    )
    job_text = (
        f"Job Title: {job.get('title')}\n"
        f"Company: {job.get('company')}\n"
        f"Location: {job.get('location')}\n"
        f"Summary: {job.get('summary_text')}\n"
        f"Candidate Summary: {profile_summary}"
    )
    try:
        response = client.responses.create(
            model=scoring_conf.get("llm_model", "gpt-4o-mini"),
            input=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": job_text},
            ],
        )
        content = response.output[0].content[0].text  # type: ignore[index]
        matches = re.findall(r"0?\.\d+|1\.0", content)
        if not matches:
            raise ValueError(f"Unexpected LLM response: {content}")
        score = float(matches[0])
        return max(0.0, min(1.0, score))
    except Exception as exc:  # pragma: no cover
        logger.warning("LLM scoring failed: %s", exc)
        return None


def score_job(job: Dict, profile: Dict, config: Dict) -> ScoreResult:
    """Calculate a structured score for a job posting."""

    scoring_conf = config.get("scoring", {})
    profile_summary = profile.get("summary", "")
    job_text = " ".join(
        filter(
            None,
            [job.get("title", ""), job.get("summary_text", ""), job.get("company", ""), job.get("location", "")],
        )
    ).lower()
    job_location = job.get("location", "")

    tech = _compute_tech_match(job_text, scoring_conf)
    seniority = _compute_seniority_match(job_text, scoring_conf)
    location_score = _compute_location_match(job_location, config)
    remote = _compute_remote_match(job_text, scoring_conf, job_location)
    llm = _call_llm(job, profile_summary, scoring_conf)

    overall = (
        (TECH_WEIGHT * tech)
        + (SENIORITY_WEIGHT * seniority)
        + (LOCATION_WEIGHT * location_score)
        + (REMOTE_WEIGHT * remote)
    )
    if llm is not None:
        overall = (overall + llm) / 2

    return ScoreResult(
        overall=round(overall, 3),
        tech_match=round(tech, 3),
        seniority_match=round(seniority, 3),
        location_match=round(location_score, 3),
        remote_match=round(remote, 3),
        llm_score=None if llm is None else round(llm, 3),
    )
