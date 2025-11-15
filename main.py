"""CLI entry point for the job auto-apply assistant."""
from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import yaml
from tabulate import tabulate

from apply.indeed_apply import prepare_indeed_application
from apply.linkedin_apply import prepare_linkedin_application
from apply.ziprecruiter_apply import prepare_zip_application
from brain.resume_selection import select_resume_profile
from brain.scoring import ScoreResult, score_job
from brain.tailor import make_cover_note
from jobs.indeed import search_indeed_jobs
from jobs.linkedin import search_linkedin_jobs
from jobs.ziprecruiter import search_zip_jobs
from tracker.store import list_applications, mark_submitted, save_application, update_application_status

PROJECT_ROOT = Path(__file__).resolve().parent

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

SUPPORTED_SITES = {
    "indeed": {
        "search": search_indeed_jobs,
        "prepare": prepare_indeed_application,
    },
    "linkedin": {
        "search": search_linkedin_jobs,
        "prepare": prepare_linkedin_application,
    },
    "ziprecruiter": {
        "search": search_zip_jobs,
        "prepare": prepare_zip_application,
    },
}


def load_yaml(path: Path) -> Dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Semi-automatic job application prep tool")
    parser.add_argument("--site", choices=list(SUPPORTED_SITES.keys()), help="Single job board to query")
    parser.add_argument(
        "--sites",
        type=str,
        help="Comma-separated list of job boards (indeed,linkedin,ziprecruiter) to query sequentially",
    )
    parser.add_argument("--max-jobs", type=int, default=None, help="Maximum jobs to fetch per run")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config YAML")
    parser.add_argument("--profile", type=str, default="profile.yaml", help="Path to profile YAML")
    parser.add_argument(
        "--use-llm",
        action="store_true",
        help="Blend rule-based scoring with LLM scoring when OPENAI_API_KEY is set",
    )
    parser.add_argument(
        "--prepare",
        action="store_true",
        help="Open each job application in the browser and prefill fields for manual review",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=None,
        help="Minimum score required for prepare mode (overrides config.scoring.min_score when provided)",
    )
    parser.add_argument(
        "--list-applications",
        action="store_true",
        help="List tracked applications and exit",
    )
    parser.add_argument("--status-filter", type=str, help="Filter tracked applications by status")
    parser.add_argument("--site-filter", type=str, help="Filter tracked applications by site")
    parser.add_argument("--list-limit", type=int, default=50, help="How many tracked applications to show")
    parser.add_argument(
        "--update-status",
        action="store_true",
        help="Update a tracked application's status and exit",
    )
    parser.add_argument("--app-id", type=int, help="Application id when using --update-status")
    parser.add_argument("--new-status", type=str, help="New status when using --update-status")
    parser.add_argument(
        "--mark-submitted",
        action="store_true",
        help="Shortcut to mark an application id as submitted",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate prepare mode without launching browsers or saving applications",
    )
    parser.add_argument(
        "--dry-run-save",
        action="store_true",
        help="When used with --dry-run, still log applications (status set to 'dry-run')",
    )
    return parser.parse_args()


def _resolve(path_str: str) -> Path:
    path = Path(path_str)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _print_table(rows: List[Tuple[ScoreResult, Dict]]) -> None:
    if not rows:
        print("No jobs found that match the filters.")
        return

    headers = ["#", "Site", "Score", "Title", "Company", "Location", "URL"]
    table_rows = []
    for idx, (score_result, job) in enumerate(rows, start=1):
        table_rows.append(
            [
                idx,
                job.get("site", "n/a"),
                f"{score_result.overall:.2f}",
                (job.get("title") or "")[:60],
                (job.get("company") or "")[:30],
                (job.get("location") or "")[:30],
                job.get("url", ""),
            ]
        )
    print(tabulate(table_rows, headers=headers, tablefmt="github"))


def _top_rows_by_site(scored: List[Tuple[ScoreResult, Dict]], sites: Sequence[str], max_jobs: int) -> List[Tuple[ScoreResult, Dict]]:
    rows: List[Tuple[ScoreResult, Dict]] = []
    for site in sites:
        site_rows = [entry for entry in scored if entry[1].get("site") == site]
        site_rows.sort(key=lambda item: item[0].overall, reverse=True)
        rows.extend(site_rows[:max_jobs])
    return rows


def _print_tracker_table(rows: List[Dict]) -> None:
    if not rows:
        print("No tracked applications match the filters.")
        return
    headers = ["ID", "Date", "Site", "Company", "Title", "Status", "Resume", "Score"]
    table_rows = []
    for row in rows:
        table_rows.append(
            [
                row.get("id"),
                row.get("created_at"),
                row.get("site"),
                (row.get("company") or "")[:30],
                (row.get("title") or "")[:50],
                row.get("status"),
                row.get("resume_profile") or "n/a",
                f"{row.get('overall_score', 0.0):.2f}" if row.get("overall_score") is not None else "n/a",
            ]
        )
    print(tabulate(table_rows, headers=headers, tablefmt="github"))


