"""
Job search done directly by Gemini, using Google Search grounding.

One model call can search the live web (LinkedIn, Naukri, Indeed, company
career pages, whatever Google indexes) and return job links.

It returns the same shape as adzuna_service.py so job_ranker.py can score it.
"""

import json
import os
import re
from urllib.parse import urlparse

from env_path import load_env
from google import genai
from google.genai import types

load_env()

DEFAULT_MODEL = os.getenv("GEMINI_JOB_MODEL", "gemini-3.5-flash-lite")


def _client():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("⚠️ GEMINI_API_KEY missing, skipping Gemini job search")
        return None
    return genai.Client(api_key=api_key)


def _build_prompt(resume_text: str, location: str, limit: int) -> str:
    resume_snippet = re.sub(r"\s+", " ", resume_text or "")[:1500]

    return f"""You are a job search agent. Use Google Search to find REAL, currently
open job postings that fit this resume.

Location preference: {location}
Find up to {limit} jobs.

Rules:
- Only use job posts you actually found in search results.
- Include LinkedIn and Naukri results when they appear.
- Never invent a company, title or URL.
- Copy the URL exactly as it appears in the search result.
- Write a 2 to 3 sentence description of the role and its required skills,
  using the words from the posting.

Resume:
{resume_snippet}

Return ONLY a JSON array, no markdown, in this shape:
[
  {{
    "title": "job title",
    "company": "company name",
    "location": "city, country or Remote",
    "url": "https://...",
    "source": "linkedin.com / naukri.com / other",
    "description": "2-3 sentences with the required skills"
  }}
]"""


def _extract_json(text: str):
    if not text:
        return []

    cleaned = text.strip()
    cleaned = cleaned.replace("```json", "").replace("```", "").strip()

    match = re.search(r"\[.*\]", cleaned, re.DOTALL)
    if not match:
        return []

    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []

    return data if isinstance(data, list) else []


def _jobs_from_grounding(response, limit: int):
    """Fallback: build jobs from the grounding links when the model text is not JSON."""
    jobs = []
    try:
        candidates = response.candidates or []
        for candidate in candidates:
            metadata = getattr(candidate, "grounding_metadata", None)
            chunks = getattr(metadata, "grounding_chunks", None) or []
            for chunk in chunks:
                web = getattr(chunk, "web", None)
                if not web or not getattr(web, "uri", None):
                    continue
                jobs.append({
                    "title": getattr(web, "title", None) or "Job opening",
                    "company": "",
                    "location": "",
                    "url": web.uri,
                    "source": urlparse(web.uri).netloc,
                    "description": getattr(web, "title", None) or "",
                })
                if len(jobs) >= limit:
                    return jobs
    except Exception as error:
        print(f"⚠️ Grounding link parse failed: {error}")

    return jobs


def _normalize(raw_jobs, limit: int):
    jobs = []
    seen = set()

    for index, item in enumerate(raw_jobs or []):
        if not isinstance(item, dict):
            continue

        url = (item.get("url") or item.get("applyUrl") or "").strip()
        title = (item.get("title") or "").strip()
        if not url or not title:
            continue

        key = (title.lower(), (item.get("company") or "").lower())
        if key in seen:
            continue
        seen.add(key)

        source = (item.get("source") or urlparse(url).netloc or "gemini").strip()

        jobs.append({
            "job_id": f"GEMINI_{index + 1}",
            "title": title,
            "company": (item.get("company") or "Unknown").strip(),
            "location": (item.get("location") or "").strip() or "Not stated",
            "applyUrl": url,
            "url": url,
            "source": source,
            "description": (item.get("description") or title).strip(),
        })

        if len(jobs) >= limit:
            break

    return jobs


_QUERY_CACHE = {}


def build_search_queries(resume_text: str, limit: int = 3):
    """
    Ask Gemini for job board search words taken from the resume.

    This works on the free tier, because it needs no web search.
    The answer is cached for the same resume, so Adzuna, web search and
    the OpenRouter prompt do not each pay for the same model call.
    Returns a list of short phrases, or an empty list when no key.
    """
    key = (hash(resume_text or ""), limit)
    if key in _QUERY_CACHE:
        return list(_QUERY_CACHE[key])

    client = _client()
    if client is None:
        return []

    resume_snippet = re.sub(r"\s+", " ", resume_text or "")[:1500]

    prompt = f"""Read this resume. Give up to {limit} short search phrases a job
board search box would accept, to find matching jobs in India.

Rules:
- 2 to 4 words each.
- Use the role titles the person can apply for, not company names.
- Most specific role first.
- Return ONLY a JSON array of strings.

Resume:
{resume_snippet}"""

    try:
        response = client.models.generate_content(
            model=DEFAULT_MODEL,
            contents=prompt,
        )

        text = (getattr(response, "text", "") or "").replace("```json", "").replace("```", "")
        match = re.search(r"\[.*\]", text, re.DOTALL)
        if not match:
            return []

        items = json.loads(match.group(0))
        queries = [str(item).strip() for item in items if str(item).strip()]

        print(f"🤖 Gemini search words: {queries}")
        _QUERY_CACHE[key] = queries[:limit]
        return queries[:limit]

    except Exception as error:
        print(f"⚠️ Gemini search words failed: {error}")
        return []


def search_jobs_with_gemini(resume_text: str, limit: int = 10):
    """
    Search live job posts with Gemini + Google Search grounding.

    Returns a list of job dicts, or an empty list when no key or no results.
    """
    client = _client()
    if client is None:
        return []

    location = os.getenv("JOB_SEARCH_LOCATION", "India")
    prompt = _build_prompt(resume_text, location, limit)

    try:
        print(f'🔎 Gemini job search (grounded): "{location}", limit {limit}')

        response = client.models.generate_content(
            model=DEFAULT_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.2,
            ),
        )

        jobs = _normalize(_extract_json(getattr(response, "text", "") or ""), limit)

        # Gemini 3 usually answers with prose plus links, so keep the links
        # even when the JSON block is missing.
        if len(jobs) < limit:
            extra = _normalize(_jobs_from_grounding(response, limit), limit)
            known = {(j["title"].lower(), j["company"].lower()) for j in jobs}
            for job in extra:
                key = (job["title"].lower(), job["company"].lower())
                if key not in known:
                    jobs.append(job)
                    known.add(key)
                if len(jobs) >= limit:
                    break

        print(f"✅ Gemini returned {len(jobs)} jobs")
        return jobs

    except Exception as error:
        print(f"❌ Gemini job search failed: {error}")
        return []
