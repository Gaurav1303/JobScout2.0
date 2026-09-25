# JobScout 2.0

A job-watching agent that runs on your own machine. You give it your resume and the companies you care about. Each day
(or on whatever schedule you set) it checks their career sites and finds the new openings that fit you. It then emails
you a digest with a fit score and a one-line reason for each match.

- **Any role, any location.** Your resume becomes an editable profile, and the profile drives the search. It isn't tied
  to software engineering.
- **68 companies covered out of the box.** The adapters talk to Greenhouse, Lever, Ashby, SmartRecruiters, Workday,
  Eightfold, Oracle, and several companies' own sites. You can add any company by name or by its careers-page URL.
- **Any LLM, or none.** Use OpenAI, Gemini, Anthropic, or a local model through Ollama or an OpenAI-compatible server.
  With no model, it still runs in keyword-only mode.
- **Explains itself.** For every company with nothing to send, the email says why: no new postings, none in your
  city, none at your level, and so on.

It's built on [FaangScout 1.0](https://github.com/Gaurav1303/FaangScout)'s career-site adapters, with a
[LangGraph](https://github.com/langchain-ai/langgraph) pipeline, a Streamlit UI, and SMTP email.
The design is in [docs/BLUEPRINT.md](docs/BLUEPRINT.md).

## Quick start

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Gaurav1303/JobScout2.0 && cd JobScout2.0
uv sync --extra openai          # or --extra anthropic / gemini / ollama / all
uv run jobscout ui              # opens http://localhost:8501
```

Then, in the app:

1. **Profile**: upload your resume, click *Extract profile*, then review and save it.
2. **LLM**: pick a provider and model, save your API key, click *Test connection*, then save. You can skip this
   step and run keyword-only.
3. **Companies**: every covered company starts selected. Untick the ones you don't want, or add your own.
4. **Filters**: fill these only where you want something different from your profile. For example: roles, places,
   remote/hybrid, experience, seniority, time window, minimum fit score.
5. **Email & schedule**: enter your SMTP server and click *Send test email*. Set a recipient and a schedule.
6. **Run & preview**: run the search, look at the email, then click *Send* or *Discard*.

To get emails on a schedule, keep the scheduler running in a terminal:

```bash
uv run jobscout schedule
```

## How it works

```
resume ──► profile ──┐
saved filters ───────┴─► criteria ─► companies ─► fetch every board (parallel)
                                                     │
   date & time window ◄─────────────────────────────┘
      ─► role / place / work mode / type / keywords / seniority   (cheap, listing fields)
      ─► full postings for the survivors only
      ─► experience requirement (parser, LLM fallback)
      ─► relevance judge: fit 0-100 + reason (LLM, batched, cached)
      ─► rank ─► drop already-sent ─► digest ─► [preview: wait for Send] ─► email
```

The pipeline is a LangGraph `StateGraph` (`jobscout/graph/`). Every run is checkpointed in SQLite. That's what lets a
preview wait for your decision, and a failed send resume later without fetching the boards again
(`jobscout retry <run>`). The UI, the CLI and the scheduler all call the same `service.run_search()`.

Where the LLM is used, and where it isn't:

| Step | LLM? |
|---|---|
| Resume → profile | Yes. Without a model, simple heuristics fill in what they can. |
| Role → extra search terms ("Product Designer" → "UX Designer") | Optional. Cached, and you can edit the result. |
| Relevance and fit score | Yes, and this is the main value. Jobs are batched 12 per call. Each verdict is cached per job, so yesterday's jobs are free today. |
| Experience requirement | Only when the parser can't read it *and* unknown requirements would be dropped. |
| Fetching, dates, location, dedupe, email | Never. |

If the model fails on a job, the job isn't dropped: it goes in the email marked "unscored".

## Language models

The `llm:` section of `config.yaml` holds the settings (the LLM page in the UI edits them). A `default` model serves
every task, and `roles` can override it per task: `resume_extractor`, `role_expander`, `relevance_judge`,
`experience_reader`. There are ready-made examples in [docs/config-examples/](docs/config-examples/):

| File | Setup |
|---|---|
| [openai.yaml](docs/config-examples/openai.yaml) | OpenAI for everything |
| [anthropic.yaml](docs/config-examples/anthropic.yaml) | Anthropic for everything |
| [gemini.yaml](docs/config-examples/gemini.yaml) | Google Gemini for everything |
| [ollama.yaml](docs/config-examples/ollama.yaml) | A local model. Nothing leaves your machine. |
| [openai-compatible.yaml](docs/config-examples/openai-compatible.yaml) | LM Studio, vLLM, llama.cpp, OpenRouter... |
| [mixed.yaml](docs/config-examples/mixed.yaml) | A strong model for the resume, a cheap one for the daily judging |
| [keyword-only.yaml](docs/config-examples/keyword-only.yaml) | No LLM at all |

API keys go in `.env` (see [.env.example](.env.example)), never in `config.yaml`. The UI can write them to
`~/.jobscout/.env` for you, with only your user able to read the file.

A few more things:

- **Budget.** `llm.budget.max_calls_per_run` and `max_jobs_judged_per_run` cap each run. The most recent jobs are
  judged first.
- **Structured output.** JobScout uses the model's native tool or JSON mode when it has one. Otherwise (common with
  small local models) it puts the JSON schema in the prompt, parses the reply, and repairs it once if needed.
- **Checking models.** `jobscout llm check` pings each task's model. `jobscout llm eval` scores 50 labelled postings
  from three professions and reports precision, recall and calibration, so you can compare models:
  `jobscout llm eval --model ollama:qwen3:8b`.
- **Privacy.** Your resume text and job postings go to the provider you choose. Choose Ollama to keep them local.

## Email

Any SMTP server works. For Gmail, use host `smtp.gmail.com`, port `587`, STARTTLS, and an
[app password](https://support.google.com/accounts/answer/185833) (Gmail requires 2-step verification for app
passwords). The password comes from the variable named in `smtp.password_env` (default `JOBSCOUT_SMTP_PASSWORD`, set
in `.env`) or from the OS keyring. It's never stored in `config.yaml` or the database. To test your settings, run
`jobscout email test --to you@example.com`.

The email is a table of matches, each with company, role, location, age, experience, fit score and reason. After the
table comes **No match today**, with one line per company explaining what happened. By default you also get a short
email on days with nothing new (the *email on empty days* setting).

## Scheduling

Each saved search has a standard five-field cron schedule in your time zone. `45 8 * * 1-5` means weekdays at 8:45.
The UI builds these schedules for you.

- **`jobscout schedule`** runs in the foreground and picks up changes you make in the UI within five minutes. If your
  laptop was asleep at send time, it catches up within six hours of waking. A run missed while the scheduler wasn't
  running at all is made up once, when it starts.
- **Or use your OS scheduler**, with a crontab line like
  `45 8 * * 1-5 cd /path/to/JobScout2.0 && uv run jobscout run`.

`jobscout schedule --list` shows when each search runs next.

## Companies

The bundled registry covers 68 companies. The table shows how many of them use each provider, and what date each
provider gives JobScout for a posting.

| Provider | Companies | Posting date |
|---|---|---|
| `greenhouse` | 30 (Airbnb, Anthropic, Coinbase, Figma, Stripe, ...) | first published |
| `workday` | 11 (Adobe, NVIDIA, PayPal, Salesforce, Visa, ...) | day only |
| `ashby`, `lever`, `smartrecruiters` | 10 (OpenAI, Palantir, ServiceNow, ...) | exact |
| `eightfold` | Microsoft, Qualcomm | posted time |
| `oracle_hcm` | JPMorgan Chase, DP World, Kotak | day only |
| `amazon`, `apple_jobs`, `atlassian`, `phonepe_feed`, `sharechat`, `mynexthire` | one each | exact or day only |
| `jobvite`, `rippling_ats`, `talentbrew`, `goldman_sachs`, `google_careers` | Nutanix, Rippling, Intuit, Palo Alto Networks, Goldman Sachs, Google | none: dated by when JobScout first sees a posting |

For boards that publish no dates, the first run records the existing backlog without sending it. After that, a
posting counts as new on the day it first appears.

Sixteen companies are listed as **not covered**, each with the reason. Most of these sites block scripted access
(Uber, Booking.com, Indeed) or have no public job list (Meta, Netflix, LinkedIn). They still appear in your email, so
you know they weren't checked. JobScout doesn't try to get around bot protection.

To add a company, use the Companies page with a name, or with the careers-page URL. With a URL, JobScout reads which
job-board vendor the page links to and confirms the board returns real postings before saving it. From the CLI:

```bash
jobscout discover "Acme" --careers-url https://acme.com/careers   # prints what it found
jobscout check                                                     # is every board answering?
jobscout health                                                    # which boards keep failing across runs?
```

If a board fails three runs in a row, the digest says so. That usually means the company moved to a new board.

## Command line

| Command | What it does |
|---|---|
| `jobscout ui` | the web UI |
| `jobscout profile ingest resume.pdf` · `show` · `edit` | build, view and edit your profile |
| `jobscout search show` · `edit` · `import` · `export` | saved searches as YAML (`import` also reads FaangScout 1.0's `scout.yaml`) |
| `jobscout run [--dry-run]` | run now and email the digest, or with `--dry-run` just print it |
| `jobscout preview` | run, show the digest, and ask before sending |
| `jobscout retry <run>` | continue a failed run from where it stopped |
| `jobscout schedule [--list]` | the scheduler |
| `jobscout check` · `discover` · `health` | career-site diagnostics |
| `jobscout llm check` · `eval` | model connectivity and quality |
| `jobscout email test --to ADDRESS` | check SMTP settings |

## Where things live

JobScout keeps everything under `~/.jobscout/`. To use a different directory, set `JOBSCOUT_HOME`.

| File | Contents |
|---|---|
| `config.yaml` | LLM and SMTP settings. `./config.yaml` or `$JOBSCOUT_CONFIG` take precedence. |
| `.env` | API keys and the SMTP password |
| `jobscout.db` | profile, searches, your companies, seen jobs, run history, LLM answer cache |
| `checkpoints.db` | pipeline checkpoints (kept 14 days) |
| `resumes/` | copies of the resumes you uploaded |

## Try it offline

`demo/fixture_board.py` serves Greenhouse-, Lever-, Ashby-, Amazon- and Eightfold-shaped jobs on localhost, so the
whole app runs with no internet access:

```bash
uv run python demo/fixture_board.py --port 8765 &
export JOBSCOUT_COMPANIES_FILE=demo/companies.yaml
uv run jobscout check "Demo Greenhouse Co" "Demo Amazon"
uv run jobscout search edit          # set companies: [Demo Greenhouse Co, ...] and roles: [backend engineer]
uv run jobscout run --dry-run
```

## Security notes

- Secrets (API keys, the SMTP password) live in `.env` or the OS keyring. The UI writes `.env` readable by your
  user only, and neither `config.yaml` nor the database ever holds a secret.
- Job postings are untrusted input. Links in the digest are limited to `http(s)`. Posting text goes into the
  judge's prompt, so a posting could try to talk its way into a higher fit score. That can only affect the ranking
  in your own email.
- Pipeline checkpoints only rebuild an allow-list of JobScout's own types.

## Development

```bash
uv sync                         # includes dev tools and every provider package
uv run pytest                   # 520 tests, offline, about 40s
uv run ruff check .
uv run pytest -m eval           # LLM quality: golden resumes + the judge eval set (needs your config.yaml and keys)
uv run pytest -m live           # real career sites (needs internet access)
```

The tests mock HTTP with payloads captured from the real boards (from 1.0), and test the pipeline end to end
against the fixture board. Language models are replaced by scripted fakes, SMTP runs against a local `aiosmtpd`
server, and the Streamlit pages run headlessly with `AppTest`.

Layout: `jobscout/boards` (1.0's adapters and registry), `filters`, `llm`, `profile`, `graph`, `notify`,
`scheduler`, `store`, `ui`, plus `service.py` and `cli.py`. See [docs/BLUEPRINT.md](docs/BLUEPRINT.md) for more.
