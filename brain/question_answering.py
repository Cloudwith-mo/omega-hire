"""Answer simple free-text application questions using profile/context."""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger(__name__)

SENSITIVE_KEYWORDS = {"salary", "compensation", "rate", "hourly", "pay", "wage"}
KEYWORD_MAP = [
    ({"python", "django", "fastapi"}, "python_experience"),
    ({"aws", "amazon web services", "cloud"}, "aws_experience"),
    ({"devops", "ci/cd", "infrastructure", "sre"}, "devops_experience"),
    ({"background", "about you", "summary", "fit"}, "general_background"),
]


def _normalize(text: str) -> str:
    return (text or "").strip().lower()


def _contains_any(text: str, keywords: Iterable[str]) -> bool:
    lowered = text.lower()
    return any(keyword in lowered for keyword in keywords)


def _is_sensitive_question(text: str, config: Dict[str, Any]) -> bool:
    custom_sensitive = config.get("qa", {}).get("sensitive_keywords", [])
    keywords = set(SENSITIVE_KEYWORDS).union({kw.lower() for kw in custom_sensitive})
    return _contains_any(text, keywords)


def _llm_available() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


def _answer_with_llm(question_text: str, profile: Dict[str, Any], qa_data: Dict[str, str], config: Dict[str, Any]) -> Optional[str]:
    if not config.get("qa", {}).get("use_llm") or not _llm_available():
        return None

    try:
        from openai import OpenAI  # type: ignore
    except ImportError:
        logger.warning("openai package is not installed; cannot answer question via LLM")
        return None

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    qa_snippets = "\n".join(f"{key}: {value}" for key, value in qa_data.items() if value)
    prompt = (
        "You help a senior systems and cloud engineer answer job application questions. "
        "Given the profile summary and prepared snippets, produce a concise 1-3 sentence answer."
    )
    user_content = (
        f"Question: {question_text}\n"
        f"Profile Summary: {profile.get('summary', '')}\n"
        f"Prepared Answers:\n{qa_snippets}"
    )
    try:  # pragma: no cover - relies on external API
        response = client.responses.create(
            model=config.get("qa", {}).get("llm_model", "gpt-4o-mini"),
            input=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_content},
            ],
        )
        content = response.output[0].content[0].text  # type: ignore[index]
        return content.strip()
    except Exception as exc:  # pragma: no cover
        logger.warning("LLM question answering failed: %s", exc)
        return None


def answer_free_text_question(
    question_text: str,
    profile: Dict[str, Any],
    config: Dict[str, Any],
) -> Optional[str]:
    """Return a canned or LLM-generated answer for a free-text application question."""

    if not question_text:
        return None

    normalized = _normalize(question_text)
    if not normalized:
        return None

    if _is_sensitive_question(normalized, config):
        logger.info("Sensitive question skipped for manual response: %s", question_text)
        return None

    qa_data = {key: value.strip() for key, value in (profile.get("qa") or {}).items() if value}
    for keywords, qa_key in KEYWORD_MAP:
        if qa_key in qa_data and _contains_any(normalized, keywords):
            return qa_data[qa_key]

    # Special-case general background prompts
    if "why" in normalized and "fit" in normalized and qa_data.get("general_background"):
        return qa_data["general_background"]

    if qa_data.get("general_background") and re.search(r"about you|background", normalized):
        return qa_data["general_background"]

    answer = _answer_with_llm(question_text, profile, qa_data, config)
    if answer:
        return answer

    logger.info("Unable to auto-answer question: %s", question_text)
    return None
