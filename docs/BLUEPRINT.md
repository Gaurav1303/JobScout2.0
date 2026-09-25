# JobScout 2.0: Blueprint

A local, general-purpose job-watching agent. It works for any role, any
location and any list of companies, driven by the user's resume. It sends an
email digest of the new matching openings from a time window the user
chooses (for example, the last 24 hours). The backend is a LangGraph
pipeline, and the LLM provider can be swapped (OpenAI, Gemini, Anthropic, or
local models through Ollama or another OpenAI-compatible server).

Built on what FaangScout 1.0 proved: 22 career-site adapters, a company
registry with automatic board discovery, time-window, location and experience
filters, first-seen dating for undated boards, and a per-company "why no
match" summary.

---

## 1. Scope and decisions

| Decision | Choice |
|---|---|
| Users | **One local user** for now. The data model keeps a `user_id` column so multi-user can come later without a migration rewrite. No auth and no hosting. |
| Runs where | The user's machine, or any machine they ask an agent to run it on |
| UI | **Streamlit** |
| Resume | Parsed once into an **editable structured profile** that pre-fills the filters |
| Email | **Plain SMTP**: any server, e.g. a Gmail app password |
| LLM | **Any provider**, set in config. The app still runs with **no LLM**, in keyword-only mode. |
| Agent backend | **LangGraph** `StateGraph` |
| Language | Python 3.11+ |

Out of scope for v2.0: auto-applying, a hosted multi-tenant service, payments,
and getting past bot protection. Sites that block scripted access stay
uncovered and are reported as such, as in 1.0.

---

## 2. How it works (user's view)

1. **Profile:** upload a resume (PDF/DOCX). The LLM extracts:
   - target roles
   - years of experience
   - seniority
   - skills
   - preferred locations
   - industries

   The user reviews and edits the result.
2. **Companies:** pick from the bundled registry (~60 companies with working
   adapters) or add one by name, or by name plus careers-page URL. Unknown
   companies go through board discovery.
3. **Filters:**
   - roles
   - include/exclude keywords
   - locations and remote/hybrid
   - experience range
   - seniority
   - employment type
   - **time window** (e.g. 12h, 24h, 48h, 7d, or custom)
   - minimum fit score
   - max results
4. **Email and schedule:** recipient address, SMTP settings, send time and
   frequency, and whether to send a mail on days with no matches.
5. **Run now / Preview:** runs the agent, shows the matches in the UI, and
   the user clicks **Send**. On a schedule it sends automatically.

The email is a table of matches, each with company, role, location, age,
experience, fit score, a one-line reason, and a link. It ends with the
per-company "No match today: why" summary from 1.0.

---

## 3. Architecture

```
┌────────────── Streamlit UI ───────────────┐      ┌─ Scheduler (APScheduler) ─┐
│ Profile · Companies · Filters · LLM · Email│      │  daily/N-hourly trigger    │
│ Run & Preview · History                    │      └────────────┬───────────────┘
└───────────────┬────────────────────────────┘                   │
                │ calls                                           │ calls
                ▼                                                 ▼
        ┌──────────────── jobscout.service (Python API) ────────────────┐
        │   run_search(search_id, mode="preview"|"send")                  │
        └───────────────────────────┬────────────────────────────────────┘
                                    ▼
                       LangGraph pipeline (section 5)
          ┌──────────────┬──────────────┬──────────────┬─────────────┐
          ▼              ▼              ▼              ▼             ▼
      boards lib      filters        llm layer       notify        store
   (ported from 1.0) (general)   (any provider)    (SMTP)     (SQLite: profile,
   providers,registry,                                         searches, seen,
   discovery,first-seen                                        first-seen, runs,
                                                               llm cache,
                                                               checkpoints)
```

The **UI and the scheduler never call providers or LLMs directly.** Both go
through `service.run_search()`, which runs the graph. That keeps the CLI, the
UI and scheduled runs identical.

---

## 4. Repository layout

