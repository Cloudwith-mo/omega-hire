"""Playwright helpers for preparing Indeed applications."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence

from playwright.sync_api import (  # type: ignore
    Error,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

from brain.question_answering import answer_free_text_question

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USERDATA_DIR = PROJECT_ROOT / "userdata" / "indeed"
USERDATA_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)

APPLY_BUTTON_TEXT = [
    "apply now",
    "apply",
    "easy apply",
    "quick apply",
]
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
}
NATIVE_FORM_SELECTOR = "div.ia-BasePage, div#ia-container, form.ia-Form, div[data-testid='indeed-apply-modal']"


def _open_job(page: Page, url: str) -> None:
    logger.info("Opening job page %s", url)
    page.goto(url, wait_until="domcontentloaded")


def _click_apply(page: Page) -> bool:
    for text in APPLY_BUTTON_TEXT:
        locator = page.get_by_role("button", name=text, exact=False)
        if locator.count():
            locator.first.click()
            logger.info("Clicked apply button via ARIA button match '%s'", text)
            return True
        link_locator = page.get_by_role("link", name=text, exact=False)
        if link_locator.count():
            link_locator.first.click()
            logger.info("Clicked apply link via ARIA link match '%s'", text)
            return True
    css_candidates = [
        "button:has-text('Apply')",
        "a:has-text('Apply')",
        "div.icl-CallToAction a",
        "div.jobsearch-IndeedApplyButton-contentWrapper a",
    ]
    for selector in css_candidates:
        locator = page.locator(selector)
        if locator.count():
            locator.first.click()
            logger.info("Clicked apply button via selector %s", selector)
            return True
    logger.warning("Could not locate an apply button on the page")
    return False


def _maybe_switch_to_new_page(context, existing_pages: Sequence[Page], current_page: Page) -> Page:
    for candidate in context.pages:
        if candidate not in existing_pages:
            logger.info("Switching to newly opened page for application flow")
            return candidate
    return current_page


def _is_external_application(url: str) -> bool:
    return "indeed.com" not in (url or "")


def _wait_for_native_form(page: Page, timeout: int = 5000) -> bool:
    try:
        page.wait_for_selector(NATIVE_FORM_SELECTOR, timeout=timeout)
        return True
    except PlaywrightTimeoutError:
        return False


def _fill_field(locator, value: str) -> bool:
    if not value:
        return False
    try:
        locator.fill(value)
        return True
    except Exception:
        return False


def _fill_by_label(page: Page, labels, value: str) -> bool:
    for label in labels:
        locator = page.get_by_label(label, exact=False)
        if locator.count():
            if _fill_field(locator.first, value):
                logger.info("Filled field for label '%s'", label)
                return True
    return False


def _fill_contact_info(page: Page, profile: Dict) -> None:
    name = profile.get("name", "")
    first_name, last_name = _split_name(name)
    email = profile.get("email", "")
    phone = profile.get("phone", "")
    city = profile.get("location", {}).get("city") if isinstance(profile.get("location"), dict) else None
    state = profile.get("location", {}).get("state") if isinstance(profile.get("location"), dict) else None

    _fill_by_label(page, ["First name", "First Name"], first_name)
    _fill_by_label(page, ["Last name", "Last Name"], last_name)
    _fill_by_label(page, ["Full name", "Legal name", "Name"], name)
    _fill_by_label(page, ["Email", "Email address"], email)
    _fill_by_label(page, ["Phone", "Mobile phone"], phone)
    if city:
        _fill_by_label(page, ["City", "Current city"], city)
    if state:
        _fill_by_label(page, ["State", "Region"], state)


def _split_name(name: str) -> tuple[str, str]:
    parts = name.strip().split()
    if len(parts) >= 2:
        return parts[0], " ".join(parts[1:])
    return name, ""


def _upload_resume(page: Page, resume_path: Optional[str]) -> bool:
    if not resume_path:
        logger.warning("No resume path configured; skipping upload")
        return False
    path = Path(resume_path).expanduser()
    if not path.exists():
        logger.warning("Resume path %s does not exist", path)
        return False
    file_inputs = page.locator("input[type='file']")
    if not file_inputs.count():
        logger.info("No file upload input detected on this step")
        return False
    try:
        file_inputs.first.set_input_files(str(path))
        logger.info("Uploaded resume from %s", path)
        return True
    except PlaywrightTimeoutError:
        logger.warning("Timed out uploading resume")
        return False


def _fill_cover_note(page: Page, note_text: str) -> bool:
    if not note_text:
        return False
    textareas = page.locator("textarea")
    if textareas.count() == 1:
        textareas.first.fill(note_text)
        logger.info("Filled cover note via first textarea")
        return True
    label_keywords = ["cover", "fit", "why", "additional information", "notes"]
    for keyword in label_keywords:
        locator = page.get_by_label(keyword, exact=False)
        if locator.count():
            locator.first.fill(note_text)
            logger.info("Filled cover note for label containing '%s'", keyword)
            return True
    # fallback to any textarea containing placeholder text
    placeholder_matches = page.locator("textarea[placeholder*='cover'], textarea[placeholder*='fit']")
    if placeholder_matches.count():
        placeholder_matches.first.fill(note_text)
        logger.info("Filled cover note via placeholder match")
        return True
    logger.info("No cover letter textarea detected; skipping note")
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


def _auto_answer_questions(page: Page, profile: Dict, config: Optional[Dict]) -> None:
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
                    "Auto-answered question: \"%s\" -> \"%s...\"",
                    question_text.strip(),
                    answer.strip()[:60],
                )
            except Error as exc:
                logger.warning("Failed to auto-answer question '%s': %s", question_text, exc)
        else:
            logger.info("Unanswered question (manual required): \"%s\"", question_text)


CleanupFunc = Callable[[], None]


def prepare_indeed_application(
    job: Dict,
    profile: Dict,
    note_text: str,
    resume_path: Optional[str],
    config: Optional[Dict] = None,
) -> Optional[CleanupFunc]:
    """Open the Indeed job and prefill the application using Playwright."""

    url = job.get("url")
    if not url:
        logger.error("Job has no URL; cannot open application page")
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
        _open_job(page, url)
        page.wait_for_timeout(2000)
        existing_pages = list(context.pages)
        if not _click_apply(page):
            logger.warning("Unable to locate apply button for %s", job.get("title"))
            _cleanup()
            return None

        page.wait_for_timeout(2000)
        page = _maybe_switch_to_new_page(context, existing_pages, page)
        page.wait_for_load_state("domcontentloaded", timeout=10000)

        if _is_external_application(page.url):
            logger.info(
                "[indeed] External application detected for %s at %s; opened company site for manual completion.",
                job.get("title"),
                job.get("company"),
            )
            print(
                f"[indeed] External application: {job.get('title')} at {job.get('company')}. "
                "Opened the company site—please complete this one manually."
            )
            return _cleanup

        if not _wait_for_native_form(page):
            logger.warning("Could not verify Indeed-hosted form; leaving page open for manual completion.")
            return _cleanup

        _fill_contact_info(page, profile)
        _upload_resume(page, resume_path)
        _fill_cover_note(page, note_text)
        _auto_answer_questions(page, profile, config or {})

        logger.info(
            "Prepared application for %s at %s. Review in the browser and submit manually.",
            job.get("title"),
            job.get("company"),
        )
        print(
            f"Ready for your review: {job.get('title')} at {job.get('company')} — submit manually when satisfied."
        )
        return _cleanup
    except PlaywrightTimeoutError as exc:
        logger.error("Playwright timeout while preparing application: %s", exc)
        _cleanup()
        return None
    except Error as exc:  # Playwright base error
        logger.error("Playwright error while preparing application: %s", exc)
        _cleanup()
        return None
