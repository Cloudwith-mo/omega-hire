"""LinkedIn Easy Apply preparation helpers."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Dict, Optional

from playwright.sync_api import Error, TimeoutError as PlaywrightTimeoutError, sync_playwright  # type: ignore

from brain.question_answering import answer_free_text_question

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USERDATA_DIR = PROJECT_ROOT / "userdata" / "linkedin"
USERDATA_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)

EASY_APPLY_TEXT = ["easy apply", "apply", "quick apply"]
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
        logger.info("No resume path configured; skipping upload")
        return False
    path = Path(resume_path).expanduser()
    if not path.exists():
        logger.warning("Resume path not found: %s", path)
        return False
    locator = page.locator("input[type='file']")
    if not locator.count():
        logger.info("No resume upload input on this step")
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
    textareas = page.locator("textarea")
    if textareas.count() == 1:
        textareas.first.fill(note_text)
        logger.info("Filled note into textarea")
        return
    placeholders = page.locator("textarea[placeholder*='cover'], textarea[placeholder*='note']")
    if placeholders.count():
        placeholders.first.fill(note_text)
        logger.info("Filled note using placeholder match")
        return
    labels = ["Cover", "Note", "Message", "Additional"]
    for label in labels:
        locator = page.get_by_label(label, exact=False)
        if locator.count():
            locator.first.fill(note_text)
            logger.info("Filled note for label '%s'", label)
            return
    logger.info("No cover note field detected on LinkedIn flow")


def _fill_contact_info(page, profile: Dict) -> None:
    name = profile.get("name", "")
    first, last = _split_name(name)
    _fill_by_label(page, ["First name"], first)
    _fill_by_label(page, ["Last name"], last)
    _fill_by_label(page, ["Full name"], name)
    _fill_by_label(page, ["Email"], profile.get("email", ""))
    _fill_by_label(page, ["Phone", "Mobile"], profile.get("phone", ""))
    location = profile.get("location", {}) if isinstance(profile.get("location"), dict) else {}
    city = location.get("city")
    state = location.get("state")
    if city:
        _fill_by_label(page, ["City"], city)
    if state:
        _fill_by_label(page, ["State", "Province"], state)


def _split_name(name: str) -> tuple[str, str]:
    parts = name.strip().split()
    if len(parts) >= 2:
        return parts[0], " ".join(parts[1:])
    return name, ""


def _click_easy_apply(page) -> bool:
    for text in EASY_APPLY_TEXT:
        locator = page.get_by_role("button", name=text, exact=False)
        if locator.count():
            locator.first.click()
            logger.info("Clicked '%s' button", text)
            return True
    fallback = page.locator("button:has-text('Easy Apply'), div.job-card-container__apply-method button")
    if fallback.count():
        fallback.first.click()
        logger.info("Clicked fallback Easy Apply button")
        return True
    logger.warning("LinkedIn Easy Apply button not found")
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
                    "[linkedin] Auto-answered question: \"%s\" -> \"%s...\"",
                    question_text.strip(),
                    answer.strip()[:60],
                )
            except Error as exc:
                logger.warning("[linkedin] Failed to auto-answer question '%s': %s", question_text, exc)
        else:
            logger.info("[linkedin] Unanswered question (manual required): \"%s\"", question_text)


def prepare_linkedin_application(
    job: Dict,
    profile: Dict,
    note_text: str,
    resume_path: Optional[str],
    config: Optional[Dict] = None,
) -> Optional[CleanupFunc]:
    """Open a LinkedIn job and prefill the Easy Apply modal."""

    url = job.get("url")
    if not url:
        logger.error("Job missing URL; cannot open LinkedIn application")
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
        logger.info("Opening LinkedIn job %s", url)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        if not _click_easy_apply(page):
            _cleanup()
            return None
        page.wait_for_timeout(2000)
        _fill_contact_info(page, profile)
        _upload_resume(page, resume_path)
        _fill_cover_note(page, note_text)
        _auto_answer_questions(page, profile, config)
        logger.info(
            "Prepared LinkedIn application for %s at %s. Review and submit manually.",
            job.get("title"),
            job.get("company"),
        )
        print(
            f"Prepared LinkedIn application for {job.get('title')} at {job.get('company')}. Review in the browser and submit manually."
        )
        return _cleanup
    except PlaywrightTimeoutError as exc:
        logger.error("LinkedIn apply flow timed out: %s", exc)
        _cleanup()
    except Error as exc:
        logger.error("LinkedIn apply flow error: %s", exc)
        _cleanup()
    return None