```
jobscout/
  pyproject.toml            # uv-managed; extras: [openai], [gemini], [anthropic], [ollama]
  .env.example              # API keys, SMTP password
  config.example.yaml       # LLM + app settings (section 6)
  jobscout/
    boards/                 # PORTED from FaangScout 1.0, mostly unchanged
      models.py  normalize.py  first_seen.py  seen.py  check.py  discover.py
      providers/            # greenhouse lever ashby smartrecruiters workday eightfold
                            # oracle_hcm amazon apple_jobs phonepe_feed sharechat
                            # jobvite rippling_ats talentbrew atlassian goldman_sachs
                            # google_careers mynexthire ...
      companies/            # registry.py resolver.py levels.py + data/*.yaml
    profile/
      parse.py              # PDF/DOCX -> text (pypdf, python-docx)
      extract.py            # text -> Profile via LLM structured output
      schema.py             # Profile (Pydantic)
    llm/
      config.py             # LLMSettings (Pydantic), loaded from config.yaml + env
      factory.py            # get_model(role) -> BaseChatModel via init_chat_model
      structured.py         # with_structured_output + fallback parser + retries
      cache.py              # SQLite cache keyed by (task, model, input hash)
    filters/                # generalized, deterministic
      time_window.py  location.py  experience.py  keywords.py  employment.py  seniority.py
      role_prefilter.py     # cheap title/keyword gate before the LLM
    graph/
      state.py              # ScoutState (TypedDict + reducers)
      nodes/                # one file per node (section 5)
      build.py              # build_graph(checkpointer) -> CompiledGraph
    notify/
      email.py              # SMTP sender (smtplib, STARTTLS/SSL)
      templates/digest.html.j2  digest.txt.j2
    store/
      db.py                 # SQLModel/SQLite engine
      models.py             # tables (section 8)
    scheduler/runner.py     # APScheduler: jobs per saved search
    service.py              # run_search(), preview/send
    cli.py                  # typer: run, preview, schedule, check, discover, profile
    ui/app.py               # Streamlit multipage entry
    ui/pages/               # 1_Profile 2_Companies 3_Filters 4_LLM 5_Email 6_Run 7_History
  tests/
```

---

## 5. The LangGraph pipeline

### State
```python
class ScoutState(TypedDict):
    search_id: str
    profile: Profile                      # from resume, user-edited
    criteria: Criteria                    # roles, locations, window, experience, keywords, ...
    companies: list[ResolvedCompany]      # after registry/discovery
    raw_jobs: Annotated[list[Job], add]   # fan-in reducer across per-company fetches
    source_reports: Annotated[list[SourceReport], add]
    candidates: list[Job]                 # after deterministic filters
    matches: list[ScoredJob]              # after LLM judge (score, reason)
    rejections: Annotated[list[Rejection], add]
    digest: Digest | None                 # rendered email (html + text + subject)
    warnings: Annotated[list[str], add]
```

### Nodes and edges
```
START
  → load_profile          (cached Profile; re-extract only if the resume hash changed)
  → build_criteria        (profile + saved filters → Criteria; expand roles to search terms)
  → resolve_companies     (registry → discovery fallback → "not covered" with reason)
  → fan_out_fetch  ──Send(fetch_company, {company, criteria}) × N──┐   (parallel)
                                                                  ▼
                          fetch_company  (provider.fetch; errors → SourceReport, never raise)
  ← fan-in (reducers merge raw_jobs / source_reports)
  → date_and_window       (first-seen dating, dedupe, time window)
  → prefilter             (location, employment type, include/exclude keywords,
                           cheap role gate on title/department)
  → enrich_details        (fetch full descriptions ONLY for survivors; per-provider concurrency)
  → experience_filter     (1.0 parser + company ladders; LLM fallback when unparsed - optional)
  → judge_relevance  ──Send(judge_batch, 10–20 jobs each)──┐   (LLM, cached, budgeted)
  ← fan-in → rank          (sort by fit score, then recency; apply min score / max results)
  → drop_already_sent     (seen store → "already sent" rejections, as in 1.0)
  → compose_digest        (Jinja2 template; per-company "No match today" summary)
  → [interrupt in preview mode]   ← UI shows digest; user clicks Send / Discard
  → send_email            (SMTP; mark jobs as sent; save first-seen + run log)
END
```

