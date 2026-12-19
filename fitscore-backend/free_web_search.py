"""
Free web job search. No API key, no cost.

It asks a metasearch engine (DuckDuckGo through the ddgs library) for live
job pages. Each job board is searched by site, so real job posts come back
without a paid job board API.

Returns the same shape as adzuna_service.py, so job_ranker.py can score it.
"""

import os
import re
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urlparse

from env_path import load_env

load_env()

# Sites that hold real job posts. Searched one by one, by site.
# More boards means more chance that a fitting job appears in the result.
JOB_SITES = [
    "naukri.com",
    "foundit.in",
    "in.linkedin.com",
    "in.indeed.com",
    "hirist.tech",
    "instahyre.com",
    "cutshort.io",
    "timesjobs.com",
    "shine.com",
    "glassdoor.co.in",
    "simplyhired.co.in",
    "jooble.org",
    "wellfound.com",
    "apna.co",
    "workatastartup.com",
    "greenhouse.io",
    "lever.co",
]

# A short site search is enough for the thin boards. The big boards need
# the role words, so they get the full query.
SITE_LABELS = {
    "naukri.com": "Naukri",
    "foundit.in": "foundit",
    "in.linkedin.com": "LinkedIn",
    "in.indeed.com": "Indeed",
    "hirist.tech": "Hirist",
    "instahyre.com": "Instahyre",
    "cutshort.io": "Cutshort",
    "timesjobs.com": "TimesJobs",
    "shine.com": "Shine",
    "glassdoor.co.in": "Glassdoor",
    "simplyhired.co.in": "SimplyHired",
    "jooble.org": "Jooble",
    "wellfound.com": "Wellfound",
    "apna.co": "Apna",
    "workatastartup.com": "Work at a Startup",
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
}

# Words that show a link is a single job post, not a search page.
POST_HINTS = (
    "/job/", "/jobs/", "jk=", "viewjob", "/jobdetail", "/j/", "/careers/",
    "/positions/", "/opening", "/vacancy", "/apply", "jdp/",
)

LISTING_WORDS = (
    "- jobs", "jobs in india", "job vacancies", "search/", "job openings",
    "job search", "hiring", "vacancies in",
)

# Pages that talk about jobs but are not job posts.
NOT_A_JOB = (
    "/library/", "/blog", "/article", "/career-advice", "/code360/",
    "/salary", "/companies/", "/interview-questions", "/resume-tips",
)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def build_queries(resume_text: str, roles=None, limit: int = 8):
    """One site search for each board, with the resume search words."""
    if not roles:
        from search_queries import search_words
        roles = search_words(resume_text, limit=3)

    if not roles:
        return []

    # Title words find better job pages than one skill word does.
    try:
        from search_queries import TITLE_WORDS

        titled = [
            word for word in roles
            if any(token in TITLE_WORDS for token in re.findall(r"[a-z0-9+.#]+", word.lower()))
        ]
        if titled:
            roles = titled
    except Exception:
        pass

    queries = []

    for index, site in enumerate(JOB_SITES):
        # The boards are split across the search words, so the result is
        # not built from one role only.
        word = roles[index % len(roles)]
        queries.append(f"site:{site} \"{word}\" jobs")

    return queries[:limit]


def _company_from_url(url: str) -> str:
    """Greenhouse and Lever put the company in the link."""
    parsed = urlparse(url)
    parts = [part for part in parsed.path.split("/") if part]

    if parsed.netloc.endswith("greenhouse.io") and parts:
        return _clean(parts[0]).replace("-", " ").title()

    if parsed.netloc.endswith("lever.co") and parts:
        return _clean(parts[0]).replace("-", " ").title()

    return ""


def _company_from_text(title: str, body: str) -> str:
    for source in (body, title):
        match = re.search(r"\bat\s+([A-Z][\w&.,'\- ]{2,40})", source or "")
        if match:
            return _clean(match.group(1)).rstrip(" .,|")
    return ""