def _handle_tracker_listing(args: argparse.Namespace) -> None:
    rows = list_applications(
        limit=args.list_limit,
        site=args.site_filter,
        status=args.status_filter,
    )
    _print_tracker_table(rows)


def _handle_tracker_update(args: argparse.Namespace) -> None:
    if args.app_id is None or not args.new_status:
        raise SystemExit("--update-status requires both --app-id and --new-status")
    updated = update_application_status(args.app_id, args.new_status)
    if not updated:
        raise SystemExit(f"No application found with id {args.app_id}")
    print(f"Updated application {args.app_id} to status '{args.new_status}'.")


def _handle_mark_submitted(args: argparse.Namespace) -> None:
    if args.app_id is None:
        raise SystemExit("--mark-submitted requires --app-id")
    if not mark_submitted(args.app_id):
        raise SystemExit(f"No application found with id {args.app_id}")
    print(f"Application {args.app_id} marked as submitted.")


def _resolve_sites(args: argparse.Namespace) -> Sequence[str]:
    if args.sites:
        sites = [site.strip() for site in args.sites.split(",") if site.strip()]
    elif args.site:
        sites = [args.site]
    else:
        sites = ["indeed"]

    invalid = [site for site in sites if site not in SUPPORTED_SITES]
    if invalid:
        raise SystemExit(f"Unsupported site(s): {', '.join(invalid)}. Supported: {', '.join(SUPPORTED_SITES)}")
    return sites


def _init_site_stats(sites: Sequence[str]) -> Dict[str, Dict]:
    return {
        site: {
            "fetched": 0,
            "above": 0,
            "prepared": 0,
            "prepared_scores": [],
            "prepared_remote": [],
        }
        for site in sites
    }


def _print_dry_run_footer(args: argparse.Namespace) -> None:
    if not getattr(args, "dry_run", False):
        return
    if getattr(args, "dry_run_save", False):
        print("[DRY RUN] No browsers were opened; entries were logged with status 'dry-run'.")
    else:
        print("[DRY RUN] No applications were opened or logged.")


def _print_summary(stats: Dict[str, Dict], min_score: float, prepare_mode: bool) -> None:
    if not any(data["fetched"] for data in stats.values()):
        print("Summary: no jobs were fetched.")
        return

    print("Summary:")
    for site, data in stats.items():
        if data["fetched"] == 0:
            continue
        print(f"  {site}:")
        print(f"    jobs fetched: {data['fetched']}")
        print(f"    above min_score ({min_score:.2f}): {data['above']}")
        if prepare_mode:
            avg = (
                sum(data["prepared_scores"]) / len(data["prepared_scores"])
                if data["prepared_scores"]
                else 0.0
            )
            remote_avg = (
                sum(data["prepared_remote"]) / len(data["prepared_remote"])
                if data["prepared_remote"]
                else 0.0
            )
            print(f"    prepared this run: {data['prepared']}")
            print(f"    avg overall (prepared): {avg:.2f}")
            print(f"    avg remote_match (prepared): {remote_avg:.2f}")
        print()