- **Conditional edges:**
  - No companies resolved → go straight to `compose_digest`, which explains why.
  - Zero matches and the setting "email on empty days" is off → skip `send_email`.
  - No LLM configured → skip `judge_relevance`. The `role_prefilter` becomes the role decision, with keyword expansion as in 1.0.
- **Checkpointer:** `SqliteSaver` (from `langgraph-checkpoint-sqlite`) with `thread_id = f"{search_id}:{run_date}"`. This enables:
  - resuming a crashed run from the last node, without refetching boards;
  - preview-then-send through `interrupt_before=["send_email"]`;
  - inspecting any past run.
- **Parallelism:**
  - Board fetching fans out with `Send`, capped by a semaphore of about 8.
  - Judging fans out in batches.
  - Provider concurrency limits from 1.0 carry over (e.g. Eightfold detail fetches at 2).

### Why an LLM at all (and where it must not be)
| Step | LLM? | Reason |
|---|---|---|
| Resume → profile | **Yes** | Unstructured text into a schema |
| Role → search terms | Optional | "Product Designer" → ["product designer", "UX designer", "UI/UX"]. It's cached, and the user can edit the terms. |
| Relevance + fit score | **Yes (main value)** | Generalizes beyond software engineering. Keyword synonym lists don't scale across professions. |
| Experience requirement | Fallback only | The deterministic 1.0 parser handles ~90%. The LLM handles postings it can't parse. |
| Fetching, dates, location, dedupe, email | **Never** | Deterministic, testable, free |

---

## 6. LLM layer: provider-agnostic

`config.yaml`:
```yaml
llm:
  default:                         # used unless a role overrides it
    provider: openai               # openai | google_genai | anthropic | ollama | openai_compatible
    model: gpt-4.1-mini
    temperature: 0
    base_url: null                 # e.g. http://localhost:11434 (ollama) or an OpenAI-compatible server
    api_key_env: OPENAI_API_KEY    # name of the env var; the key itself lives in .env
  roles:                           # optional per-task overrides
    resume_extractor: {provider: anthropic, model: claude-sonnet-5}
    relevance_judge:  {provider: google_genai, model: gemini-2.5-flash}
  budget:
    max_calls_per_run: 200
    max_jobs_judged_per_run: 400
  cache: true
```

- **`factory.get_model(role)`:**
  - Builds the model with LangChain's `init_chat_model(model, model_provider=..., base_url=..., api_key=...)`, so one call site covers every provider.
  - Adds `.with_retry()` and an `InMemoryRateLimiter`.
- **Structured output:**
  - Uses `model.with_structured_output(PydanticSchema)`.
  - Providers or local models without native tool/JSON support fall back to a `PydanticOutputParser` prompt plus one repair retry.
  - Every LLM task has a Pydantic output schema: `Profile`, `RoleExpansion`, `RelevanceVerdict{job_id, relevant, fit_score 0–100, reason ≤ 25 words, matched_skills[]}`, `ExperienceReq`.
- **Cache:** keyed by `(task, provider, model, prompt_version, input_hash)`. A job judged for this profile yesterday isn't judged again today.
- **Graceful degradation:** with no LLM configured or reachable, the run completes in keyword mode and the digest says so.
- **The LLM page in the UI:**
  - pick a provider, a model name and a base URL;
  - a "Test connection" button that sends a 1-token ping;
  - an estimated cost per run, based on the number of jobs judged.
- **Privacy note in the UI:** the resume text goes to the chosen provider. Pick Ollama to keep it on the machine.

---

## 7. Generalizing 1.0's software-engineering assumptions

