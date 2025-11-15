"""ZipRecruiter application preparation helpers."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Dict, Optional

from playwright.sync_api import Error, TimeoutError as PlaywrightTimeoutError, sync_playwright  # type: ignore

from brain.question_answering import answer_free_text_question

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USERDATA_DIR = PROJECT_ROOT / "userdata" / "ziprecruiter"
USERDATA_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)

APPLY_TEXT = ["apply", "quick apply", "1-click apply"]
QUESTION_FIELD_SELECTORS = (
    "textarea, input[type='text'], input[type='search'], input[type='url'], "
    "input[type='number'], input:not([type])"
)
QUESTION_IGNORE_KEYWORDS = {
    "first name",
    "last name",
    "email",
    "phone",
    "city",
    "state",
    "address",
    "zip",
    "resume",
    "linkedin",
    "website",
    "portfolio",
    "salary",
    "compensation",
    "pay",
}

CleanupFunc = Callable[[], None]


def _fill_by_label(page, labels, value: str) -> bool:
    if not value:
        return False
    for label in labels:
        locator = page.get_by_label(label, exact=False)
        if locator.count():
            try:
                locator.first.fill(value)
                logger.info("Filled field for label '%s'", label)
                return True
            except Error:
                continue
    return False


def _upload_resume(page, resume_path: Optional[str]) -> bool:
    if not resume_path:
        logger.info("No resume configured; skipping upload")
        return False
    path = Path(resume_path).expanduser()
    if not path.exists():
        logger.warning("Resume path not found: %s", path)
        return False
    locator = page.locator("input[type='file']")
    if not locator.count():
        logger.info("No resume upload control detected")
        return False
    try:
        locator.first.set_input_files(str(path))
        logger.info("Uploaded resume from %s", path)
        return True
    except Error as exc:
        logger.warning("Failed to upload resume: %s", exc)
        return False


def _fill_cover_note(page, note_text: str) -> None:
    if not note_text:
        return
    textarea = page.locator("textarea")
    if textarea.count():
        textarea.first.fill(note_text)
        logger.info("Filled cover note text")
        return
    placeholder = page.locator("textarea[placeholder*='cover'], textarea[placeholder*='note']")
    if placeholder.count():
        placeholder.first.fill(note_text)
        logger.info("Filled note using placeholder")
    else:
        logger.info("No cover letter textarea detected on ZipRecruiter form")


def _fill_contact_info(page, profile: Dict) -> None:
    name = profile.get("name", "")
    first, last = _split_name(name)
    _fill_by_label(page, ["First name", "First Name"], first)
    _fill_by_label(page, ["Last name", "Last Name"], last)
    _fill_by_label(page, ["Full name", "Legal name"], name)
    _fill_by_label(page, ["Email"], profile.get("email", ""))
    _fill_by_label(page, ["Phone", "Mobile"], profile.get("phone", ""))
    location = profile.get("location", {}) if isinstance(profile.get("location"), dict) else {}
    if location.get("city"):
        _fill_by_label(page, ["City"], location["city"])
    if location.get("state"):
        _fill_by_label(page, ["State", "Region"], location["state"])


def _split_name(name: str) -> tuple[str, str]:
    parts = name.strip().split()
    if len(parts) >= 2:
        return parts[0], " ".join(parts[1:])
    return name, ""


def _click_apply(page) -> bool:
    for text in APPLY_TEXT:
        locator = page.get_by_role("button", name=text, exact=False)
        if locator.count():
            locator.first.click()
            logger.info("Clicked '%s' button", text)
            return True
    fallback = page.locator("button:has-text('Apply'), a:has-text('Apply')")
    if fallback.count():
        fallback.first.click()
        logger.info("Clicked fallback apply control")
        return True
    logger.warning("ZipRecruiter apply button not found")
    return False


def _extract_question_text(field) -> str:
    try:
        text = field.evaluate(
            """el => {
                const aria = el.getAttribute('aria-label');
                if (aria) return aria;
                if (el.labels && el.labels.length) return el.labels[0].innerText;
                const id = el.getAttribute('id');
                if (id) {
                    const label = el.ownerDocument.querySelector(`label[for="${id}"]`);
                    if (label) return label.innerText;
                }
                const container = el.closest('div');
                if (container && container.innerText) return container.innerText;
                return '';
            }"""
        )
    except Exception:
        text = ""
    return (text or "").strip()


def _should_skip_question(question_text: str) -> bool:
    lowered = question_text.lower()
    return any(keyword in lowered for keyword in QUESTION_IGNORE_KEYWORDS)


def _auto_answer_questions(page, profile: Dict, config: Optional[Dict]) -> None:
    config = config or {}
    fields = page.locator(QUESTION_FIELD_SELECTORS)
    count = fields.count()
    for idx in range(count):
        field = fields.nth(idx)
        try:
            if not field.is_enabled():
                continue
        except Error:
            continue
        try:
            current_value = field.input_value()
        except Exception:
            current_value = ""
        if current_value:
            continue
        question_text = _extract_question_text(field)
        if not question_text or _should_skip_question(question_text):
            continue
        answer = answer_free_text_question(question_text, profile, config)
        if answer:
            try:
                field.fill(answer)
                logger.info(
                    "[ziprecruiter] Auto-answered question: \"%s\" -> \"%s...\"",
                    question_text.strip(),
                    answer.strip()[:60],
                )
            except Error as exc:
                logger.warning("[ziprecruiter] Failed to auto-answer question '%s': %s", question_text, exc)
        else:
            logger.info("[ziprecruiter] Unanswered question (manual required): \"%s\"", question_text)


def prepare_zip_application(
    job: Dict,
    profile: Dict,
    note_text: str,
    resume_path: Optional[str],
    config: Optional[Dict] = None,
) -> Optional[CleanupFunc]:
    """Open a ZipRecruiter job and prefill the application modal."""

    url = job.get("url")
    if not url:
        logger.error("Job missing URL; cannot open ZipRecruiter application")
        return None

    playwright = sync_playwright().start()
    context = playwright.chromium.launch_persistent_context(
        user_data_dir=str(USERDATA_DIR),
        headless=False,
        viewport={"width": 1400, "height": 900},
    )
    page = context.new_page()
    closed = False

    def _cleanup() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        try:
            context.close()
        finally:
            playwright.stop()

    try:
        logger.info("Opening ZipRecruiter job %s", url)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        if not _click_apply(page):
            _cleanup()
            return None
        page.wait_for_timeout(2000)
        _fill_contact_info(page, profile)
        _upload_resume(page, resume_path)
        _fill_cover_note(page, note_text)
        _auto_answer_questions(page, profile, config)
        logger.info(
            "Prepared ZipRecruiter application for %s at %s. Review and submit manually.",
            job.get("title"),
            job.get("company"),
        )
        print(
            f"Prepared ZipRecruiter application for {job.get('title')} at {job.get('company')}. Review and submit manually."
        )
        return _cleanup
    except PlaywrightTimeoutError as exc:
        logger.error("ZipRecruiter apply flow timed out: %s", exc)
        _cleanup()
    except Error as exc:
        logger.error("ZipRecruiter apply flow error: %s", exc)
        _cleanup()
    return None
