import os

import requests
from env_path import load_env

load_env()

def build_queries(resume_text: str, limit: int = 3):
    """Search words taken from the resume itself."""
    from search_queries import build_search_queries

    return build_search_queries(resume_text, limit=limit)


def search_adzuna_jobs(resume_text: str = "", queries=None):
    app_id = os.getenv("ADZUNA_APP_ID")
    api_key = os.getenv("ADZUNA_API_KEY")

    if not app_id or not api_key:
        print("⚠️ Adzuna credentials missing")
        return []

    where = os.getenv("JOB_SEARCH_LOCATION", "india")
    country = os.getenv("ADZUNA_COUNTRY", "in")

    query_limit = int(os.getenv("ADZUNA_QUERY_LIMIT", "3"))

    # Gemini reads the resume and picks the search words. If it is not
    # available, fall back to the built-in role words.
    # The caller can pass words it already built, so the resume is read once
    # per request instead of once per source.
    search_queries = list(queries or [])

    if not search_queries:
        from search_queries import search_words
        search_queries = search_words(resume_text, limit=query_limit)

    # A board search on one skill word pulls the wrong jobs (a "python"
    # search returns Python developers). Keep the real role names.
    import re as _re

    from search_queries import TITLE_WORDS

    roles_only = [
        query for query in search_queries
        if any(
            word in TITLE_WORDS
            for word in _re.findall(r"[a-z0-9+.#]+", query.lower())
        )
    ]

    if roles_only:
        search_queries = roles_only

    search_queries = search_queries[:query_limit]

    print(f"🔎 Adzuna queries used: {search_queries}")

    all_jobs = []
    seen_ids = set()

    try:
        max_days_old = int(os.getenv("JOB_MAX_AGE_DAYS", "7"))
    except ValueError:
        max_days_old = 7

    for query in search_queries:
        try:
            print(f'🔎 Adzuna search: "{query}"')

            params = {
                "app_id": app_id,
                "app_key": api_key,
                "results_per_page": 20,
                "what": query,
                "where": where,
                "sort_by": "relevance",
            }
            # Ask Adzuna for fresh posts only. The API drops old ones.
            if max_days_old > 0:
                params["max_days_old"] = max_days_old

            response = requests.get(
                f"https://api.adzuna.com/v1/api/jobs/{country}/search/1",
                params=params,
                timeout=10,
            )

            response.raise_for_status()

            results = response.json().get("results", [])

            print(f"📊 Found {len(results)} jobs")

            for index, job in enumerate(results):
                job_id = f"ADZUNA_{job.get('id', index + 1)}"

                if job_id in seen_ids:
                    continue

                seen_ids.add(job_id)

                all_jobs.append({
                    "job_id": job_id,
                    "title": job.get("title", "Unknown"),
                    "company": job.get("company", {}).get("display_name", "Unknown"),
                    "location": job.get("location", {}).get("display_name", "India"),
                    "redirect_url": job.get("redirect_url", ""),
                    "applyUrl": job.get("redirect_url", ""),
                    "source": "Adzuna",
                    "description": job.get("description", ""),
                    "created": job.get("created"),
                })

        except Exception as e:
            print(f"❌ Adzuna error for '{query}': {e}")

    return all_jobs