| 1.0 (software-engineering specific) | 2.0 (general) |
|---|---|
| `ROLE_SYNONYMS` hard-coded for engineering | Role terms come from the profile, plus an LLM expansion step (cached, user-editable). The keyword gate only prefilters; the LLM judge decides. |
| Server-side search sends one `role_query` | Providers take `search_terms: list[str]`. Keyword-search boards (Workday, Eightfold, Oracle, Amazon, Apple, TalentBrew, Google) run once per term, capped at 3, and merge. Full-list boards (Greenhouse, Lever, Ashby, Rippling, ...) need no query. |
| One country (`location: India`) | Several locations (countries or cities) plus remote/hybrid/onsite. `FetchHints.location` becomes `locations: list`, and Apple/Google/Goldman map each one to their own codes. |
| Experience ladders for engineering titles (MTS, SDE) | Keep the ladders, since they're data. Add a generic seniority ladder (Intern / Associate / Mid / Senior / Lead / Manager / Director). Stated years always win, with the LLM as fallback. |
| Role filter decides relevance | LLM `fit_score` against the profile, with a configurable threshold |
| One user's config in `scout.yaml` | SQLite tables. `scout.yaml` import/export stays for power users. |
| GitHub Actions cron | Local APScheduler process (or an OS cron calling `jobscout run`). GitHub Actions stays an optional runner later. |

Kept exactly as in 1.0:
- the provider interface and all adapters;
- registry YAML, discovery, `--check`;
- first-seen store, seen store;
- time-window precision handling (EXACT / DATE_ONLY / FIRST_SEEN);
- the per-company "No match today" funnel;
- "a failed board never fails the run".

---

## 8. Storage (SQLite through SQLModel)

