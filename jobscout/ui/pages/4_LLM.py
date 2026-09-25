"""LLM settings: provider and model per task, budget, and a connection test."""

import streamlit as st

from jobscout.llm import ROLES, Budget, LLMSettings, ModelSettings, check_connection
from jobscout.llm.config import DEFAULT_KEY_ENV, PROVIDERS, RoleOverride
from jobscout.service import list_runs
from jobscout.ui.common import app, env_status, privacy_note, save_secret, store_settings

st.title("Language model")
st.caption("Any provider: OpenAI, Gemini, Anthropic, or a local model through Ollama or an OpenAI-compatible server. "
           "Without one, JobScout runs in keyword-only mode.")

ctx = app()
llm = ctx.settings.llm
PROVIDER_LABELS = {"openai": "OpenAI", "google_genai": "Google Gemini", "anthropic": "Anthropic",
                   "ollama": "Ollama (local)", "openai_compatible": "OpenAI-compatible server (LM Studio, vLLM, ...)"}
ROLE_LABELS = {"resume_extractor": "Resume → profile", "role_expander": "Role → search terms",
               "relevance_judge": "Relevance judge (fit score)", "experience_reader": "Experience requirement fallback"}
EXAMPLES = {"openai": "gpt-4.1-mini", "google_genai": "gemini-2.5-flash", "anthropic": "claude-sonnet-5",
            "ollama": "qwen3:8b", "openai_compatible": "the model name your server lists"}

configured = llm.default is not None or bool(llm.roles)
enabled = st.toggle("Use a language model", llm.enabled and configured, help="Off = keyword-only mode: no LLM calls at all.")
if enabled and not configured:
    st.caption("Not set up yet: pick a provider and model below, test the connection, then save.")
privacy_note()

st.subheader("Default model")
st.caption("Used for every task unless you pick another model for it below.")
default = llm.default or ModelSettings(provider="openai", model="gpt-4.1-mini")
left, right = st.columns(2)
provider = left.selectbox("Provider", PROVIDERS, index=PROVIDERS.index(default.provider), format_func=PROVIDER_LABELS.get,
                          disabled=not enabled)
model = right.text_input("Model", default.model if default.provider == provider else EXAMPLES[provider],
                         help=f"e.g. {EXAMPLES[provider]}", disabled=not enabled)
left, middle, right = st.columns(3)
needs_url = provider in ("ollama", "openai_compatible")
base_url = left.text_input("Base URL", default.base_url or ("http://localhost:11434" if provider == "ollama" else ""),
                           disabled=not enabled or not needs_url,
                           help="Ollama: http://localhost:11434 · LM Studio: http://localhost:1234/v1")
key_env = middle.text_input("API key variable", default.api_key_env or DEFAULT_KEY_ENV[provider] or "",
                            disabled=not enabled or provider == "ollama",
                            help="The environment variable holding the key (in .env). The key itself is never stored in config.yaml.")
temperature = right.number_input("Temperature", 0.0, 2.0, default.temperature, 0.1, disabled=not enabled)
st.caption("Key: " + env_status(key_env if provider != "ollama" else None))

with st.expander("Save an API key to ~/.jobscout/.env"):
    secret = st.text_input("API key", type="password", key="secret")
    if st.button("Save key", disabled=not (secret and key_env)):
        path = save_secret(key_env, secret)
        st.success(f"Saved {key_env} to {path} (readable only by you).")

current_default = ModelSettings(provider=provider, model=model.strip() or EXAMPLES[provider], temperature=temperature,
                                base_url=base_url.strip() or None if needs_url else None,
                                api_key_env=(key_env.strip() or None) if provider != "ollama" else None,
                                timeout=default.timeout, requests_per_second=default.requests_per_second,
                                structured_output=default.structured_output,
                                input_price_per_mtok=default.input_price_per_mtok,
                                output_price_per_mtok=default.output_price_per_mtok)
if st.button("Test connection", disabled=not enabled):
    with st.spinner(f"Pinging {current_default.describe()}..."):
        ok, detail = check_connection(current_default)
    (st.success if ok else st.error)(detail)

st.subheader("Per-task models")
overrides: dict[str, RoleOverride] = {}
for role in ROLES:
    existing = llm.roles.get(role)
    with st.expander(f"{ROLE_LABELS[role]}" + (f" - {existing.provider or provider}:{existing.model}" if existing and existing.model else " - default")):
        use_own = st.toggle("Use a different model", existing is not None, key=f"own-{role}", disabled=not enabled)
        if use_own:
            left, right = st.columns(2)
            role_provider = left.selectbox("Provider", PROVIDERS, key=f"p-{role}", format_func=PROVIDER_LABELS.get,
                                           index=PROVIDERS.index(existing.provider) if existing and existing.provider else PROVIDERS.index(provider))
            role_model = right.text_input("Model", (existing.model if existing else "") or EXAMPLES[role_provider], key=f"m-{role}")
            role_url = st.text_input("Base URL", (existing.base_url if existing else "") or "", key=f"u-{role}",
                                     disabled=role_provider not in ("ollama", "openai_compatible"))
            overrides[role] = RoleOverride(provider=role_provider, model=role_model.strip(), base_url=role_url.strip() or None)

st.subheader("Budget and cost")
left, middle, right = st.columns(3)
max_calls = left.number_input("Max LLM calls per run", 0, 5000, llm.budget.max_calls_per_run)
max_jobs = middle.number_input("Max jobs judged per run", 0, 5000, llm.budget.max_jobs_judged_per_run,
                               help="Beyond this, jobs are listed without a fit score (most recent are judged first).")
cache = right.toggle("Cache answers", llm.cache, help="A job judged yesterday isn't judged (or paid for) again.")

left, right = st.columns(2)
price_in = left.number_input("Input price, USD per million tokens", 0.0, 1000.0, default.input_price_per_mtok or 0.0, 0.05)
price_out = right.number_input("Output price, USD per million tokens", 0.0, 1000.0, default.output_price_per_mtok or 0.0, 0.05)
runs = [r for r in list_runs(ctx, limit=10) if r.counts]
judged = max((r.counts.get("experience_ok", 0) for r in runs), default=0)
per_job_in, per_job_out, per_batch = 550, 45, 450
jobs_per_run = min(judged or 60, int(max_jobs))
tokens_in = jobs_per_run * per_job_in + -(-jobs_per_run // 12) * per_batch
tokens_out = jobs_per_run * per_job_out
cost = tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out
st.caption(f"Estimate: ~{jobs_per_run} jobs reach the judge per run ({'from your recent runs' if judged else 'a guess until you run a search'}) "
           f"→ ~{tokens_in / 1000:.0f}k input and ~{tokens_out / 1000:.0f}k output tokens"
           + (f" ≈ **${cost:.3f} per run** before caching; repeat jobs are free." if price_in or price_out else
              ". Enter your model's prices for a cost estimate."))

if st.button("Save LLM settings", type="primary"):
    try:
        new = LLMSettings(enabled=enabled,
                          default=current_default.model_copy(update={"input_price_per_mtok": price_in or None,
                                                                     "output_price_per_mtok": price_out or None}),
                          roles=overrides, budget=Budget(max_calls_per_run=int(max_calls), max_jobs_judged_per_run=int(max_jobs)),
                          cache=cache)
    except ValueError as exc:
        st.error(str(exc))
    else:
        store_settings(ctx, ctx.settings.model_copy(update={"llm": new}))
