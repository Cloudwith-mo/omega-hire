"""ZipRecruiter job search utilities."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright  # type: ignore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USERDATA_DIR = PROJECT_ROOT / "userdata" / "ziprecruiter"
USERDATA_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)

CARD_SELECTOR = "article.job_result, div.job_result"
ZIP_BASE_URL = "https://www.ziprecruiter.com"


def _extract_card(card) -> Optional[Dict]:
    job_id = card.get_attribute("data-job-id") or card.get_attribute("data-id")
    title_el = card.query_selector("a.job_link")
    company_el = card.query_selector("a.t_org_link, span.t_org_link, span.job_org")
    location_el = card.query_selector("span.job_location")
    summary_el = card.query_selector("p.job_snippet, div.job_snippet")

    if not title_el:
        return None

    href = title_el.get_attribute("href")
    if not href:
        return None
    if href.startswith("/"):
        href = ZIP_BASE_URL + href

    return {
        "id": job_id or href,
        "title": title_el.inner_text().strip(),
        "company": company_el.inner_text().strip() if company_el else "",
        "location": location_el.inner_text().strip() if location_el else "",
        "url": href,
        "summary_text": summary_el.inner_text().strip().replace("\n", " ") if summary_el else "",
    }


def search_zip_jobs(config: Dict, max_jobs: int = 25) -> List[Dict]:
    """Fetch job listings based on a ZipRecruiter search URL."""

    zip_conf = config.get("ziprecruiter", {})
    search_url = zip_conf.get("search_url")
    if not search_url:
        logger.warning("ZipRecruiter search_url not configured; skipping ZipRecruiter search")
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
            logger.info("Opening ZipRecruiter search: %s", search_url)
            page.goto(search_url, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

            try:
                page.wait_for_selector(CARD_SELECTOR, timeout=10000)
            except PlaywrightTimeoutError:
                logger.warning("ZipRecruiter job cards did not load")
                return []

            while len(results) < max_jobs:
                cards = page.query_selector_all(CARD_SELECTOR)
                for card in cards:
                    listing = _extract_card(card)
                    if listing:
                        results.setdefault(listing["id"], listing)
                        if len(results) >= max_jobs:
                            break
                if len(results) >= max_jobs:
                    break
                page.mouse.wheel(0, 1600)
                page.wait_for_timeout(1200)
        finally:
            context.close()

    return list(results.values())