| Table | Holds |
|---|---|
| `user` | id, name, email. One row for now. |
| `profile` | user_id, resume_path, resume_hash, profile_json (edited), updated_at |
| `search` | id, user_id, name, criteria_json, companies[], window_hours, schedule (cron), email_on_empty, active |
| `company_override` | user-added companies and board configs (merged over the bundled registry) |
| `seen_job` | search_id, job_key, sent_at |
| `first_seen` | board_key, job_key, first_seen, last_seen (1.0's JSON store moved into SQLite) |
| `run` | id, search_id, started/finished, counts per stage, status, error, digest_html |
| `llm_cache` | key, value_json, created_at |
| LangGraph checkpoints | managed by `SqliteSaver` in the same DB file or a sibling file |

Files (resumes, the DB) live in `~/.jobscout/` by default, configurable.

---

## 9. Email (SMTP)

- `notify/email.py`: `smtplib` with STARTTLS (587) or SSL (465). Settings in
  the UI: host, port, username, sender, recipient. The password comes from
  `.env` or the OS keyring (`keyring`), never the DB.
- Multipart HTML plus plain text, rendered with Jinja2. Subject example:
  `JobScout: 7 new matches (last 24h) — 2026-09-24`.
- The "Send test email" button in the UI verifies the settings.
- Gmail needs an app password with 2FA on. The UI links to the setup help.

---

## 10. Streamlit UI (pages)

1. **Profile:**
   - upload a resume, then click Extract;
   - the editable form shows roles, years, skills, locations and seniority;
   - "Re-extract" when the resume changes.
2. **Companies:**
   - a multiselect over the registry with coverage badges (✓ covered, ~ undated board, ✗ not covered and why);
   - "Add company", with an optional careers URL, runs discovery and shows sample titles to confirm;
   - "Check boards" runs 1.0's `--check`.
3. **Filters:** roles and search terms (with an "Expand with AI" button), keywords, locations and remote, experience, seniority, employment type, time window, minimum score, max results.
4. **LLM:** provider and model per role, a test-connection button, the budget, and "Keyword-only mode".
5. **Email & schedule:** SMTP settings, a test email, send time and frequency, and "email on days with nothing new".
6. **Run & Preview:**
   - "Run now": live progress per graph node, streamed with `graph.stream(..., stream_mode="updates")`;
   - a results table, the per-company summary, then Send / Discard (resumes the interrupted graph).
7. **History:** past runs, their digests, and counts per stage.

The scheduler runs as a separate process (`jobscout schedule`), because
Streamlit isn't a daemon. It reads active searches from the DB.

---

## 11. Build phases (each ends runnable and tested)

**Phase 0: scaffold and port (no LLM).**
- Set up the new repo, `uv`, ruff, pytest.
- Copy FaangScout's `providers/`, `companies/`, `normalize`, `experience`, `first_seen`, `seen`, `discover`, `check`, and their tests into `jobscout/boards`.
- Generalize `FetchHints` (`search_terms`, `locations`).
- **Done when:** the ported 1.0 tests pass, and `jobscout check` works.

**Phase 1: LLM layer.**
- Build `LLMSettings`, `get_model(role)`, the structured-output helper with fallback, the cache and the budget.
- **Done when:** unit tests pass with LangChain's fake chat models, and a manual smoke test works for each installed provider.

**Phase 2: resume to profile.**
- Parse PDF/DOCX, extract the profile, store it, and add `jobscout profile ingest resume.pdf`.
- **Done when:** golden tests on 3–5 sample resumes (anonymized) extract the fields correctly.

**Phase 3: LangGraph pipeline (deterministic path).**
- Build the state, nodes and fan-out, add the `SqliteSaver` checkpointer, and add `jobscout run --dry-run` in keyword mode.
- **Done when:** a graph test with mocked HTTP gives the same results as 1.0 on the same fixtures.

**Phase 4: relevance judge and generalized filters.**
- Add batched judging, fit scores, role expansion, multi-location, and the seniority ladder.
- Build a small **eval set**: about 50 labelled job/profile pairs across 3 professions. The judge runs against it to compare providers and models.

**Phase 5: email, stores, scheduler.**
- Add the SMTP digest, the seen/first-seen stores in SQLite, the APScheduler runner, and the empty-day policy.

**Phase 6: Streamlit UI.**
- Build all the pages, plus preview → Send through the graph interrupt.

**Phase 7: hardening.**
- Add company discovery from a careers URL (ATS fingerprinting, from 1.0's `probe.py`).
- Add per-provider health reporting, docs, and a sample `config.yaml` for each provider.

---

## 12. Testing strategy

- **Providers:** the 1.0 approach of mocked HTTP from real captured payloads. Ported as-is.
- **Graph:** node unit tests plus an end-to-end graph test with the offline fixture board server (1.0's `demo/fixture_board.py`) and `GenericFakeChatModel`.
- **LLM quality:** the eval set from Phase 4, run with `pytest -m eval` and your own API keys. It reports precision/recall of "relevant" and score calibration for each provider.
- **Email:** `aiosmtpd` or a local debugging SMTP server in tests.
- **Live checks:** `jobscout check` against the real boards, run by hand or on a schedule.

---

## 13. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Career sites change markup or APIs | 1.0 pattern: fail loudly per board (ProviderError), `check` command, fixtures from real captures |
| LLM cost grows with job count | Deterministic filters first, judge only the survivors, cache, per-run budget, a cheap model for judging |
| Small local models give bad JSON | Fallback parser plus a repair retry. If it still fails, the job is marked "unscored", not dropped. |
| Resume privacy | Local provider option, the resume stays on disk, and it's sent only to the provider the user chose |
| Laptop asleep at send time | APScheduler `misfire_grace_time` catches up on wake. An OS cron is documented as an alternative. |
| Undated boards (Google, Goldman, ...) | First-seen store (1.0). The first run records the backlog without sending it. |

---

## 14. Decisions on the open questions

1. **Days with nothing new:** send a short "nothing new, here's why" email
   with the per-company summary. It's a per-search setting
   (`email_on_empty`), on by default.
2. **Fit score:** a configurable threshold (`min_fit_score`). Only jobs at or
   above it go in the email. Jobs below it show up as rejections in the
   per-company summary. Jobs the LLM couldn't score are kept and marked
   "unscored".
3. **Company registry:** the 1.0 registry ships bundled, and a new search
   starts with **every covered company selected**. The user deselects the ones
   they don't want.
4. **Saved searches:** the schema supports several per user, and the UI
   starts with one default search.
