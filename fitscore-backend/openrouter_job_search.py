"""
Job search done by an OpenRouter model with the built-in web plugin.

The web plugin makes the model search the live web (LinkedIn, Naukri,
foundit, Indeed, company pages) and returns the pages it read. One call
returns many jobs, so the cost stays low.

Returns the same shape as adzuna_service.py, so job_ranker.py can score it.
"""

import json
import os
import re
from urllib.parse import urlparse

import requests
from env_path import load_env

load_env()

API_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = os.getenv("OPENROUTER_JOB_MODEL", "google/gemini-2.5-flash-lite")

# Cheap models that gave a full JSON answer with the web plugin in a live
# test. gemini-2.5-flash-lite was fast and reliable at about $0.002 a call
# (most of that is the Parallel web search fee). Try the next name when one
# model is not served, so a rename does not break the search.
FALLBACK_MODELS = ["google/gemini-2.5-flash-lite", "meta/muse-ember-1.1"]


# Plain words for the OpenRouter error codes.
ERROR_HINTS = {
    400: "bad request, one parameter is not supported",
    401: "the API key is not valid",
    402: "not enough credits on the account",
    403: "the key spend limit is reached. Raise it at openrouter.ai/settings/keys",
    404: "no provider serves this model name",
    429: "too many requests, try again later",
    502: "the model provider failed. This call is not billed",
}


def _models():
    """Model names to try, in order, with no duplicates."""
    wanted = [os.getenv("OPENROUTER_JOB_MODEL", DEFAULT_MODEL)] + FALLBACK_MODELS
    order = []

    for name in wanted:
        name = (name or "").strip()
        if name and name not in order:
            order.append(name)

    return order


def _hint(status_code: int, text: str) -> str:
    hint = ERROR_HINTS.get(status_code, "call failed")
    return f"HTTP {status_code}: {hint}. {text[:160]}"


def _plugin_variants(limit: int):
    """
    Ways to ask for a web search, cheapest first.

    The model is free. The search engine is not. Parallel costs $0.001 for
    one search, Exa costs $0.007, so try Parallel first and fall back to the
    default engine when the provider rejects it.
    """
    engine = os.getenv("OPENROUTER_WEB_ENGINE", "parallel").strip()
    mode = os.getenv("OPENROUTER_WEB_MODE", "turbo").strip()

    variants = []

    if engine:
        variants.append({
            "id": "web",
            "engine": engine,
            "mode": mode,
            "max_results": min(limit, 10),
        })

    variants.append({"id": "web"})

    return variants


def _config():
    """Read key, model and switches. Read again on each call, so a change
    in .env works without a restart."""
    return {
        "key": os.getenv("OPENROUTER_API_KEY"),
        "model": os.getenv("OPENROUTER_JOB_MODEL", DEFAULT_MODEL),
        "web": os.getenv("OPENROUTER_WEB_SEARCH", "1") != "0",
    }


def _extract_json(text: str):
    if not text:
        return []

    cleaned = text.replace("```json", "").replace("```", "").strip()
    match = re.search(r"\[.*\]", cleaned, re.DOTALL)
    if not match:
        return []

    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []

    return data if isinstance(data, list) else []


def _jobs_from_citations(annotations, limit: int):
    """Fallback: turn the web-search citations into job cards."""
    jobs = []
    seen = set()

    for item in annotations or []:
        if item.get("type") != "url_citation":
            continue

        citation = item.get("url_citation") or {}
        url = (citation.get("url") or "").strip()
        title = (citation.get("title") or "").strip()

        if not url or url in seen:
            continue
        seen.add(url)

        jobs.append({
            "title": title or "Job opening",
            "company": "",
            "location": "",
            "url": url,
            "source": urlparse(url).netloc,
            "description": title or "Job posting found by web search",
        })

        if len(jobs) >= limit:
            break

    return jobs


def _normalize(raw_jobs, limit: int, prefix: str = "WEB"):
    jobs = []
    seen = set()

    for index, item in enumerate(raw_jobs or []):
        if not isinstance(item, dict):
            continue

        url = (item.get("url") or item.get("applyUrl") or "").strip()
        title = (item.get("title") or "").strip()

        if not url or not title:
            continue

        from groq_job_search import _company_from_title, _is_search_page

        if _is_search_page(url, title):
            continue

        source = (item.get("source") or urlparse(url).netloc or "web").strip()
        company = (item.get("company") or "").strip()
        if not company or company.lower() == "unknown":
            company = _company_from_title(title) or "Unknown"

        key = (title.lower(), company.lower())
        if key in seen:
            continue
        seen.add(key)

        jobs.append({
            "job_id": f"{prefix}_{index + 1}",
            "title": title,
            "company": company,
            "location": (item.get("location") or "").strip() or "Not stated",
            "applyUrl": url,
            "url": url,
            "source": source,
            "posted": (item.get("posted") or item.get("posted_date") or "").strip(),
            "experience": (item.get("experience") or "").strip(),
            "description": (item.get("description") or title).strip(),
        })

        if len(jobs) >= limit:
            break

    return jobs


