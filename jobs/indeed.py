"""Indeed job search utilities."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

logger = logging.getLogger(__name__)


@dataclass
class JobListing:
    """Normalized view of an Indeed job card."""

    job_id: str
    title: str
    company: str
    location: str
    url: str
    summary: str


INDEED_BASE_URL = "https://www.indeed.com"
JOB_CARD_SELECTOR = "div[data-testid='jobCard']"


def _build_search_terms(keywords: Iterable[str]) -> str:
    filtered = [kw.strip() for kw in keywords if kw and kw.strip()]
    return " ".join(filtered) if filtered else ""


def _fill_search_form(page: Page, keyword_blob: str, location: str) -> None:
    page.goto(INDEED_BASE_URL, wait_until="networkidle")

    what_input = page.locator("input[name='q'], #text-input-what").first
    where_input = page.locator("input[name='l'], #text-input-where").first
    what_input.click()
    what_input.fill(keyword_blob)
    where_input.click()
    where_input.fill(location)
    what_input.press("Enter")


def _extract_card_data(card) -> Optional[JobListing]:
    job_id = card.get_attribute("data-jk") or card.get_attribute("data-mobtk")
    if not job_id:
        return None

    title = card.query_selector("h2.jobTitle span")
    company = card.query_selector("span[data-testid='company-name']")
    location = card.query_selector("div[data-testid='text-location']")
    summary = card.query_selector("div[data-testid='job-snippet']")

    link = card.query_selector("a.tapItem")
    href = link.get_attribute("href") if link else None
    if href and not href.startswith("http"):
        href = INDEED_BASE_URL + href

    return JobListing(
        job_id=job_id,
        title=title.inner_text().strip() if title else "",
        company=company.inner_text().strip() if company else "",
        location=location.inner_text().strip() if location else "",
        url=href or INDEED_BASE_URL,
        summary=summary.inner_text().strip().replace("\n", " ") if summary else "",
    )


def _paginate(page: Page) -> bool:
    next_button = page.query_selector("a[aria-label='Next Page'], a[aria-label='Next']")
    if not next_button:
        return False
    aria_disabled = next_button.get_attribute("aria-disabled")
    classes = next_button.get_attribute("class") or ""
    if aria_disabled == "true" or "disabled" in classes:
        return False
    next_button.click()
    return True


def search_indeed_jobs(config: Dict, max_jobs: int = 50, per_page_delay: float = 1.5) -> List[Dict]:
    """Search Indeed for roles defined in the config and return structured jobs."""

    search_conf = config.get("search", {})
    keywords = search_conf.get("keywords", [])
    locations = search_conf.get("locations", ["Remote"])

    keyword_blob = _build_search_terms(keywords)
    collected: Dict[str, JobListing] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(viewport={"width": 1400, "height": 900})
        page = context.new_page()

        try:
            for location in locations:
                _fill_search_form(page, keyword_blob, location)
                time.sleep(per_page_delay)

                while len(collected) < max_jobs:
                    try:
                        page.wait_for_selector(JOB_CARD_SELECTOR, timeout=10000)
                    except PlaywrightTimeoutError:
                        logger.warning("Indeed job cards did not load for %s", location)
                        break

                    cards = page.query_selector_all(JOB_CARD_SELECTOR)
                    for card in cards:
                        listing = _extract_card_data(card)
                        if not listing:
                            continue
                        collected.setdefault(listing.job_id, listing)
                        if len(collected) >= max_jobs:
                            break

                    if len(collected) >= max_jobs:
                        break

                    if not _paginate(page):
                        break
                    time.sleep(per_page_delay)
        finally:
            context.close()
            browser.close()

    return [
        {
            "id": job.job_id,
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "url": job.url,
            "summary_text": job.summary,
        }
        for job in collected.values()
    ]
