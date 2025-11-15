"""LinkedIn job search utilities."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright  # type: ignore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USERDATA_DIR = PROJECT_ROOT / "userdata" / "linkedin"
USERDATA_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)

CARD_SELECTOR = "li.jobs-search-results__list-item"
LINKEDIN_BASE_URL = "https://www.linkedin.com"


def _extract_card(card) -> Optional[Dict]:
    job_id = card.get_attribute("data-entity-urn") or card.get_attribute("data-id")
    title_el = card.query_selector("h3.base-search-card__title")
    company_el = card.query_selector("h4.base-search-card__subtitle a, h4.base-search-card__subtitle")
    location_el = card.query_selector("span.job-search-card__location")
    link_el = card.query_selector("a.base-card__full-link")
    summary_el = card.query_selector("p.job-search-card__snippet, div.base-search-card__metadata")

    if not (job_id and link_el):
        return None

    href = link_el.get_attribute("href")
    if not href:
        return None
    if href.startswith("/"):
        href = LINKEDIN_BASE_URL + href

    return {
        "id": job_id,
        "title": title_el.inner_text().strip() if title_el else "",
        "company": company_el.inner_text().strip() if company_el else "",
        "location": location_el.inner_text().strip() if location_el else "",
        "url": href,
        "summary_text": summary_el.inner_text().strip().replace("\n", " ") if summary_el else "",
    }


def search_linkedin_jobs(config: Dict, max_jobs: int = 25) -> List[Dict]:
    """Fetch job listings from a saved LinkedIn search URL."""

    linkedin_conf = config.get("linkedin", {})
    search_url = linkedin_conf.get("search_url")
    if not search_url:
        logger.warning("LinkedIn search_url not configured; skipping LinkedIn search")
        return []

    results: Dict[str, Dict] = {}

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(USERDATA_DIR),
            headless=False,
            viewport={"width": 1400, "height": 900},
        )
        page = context.new_page()

        try:
            logger.info("Opening LinkedIn search: %s", search_url)
            page.goto(search_url, wait_until="networkidle")
            page.wait_for_timeout(2000)

            previous_count = 0
            while len(results) < max_jobs:
                try:
                    page.wait_for_selector(CARD_SELECTOR, timeout=10000)
                except PlaywrightTimeoutError:
                    logger.warning("LinkedIn job cards did not load")
                    break

                cards = page.query_selector_all(CARD_SELECTOR)
                for card in cards:
                    listing = _extract_card(card)
                    if listing:
                        results.setdefault(listing["id"], listing)
                        if len(results) >= max_jobs:
                            break

                if len(results) >= max_jobs or len(cards) == previous_count:
                    break

                previous_count = len(cards)
                page.mouse.wheel(0, 1500)
                page.wait_for_timeout(1500)
        finally:
            context.close()

    return list(results.values())