def main() -> None:
    args = parse_args()

    if args.dry_run_save and not args.dry_run:
        raise SystemExit("--dry-run-save requires --dry-run")

    if args.list_applications:
        _handle_tracker_listing(args)
        return

    if args.update_status:
        _handle_tracker_update(args)
        return

    if args.mark_submitted:
        _handle_mark_submitted(args)
        return

    config = load_yaml(_resolve(args.config))
    profile = load_yaml(_resolve(args.profile))
    if args.use_llm:
        config.setdefault("scoring", {})["use_llm"] = True

    max_jobs = args.max_jobs or config.get("search", {}).get("max_jobs", 25)
    sites = _resolve_sites(args)
    min_score = args.min_score if args.min_score is not None else config.get("scoring", {}).get("min_score", 0.65)
    logger.info("Fetching jobs from %s (max %s per site)...", ", ".join(sites), max_jobs)

    site_stats = _init_site_stats(sites)
    scored: List[Tuple[ScoreResult, Dict]] = []

    for site in sites:
        site_enabled = config.get("sources", {}).get(site, True)
        if not site_enabled:
            logger.info("Skipping %s because config sources.%s=false", site, site)
            continue
        search_fn = SUPPORTED_SITES[site]["search"]
        try:
            jobs = search_fn(config, max_jobs=max_jobs)
        except NotImplementedError as exc:
            logger.warning("%s search not implemented yet: %s", site, exc)
            continue

        for job in jobs:
            job["site"] = site
            score_result = score_job(job, profile, config)
            scored.append((score_result, job))
            site_stats[site]["fetched"] += 1
            if score_result.overall >= min_score:
                site_stats[site]["above"] += 1

    if not scored:
        logger.info("No jobs found across selected sites.")
        _print_summary(site_stats, min_score, prepare_mode=args.prepare)
        _print_dry_run_footer(args)
        return

    if not args.prepare:
        discover_rows = _top_rows_by_site(scored, sites, max_jobs)
        _print_table(discover_rows)
        _print_summary(site_stats, min_score, prepare_mode=False)
        _print_dry_run_footer(args)
        return

    stop_run = False
    for site in sites:
        if stop_run:
            break
        site_entries = [(score_result, job) for score_result, job in scored if job.get("site") == site]
        site_entries.sort(key=lambda item: item[0].overall, reverse=True)
        eligible = [entry for entry in site_entries if entry[0].overall >= min_score]
        if not eligible:
            logger.info("No %s jobs met min score %.2f", site, min_score)
            continue
        selected = eligible[:max_jobs]
        total = len(selected)
        logger.info("Preparing %s %s job(s) (min score %.2f)...", total, site, min_score)

        prepare_fn = SUPPORTED_SITES[site]["prepare"]
        for idx, (score_result, job) in enumerate(selected, start=1):
            if stop_run:
                break
            logger.info(
                "(%s/%s %s) Preparing %s at %s (score %.2f)",
                idx,
                total,
                site,
                job.get("title"),
                job.get("company"),
                score_result.overall,
            )
            resume_key, resume_info = select_resume_profile(job, profile, score_result, config)
            resume_path = resume_info.get("path")
            if not resume_path:
                logger.warning("Resume profile %s missing path; skipping job %s", resume_key, job.get("title"))
                continue
            print(f"[{site}] ({idx}/{total}) {job.get('title')} at {job.get('company')}")
            print(
                f"  overall: {score_result.overall:.2f} | tech: {score_result.tech_match:.2f} | remote: {score_result.remote_match:.2f} | resume: {resume_key}"
            )

            if args.dry_run:
                print("[DRY RUN] Would prepare application with the details above.")
                if args.dry_run_save:
                    save_application(
                        job,
                        site=site,
                        score_result=score_result,
                        resume_profile=resume_key,
                        status="dry-run",
                    )
                    logger.info("Dry-run saved entry for %s at %s", job.get("title"), job.get("company"))
                continue

            print("Launching browser to prefill application...")
            note_text = make_cover_note(job, profile, persona_text=resume_info.get("persona"), use_llm=args.use_llm)
            cleanup_handle = None
            try:
                cleanup_handle = prepare_fn(job, profile, note_text, resume_path, config)
            except Exception as exc:  # pragma: no cover - interactive path
                logger.error("Failed to prepare application for %s (%s): %s", job.get("title"), site, exc)
                continue

            if not cleanup_handle:
                logger.warning("Preparation returned no browser handle for %s at %s", job.get("title"), site)
                continue

            site_stats[site]["prepared"] += 1
            site_stats[site]["prepared_scores"].append(score_result.overall)
            site_stats[site]["prepared_remote"].append(score_result.remote_match)

            print(
                "Review the application in the browser.\nWhen ready:\n"
                "  - Press Enter to log this as 'prepared'\n"
                "  - Type 'skip' to skip logging\n"
                "  - Type 'quit' to stop the run here"
            )
            try:
                user_choice = input("> ").strip().lower()
            finally:
                cleanup_handle()

            if user_choice in {"skip", "s"}:
                logger.info("Skipped saving %s at %s", job.get("title"), job.get("company"))
            elif user_choice in {"quit", "q"}:
                logger.info("Stopping run at user request after %s at %s", job.get("title"), job.get("company"))
                stop_run = True
            else:
                save_application(job, site=site, score_result=score_result, resume_profile=resume_key, status="prepared")
                logger.info(
                    "Saved tracker entry for %s at %s using resume '%s'",
                    job.get("title"),
                    job.get("company"),
                    resume_key,
                )

            print(
                f"Done with {site} job {idx}/{total}: {job.get('title')} at {job.get('company')} (score: {score_result.overall:.2f})"
            )
            if stop_run:
                break

    if stop_run:
        logger.info("Run stopped early per user request.")

    _print_summary(site_stats, min_score, prepare_mode=True)
    _print_dry_run_footer(args)


if __name__ == "__main__":
    main()
