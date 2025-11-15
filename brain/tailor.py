"""Cover note generation utilities."""
from __future__ import annotations

import logging
import os
from textwrap import dedent
from typing import Dict, Optional

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are an expert technical recruiter writing concise application blurbs for "
    "a Senior Systems & Cloud Engineer with strong AWS, automation, and security "
    "experience who is transitioning into AI/MLOps and LLM-powered tooling. Keep "
    "responses to 3-5 sentences, professional, confident, and tailored to the job."
)


DEFAULT_TEMPLATE = dedent(
    """
    Hello {company},

    I am a Senior Systems & Cloud Engineer experienced with {skills} who enjoys building
    resilient automation on AWS with Terraform, Kubernetes, and secure CI/CD pipelines.
    The {title} role stood out because of its focus on {highlights}. I have led complex
    migrations, hardened cloud workloads, and recently guided AI/MLOps initiatives that
    combine observability with ML-driven automation. I'd be excited to contribute the
    same rigor to your team.
    """
).strip()


def _collect_highlights(job: Dict) -> str:
    text = " ".join(
        filter(
            None,
            [job.get("summary_text"), job.get("title"), job.get("company"), job.get("location")],
        )
    ).lower()
    focus_terms = [
        term
        for term in [
            "aws",
            "azure",
            "gcp",
            "terraform",
            "kubernetes",
            "ansible",
            "python",
            "linux",
            "security",
            "sre",
            "devops",
            "ml",
            "ai",
        ]
        if term in text
    ]
    if not focus_terms:
        return "cloud infrastructure, automation, and reliability"
    return ", ".join(sorted(set(focus_terms))).upper()


def _fallback_note(job: Dict, profile: Dict, persona_text: Optional[str]) -> str:
    skills = profile.get("default_skills") or ["AWS", "Terraform", "Kubernetes", "Security"]
    skill_blob = ", ".join(skills[:5])
    persona_sentence = (
        persona_text.strip()
        if persona_text
        else profile.get("summary", "I align closely with your cloud reliability needs.")
    )
    template = DEFAULT_TEMPLATE.format(
        company=job.get("company", "the team"),
        skills=skill_blob,
        title=job.get("title", "this position"),
        highlights=_collect_highlights(job),
    )
    combined = f"{persona_sentence} {template}"
    return " ".join(combined.split())


def _llm_note(job: Dict, profile: Dict, persona_text: Optional[str], model: str = "gpt-4o-mini") -> Optional[str]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        logger.debug("OPENAI_API_KEY not set; falling back to template note")
        return None

    try:
        from openai import OpenAI  # type: ignore
    except ImportError:
        logger.warning("openai package missing; cannot use LLM for tailoring")
        return None

    client = OpenAI(api_key=api_key)
    summary = persona_text or profile.get("summary", "")
    skills = ", ".join(profile.get("default_skills", []))
    job_context = (
        f"Job Title: {job.get('title')}\n"
        f"Company: {job.get('company')}\n"
        f"Location: {job.get('location')}\n"
        f"Description: {job.get('summary_text')}\n"
        f"Candidate Summary: {summary}\n"
        f"Key Skills: {skills}"
    )

    try:
        response = client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "Write a 3-5 sentence paragraph explaining why this candidate is a fit "
                        "for the role, referencing relevant technologies explicitly."
                        f"\n\n{job_context}"
                    ),
                },
            ],
        )
        content = response.output[0].content[0].text  # type: ignore[index]
        return content.strip()
    except Exception as exc:  # pragma: no cover - optional path
        logger.warning("LLM tailoring failed: %s", exc)
        return None


def make_cover_note(
    job: Dict,
    profile: Dict,
    persona_text: Optional[str] = None,
    use_llm: bool = False,
    llm_model: str = "gpt-4o-mini",
) -> str:
    """Return a tailored blurb describing fit for a job."""

    llm_note = _llm_note(job, profile, persona_text, model=llm_model) if use_llm else None
    if llm_note:
        return llm_note
    return _fallback_note(job, profile, persona_text)
