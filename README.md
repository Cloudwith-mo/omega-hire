# Job Auto Apply

Semi-automatic assistant for discovering and preparing job applications starting with Indeed. The tool keeps responsibilities separated across fetch (jobs), scoring (brain), apply flows, and tracking so it is easy to evolve.

## Quick start

1. Create a virtual environment for Python 3.10+ and install dependencies:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. Install the Playwright browsers (one time):
   ```bash
   playwright install
   ```
3. Update `config.yaml` with your search preferences, scoring knobs, and enable sites you want to use.
4. Update `profile.yaml` with your personal information plus one or more resume profiles (e.g., `cloud`, `ai`).
5. Run the CLI to fetch and score jobs:
   ```bash
   python main.py --site indeed --max-jobs 20
   ```

Use `--prepare` when you want the script to open each Indeed application, prefill details, and then pause for manual review (see below).

## Project layout

```
job_auto_apply/
├── apply/             # Site-specific application prep flows
├── brain/             # Scoring + tailoring modules
├── jobs/              # Job search and scraping per site
├── tracker/           # Persistence of application history
├── config.yaml        # Search preferences and site toggles
├── profile.yaml       # Personal information + resume path
├── main.py            # CLI entry point
└── requirements.txt   # Python dependencies
```

## Notes

- Playwright runs Chromium non-headless so you can watch what happens.
- CAPTCHAs and logins are purposely not automated; the browser assumes you are already logged in.
- SQLite is used to store a running log of prepared applications.
- Persistent browser state is stored under `userdata/<site>` for each job board. Launch an interactive session once in each profile (`indeed`, `linkedin`, `ziprecruiter`) so future runs stay logged in.
- `config.yaml` includes reusable search preferences plus board-specific settings such as:
  ```yaml
  linkedin:
    search_url: "https://www.linkedin.com/jobs/search/?..."
  ziprecruiter:
    search_url: "https://www.ziprecruiter.com/candidate/search?..."
  sources:
    indeed: true
    linkedin: true
    ziprecruiter: false
  scoring:
    min_score: 0.7
    avoid_keywords:
      - "c++"
      - "embedded"
  resume_selection:
    default_profile: "cloud"
    ai_trigger_keywords:
      - "ai"
      - "ml"
  ```
  Toggle `sources` to enable/disable boards per run.

## Profiles & resumes

`profile.yaml` now holds multiple resume personas (e.g., `cloud`, `ai`) under the `resumes` key. Each entry defines a PDF path, persona blurb, and keywords. During prepare mode the tool automatically selects the best resume profile per job based on `resume_selection` triggers in `config.yaml` (keyword heuristics today, pluggable with LLM hints in the future). Users with a single resume can still specify one entry or legacy `resume_path`; the CLI falls back gracefully.

### Q&A snippets

Add a `qa` block to `profile.yaml` so the assistant can auto-answer common free-text questions (Python experience, AWS background, DevOps/CI/CD story, general background, etc.). Example:

```yaml
qa:
  python_experience: >
    I have 8+ years of hands-on Python experience building automation tooling,
    backend APIs, and data workflows (FastAPI, Pandas, AWS SDK).
  aws_experience: >
    I have 9+ years operating production workloads on AWS (EC2, Lambda, RDS,
    VPC/IAM networking, Terraform/CloudFormation).
  devops_experience: >
    I lead CI/CD, containerization with Docker/Kubernetes, observability, and
    infrastructure-as-code initiatives securing cloud environments.
  general_background: >
    Senior Systems & Cloud Engineer focused on AWS, automation, and reliability
    with growing AI/ML & LLM experience.
```

During applications, simple free-text fields such as “Describe your experience with Python” or “Tell us about your background” will be auto-filled using these snippets (or LLM fallback, when enabled). Sensitive topics (salary, compensation, pay, etc.) are intentionally left blank for manual input.

## Scoring & resume selection

Jobs are scored with a structured `ScoreResult` capturing:

- `tech_match`, `seniority_match`, `location_match`, `remote_match`
- optional `llm_score` when `scoring.use_llm: true` and `OPENAI_API_KEY` is set
- `overall` (weighted average, optionally blended with LLM)

`--min-score` (or `config.scoring.min_score`) filters jobs for prepare mode per site. Discover-only runs still print tables but also emit per-site summary metrics so you can see how many roles met the threshold.

## Prepare mode (Indeed)

When `--prepare` is specified the CLI will search + score as usual, then open each high-scoring job in a Chromium window, click the apply button, fill standard contact/resume/cover note fields, and pause for your review before you press submit. Example:

```bash
python main.py --sites indeed,linkedin --max-jobs 10 --min-score 0.7 --use-llm --prepare
```