def search_jobs_with_openrouter(resume_text: str, limit: int = 10):
    """
    Search live job posts with an OpenRouter model and the web plugin.

    Returns a list of job dicts, or an empty list on any problem.
    """
    config = _config()

    if not config["key"]:
        print("⚠️ OPENROUTER_API_KEY missing, skipping web job search")
        return []

    if not config["web"]:
        print("⏭️ OPENROUTER_WEB_SEARCH=0, skipping OpenRouter web job search")
        return []

    from groq_job_search import (
        _build_prompt as _job_prompt,
        _resume_profile,
        _keep_open_recent,
        _max_age_days,
    )

    location = os.getenv("JOB_SEARCH_LOCATION", "India")

    # Read the resume once: years of experience and target roles.
    profile = _resume_profile(resume_text)
    candidate_years = profile.get("years", 0.0)

    # Ask for extra jobs, because the checks below drop some of them.
    ask = limit + 4

    body = {
        "messages": [
            {
                "role": "user",
                "content": _job_prompt(resume_text, location, ask, profile),
            }
        ],
        "temperature": 0.2,
        "max_tokens": int(os.getenv("OPENROUTER_MAX_TOKENS", "3000")),
    }

    # Only reasoning models need this. Leave OPENROUTER_REASONING_EFFORT
    # empty for normal models. Set it to "low" for a thinking model.
    effort = os.getenv("OPENROUTER_REASONING_EFFORT", "").strip()
    if effort:
        body["reasoning"] = {"effort": effort}

    headers = {
        "Authorization": f"Bearer {config['key']}",
        "Content-Type": "application/json",
        "HTTP-Referer": os.getenv("APP_URL", "http://localhost:5173"),
        "X-Title": "Fit-Score",
    }

    plugins = _plugin_variants(limit)

    payload = None

    try:
        for plugin in plugins:
            if plugin:
                body["plugins"] = [plugin]
            else:
                body.pop("plugins", None)

            for attempt, model in enumerate(_models()):
                body["model"] = model

                if plugin:
                    print(
                        f'🔎 Web job search: "{location}", limit {limit}, '
                        f'model {model}, engine {plugin.get("engine", "default")}'
                    )

                response = requests.post(API_URL, headers=headers, json=body, timeout=120)

                if response.status_code == 200:
                    payload = response.json()
                    break

                print(f"❌ Web job search {model}: {_hint(response.status_code, response.text)}")

                # A wrong model name is worth the next name. A limit
                # problem stays a limit problem for everything.
                if response.status_code == 404 and attempt + 1 < len(_models()):
                    continue

                break

            if payload is not None:
                break

            # A rejected engine is worth one more try with the default one.
            if response.status_code != 400 or plugin is None:
                return []

        if payload is None:
            return []

        choice = (payload.get("choices") or [{}])[0]
        message = choice.get("message") or {}

        jobs = _normalize(_extract_json(message.get("content") or ""), ask)

        # Keep the cited pages when the model answers with prose.
        if len(jobs) < ask:
            extra = _normalize(
                _jobs_from_citations(message.get("annotations"), ask),
                ask,
                prefix="WEBLINK",
            )
            known_urls = {job["applyUrl"] for job in jobs}

            for job in extra:
                if job["applyUrl"] in known_urls:
                    continue
                jobs.append(job)
                known_urls.add(job["applyUrl"])

                if len(jobs) >= ask:
                    break

        # Same checks as the Groq source: closed, old and too-senior jobs
        # are dropped, and blocked sites are checked in a real browser.
        jobs = _keep_open_recent(jobs, limit, _max_age_days(), candidate_years)

        cost = (payload.get("usage") or {}).get("cost")
        print(f"✅ Web search returned {len(jobs)} jobs (cost ${cost})")

        return jobs

    except Exception as error:
        print(f"❌ Web job search failed: {error}")
        return []