def _is_listing(url: str, title: str) -> bool:
    low_url = url.lower()
    low_title = title.lower()

    if any(hint in low_url for hint in POST_HINTS):
        return False

    return any(word in low_title for word in LISTING_WORDS) or low_url.endswith("-jobs")


def _to_job(item, index: int):
    url = (item.get("href") or item.get("url") or "").strip()
    title = _clean(item.get("title"))
    body = _clean(item.get("body"))

    # Some results come back as engine redirect links (/go/v1/...).
    # They do not open, so drop them.
    if not url.lower().startswith("http"):
        return None
    if "/go/v1/" in url or "duckduckgo.com" in url:
        return None
    if any(part in url.lower() for part in NOT_A_JOB):
        return None
    # Paid ads (bing aclick / ck redirect links) are not real job posts.
    if "bing.com/aclick" in url.lower() or "bing.com/ck/a" in url.lower():
        return None
    if not title:
        return None

    domain = urlparse(url).netloc.replace("www.", "")
    listing = _is_listing(url, title)

    if listing:
        # A board search page. Keep it, but say what it is.
        title = f"{title} (job list)"
        company = SITE_LABELS.get(domain, domain)
    else:
        company = (
            _company_from_url(url)
            or _company_from_text(title, body)
            or SITE_LABELS.get(domain, domain)
        )

    return {
        "job_id": f"WEBFREE_{index}",
        "title": title[:120],
        "company": company[:60],
        "location": "India",
        "applyUrl": url,
        "url": url,
        "source": SITE_LABELS.get(domain, domain),
        "description": body or title,
    }


def search_jobs_web_free(resume_text: str = "", limit: int = 10, roles=None):
    """Search free web results for job pages. Returns a list of job dicts."""
    if os.getenv("FREE_WEB_SEARCH", "1") == "0":
        print("⏭️ Free web search is off (FREE_WEB_SEARCH=0)")
        return []

    try:
        from ddgs import DDGS
    except ImportError:
        print("⚠️ ddgs is not installed, skipping free web search")
        return []

    queries = build_queries(
        resume_text,
        roles=roles,
        limit=int(os.getenv("FREE_WEB_QUERY_LIMIT", "8")),
    )
    if not queries:
        return []

    per_query = max(3, limit // max(1, len(queries)) + 3)

    def run(query):
        """One board search. Each call gets its own client, so the
        searches can run side by side."""
        try:
            print(f'🔎 Free web search: "{query}"')
            with DDGS(timeout=8) as search:
                return search.text(
                    query,
                    max_results=per_query,
                    region="in-en",
                    backend=os.getenv("FREE_WEB_BACKENDS", "google,yahoo,yandex"),
                ) or []
        except Exception as error:
            print(f"❌ Free web search error: {error}")
            return []

    results = []

    # All boards at the same time. One wait instead of eight.
    # A slow board is dropped, so it cannot hold the answer back.
    budget = float(os.getenv("FREE_WEB_TIMEOUT", "8"))
    pool = ThreadPoolExecutor(max_workers=int(os.getenv("FREE_WEB_WORKERS", "6")))

    futures = [pool.submit(run, query) for query in queries]
    done, _pending = wait(futures, timeout=budget)

    for future in done:
        try:
            results.extend(future.result() or [])
        except Exception as error:
            print(f"❌ Free web result error: {error}")

    pool.shutdown(wait=False, cancel_futures=True)

    if len(done) < len(futures):
        print(f"⏭️ Free web search: {len(futures) - len(done)} boards did not answer in time")

    jobs = []
    seen = set()

    for item in results:
        job = _to_job(item, len(jobs) + 1)
        if not job:
            continue

        # Same page found by two different queries.
        if job["applyUrl"] in seen:
            continue
        seen.add(job["applyUrl"])

        jobs.append(job)

    # Single job posts first, board search pages after them.
    jobs.sort(key=lambda job: job["title"].endswith("(job list)"))

    print(f"✅ Free web search returned {len(jobs)} job links")
    return jobs[: limit * 2]