Workflow details:

- Only jobs with score ≥ `--min-score` (default drawn from `config.scoring.min_score`, overridable by CLI) are prepared (limit applies per site).
- Persistent browser profiles in `userdata/<site>` keep you logged into each board between runs.
- After each application is ready the CLI prompts you to press Enter (log it in SQLite, including the resume profile + score components) or type `skip`.
- The script never clicks the final “Submit” button; you handle the final review + submission manually on every site.
- LinkedIn and ZipRecruiter flows currently prefill core contact info, resume upload, and optional notes, but stop early if the UI diverges (logged as TODOs).
- Resume selection is automatic per job; a tailored cover note is generated using the chosen persona before prefilling the form.
- Summary output shows per-site counts (fetched, above threshold, prepared) plus the average overall + remote scores for prepared jobs.
- Indeed Easy Apply vs external “Apply on company site” links are handled explicitly: native Indeed forms are auto-prefilled, while external company portals are opened for you to complete manually (the CLI logs this and still waits for your confirmation).
- During each application the CLI prints the site, progress `(i/n)`, and key score components, then displays:

  ```
  Review the application in the browser.
  When ready:
    - Press Enter to log this as 'prepared'
    - Type 'skip' to skip logging
    - Type 'quit' to stop the run here
  ```

  so the workflow feels like collaborating with a virtual assistant.

### Typical daily run

```bash
python main.py --sites indeed,linkedin --max-jobs 20 --min-score 0.65 --use-llm --prepare
```

### Dry-run / testing mode

Use `--dry-run` to simulate preparation without ever launching a browser. Pair it with `--dry-run-save` only when you explicitly want to log hypothetical entries (they'll be tagged with status `dry-run`).

```bash
# Explore configs safely – no browsers opened, nothing logged
python main.py --sites indeed --max-jobs 10 --min-score 0.6 --dry-run

# Simulate a full run, but keep an audit trail
python main.py --sites indeed --prepare --dry-run --dry-run-save
```

Dry-run runs end with `[DRY RUN]` messaging so you always know nothing was submitted.

## Multi-site discovery

- Use `--site linkedin` or `--site ziprecruiter` for a single board.
- Use `--sites indeed,linkedin,ziprecruiter` to iterate over multiple boards with one command. Discover-only mode prints a table with the board name so you can compare results.
- Each board needs an appropriate `search_url` in `config.yaml`. For LinkedIn & ZipRecruiter, save your preferred filters in the browser, copy the resulting URL, and paste it into the config.

## Tracker commands

Simple CLI flags let you inspect or update the SQLite tracker:

```bash
# List the 20 most recent prepared applications from LinkedIn
python main.py --list-applications --site-filter linkedin --list-limit 20

# Update application ID 12 to status "interview"
python main.py --update-status --app-id 12 --new-status interview

# Shortcut to mark an application as submitted
python main.py --mark-submitted --app-id 12
```

Optional filters: `--status-filter prepared`, `--site-filter indeed`, `--list-limit 100`.

### Status lifecycle

- `prepared` (default) – application is prefilled and ready for review.
- `submitted` – you pressed submit in the browser (use `--mark-submitted` to update quickly).
- `interview`, `rejected` – track downstream progress.
- `dry-run` – optional tag when logging simulated runs via `--dry-run-save`.

`--update-status` still accepts any free-form status, so feel free to extend this workflow. Every row records the resume profile plus the score components (overall/tech/seniority/location/remote/LLM) so you can analyze which persona or score mix correlates with later outcomes.

## Auto-answering application questions

- Simple free-text prompts (“What is your experience with Python?”, “Describe your AWS background”, “Tell us why you’re a good fit”) are auto-filled using the `qa` snippets in `profile.yaml`.
- If no snippet matches and `qa.use_llm: true` with `OPENAI_API_KEY` set, the assistant asks the LLM to craft a concise 1–3 sentence answer using your summary/snippets.
- Sensitive prompts mentioning salary/compensation/pay/rate are never auto-answered; they’re logged for manual completion.
- For Indeed, the agent automatically distinguishes between native Easy Apply forms (prefilled + Q&A) and external company-site redirects (opened for manual completion).

## Typical full run

```bash
python main.py --sites indeed,linkedin --max-jobs 20 --min-score 0.7 --use-llm --prepare
```

This pulls search results from each site, scores them, selects the most relevant resume persona per job, generates a tailored note, opens the application flow in a persistent Playwright browser, pre-fills fields (stopping before submit), logs the attempt to SQLite, and prints per-site summary metrics such as how many roles met the threshold and the average score of prepared applications.
