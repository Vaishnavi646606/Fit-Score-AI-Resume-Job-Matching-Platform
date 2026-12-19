"""
Job search done by a Groq model with the built-in browser search tool.

Groq runs the search on its own servers for the GPT-OSS models. The model
reads the pages it finds and sends back one answer. One call returns many
jobs, so the free daily quota stays enough.

Returns the same shape as adzuna_service.py, so job_ranker.py can score it.
"""

import json
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import urlparse

import requests
from env_path import load_env

load_env()

API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = os.getenv("GROQ_JOB_MODEL", "openai/gpt-oss-120b")

# Only these models support the browser search tool on Groq.
# The 120b model is the better reader. The 20b model is the fallback.
FALLBACK_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]


# Plain words for the Groq error codes.
ERROR_HINTS = {
    400: "bad request, one parameter is not supported",
    401: "the API key is not valid",
    404: "no provider serves this model name",
    413: "the request is too large for this model",
    429: "rate limit reached, try again later",
    498: "the request is not allowed",
    500: "the Groq server failed",
    503: "the model is busy, try again later",
}


def _models():
    """Model names to try, in order, with no duplicates."""
    wanted = [os.getenv("GROQ_JOB_MODEL", DEFAULT_MODEL)] + FALLBACK_MODELS
    order = []

    for name in wanted:
        name = (name or "").strip()
        if name and name not in order:
            order.append(name)

    return order


def _hint(status_code: int, text: str) -> str:
    hint = ERROR_HINTS.get(status_code, "call failed")
    return f"HTTP {status_code}: {hint}. {text[:160]}"


def _config():
    """Read key and model. Read again on each call, so a change in .env
    works without a restart."""
    return {
        "key": os.getenv("GROQ_API_KEY"),
        "model": os.getenv("GROQ_JOB_MODEL", DEFAULT_MODEL),
        "web": os.getenv("GROQ_WEB_SEARCH", "1") != "0",
    }


def _max_age_days() -> int:
    """Jobs older than this many days are dropped. Default: 7 days."""
    try:
        return max(1, int(os.getenv("JOB_MAX_AGE_DAYS", "7")))
    except ValueError:
        return 7


# Text that shows a job page is closed or no longer takes applicants.
CLOSED_PATTERNS = re.compile(
    r"no longer accepting applications"
    r"|job is closed"
    r"|position closed"
    r"|this job is no longer available"
    r"|job (listing )?(has )?expired"
    r"|this job has expired"
    r"|posting is closed"
    r"|applications? (are|is) closed"
    r"|position (has been|is) filled"
    r"|job not found"
    r"|similar jobs?.*?this job is closed",
    re.I,
)

# "Posted 2026-12-15" or "Posted on 2026-12-15" from the job schema.
ISO_POSTED_PATTERN = re.compile(r"posted\s*(?:on\s*)?(\d{4}-\d{2}-\d{2})", re.I)

# "Posted 2 months ago", "3 days ago", "today", "yesterday" on a job page.
AGE_PATTERN = re.compile(
    r"(?:posted|published|listed)?\s*(\d+\+?|an?|one)?\s*"
    r"(minute|hour|day|week|month|year)s?\s*ago",
    re.I,
)


def _parse_age_days(text: str):
    """Age in days from a relative date or an ISO date, or None."""
    text = (text or "").strip().lower()
    if not text:
        return None
    if text in ("today", "just now", "now"):
        return 0
    if text == "yesterday":
        return 1

    # ISO date from Adzuna, for example 2026-12-15T10:12:25Z.
    iso = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if iso:
        try:
            return (date.today() - date.fromisoformat(iso.group(1))).days
        except ValueError:
            return None

    match = AGE_PATTERN.search(text)
    if not match:
        return None

    count = match.group(1) or "1"
    count = 1 if count in ("a", "an", "one") else int(count.rstrip("+"))
    unit = match.group(2).lower()

    factor = {
        "minute": 0,
        "hour": 0,
        "day": 1,
        "week": 7,
        "month": 30,
        "year": 365,
    }[unit]
    return count * factor


PAGE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml",
}

# Sites that block our server. We cannot check if the job is still open.
# Foundit pages show "Position Closed" for closed jobs, but our check gets
# 403, so a model search result is not enough to trust them.
BLOCKED_SITES = ("foundit.in",)


def _is_blocked_site(url: str) -> bool:
    host = urlparse(url or "").netloc.lower()
    return any(host == site or host.endswith("." + site) for site in BLOCKED_SITES)


# Page text read by a real browser, keyed by URL. One browser checks all links.
_BROWSER_CACHE = {}

# Hosts that refused our browser in this process. Skip them after the
# first block, so every later link does not pay the retry time again.
_BLOCKED_HOSTS = set()

# The job sources run in parallel threads. Only one browser and one profile
# can open at a time, so the browser check holds this lock.
_BROWSER_LOCK = threading.Lock()


# Text that means the site refused the browser, not the job page.
ACCESS_DENIED = re.compile(
    r"access denied|you don't have permission to access|errors\.edgesuite\.net",
    re.I,
)


def _browser_page_texts(urls: list) -> dict:
    """Open blocked links in a real Chrome and read their text.

    Foundit uses Akamai. Headless browsers and fresh profiles often get
    "Access Denied". A persistent profile, a headed Chrome and a retry
    solve it (checked on 4 live foundit links). On a server, run it under
    a virtual display (PLAYWRIGHT_HEADLESS=0 + xvfb) or set
    PLAYWRIGHT_HEADLESS=1 if the site allows it.
    Returns {url: text}. Empty text means the check failed.
    """
    todo = [url for url in urls if url and url not in _BROWSER_CACHE]

    if todo and os.getenv("PLAYWRIGHT_CHECK", "1") != "0":
        with _BROWSER_LOCK:
            _browser_page_texts_locked(todo)

    return {url: _BROWSER_CACHE.get(url, "") for url in urls}


def _browser_page_texts_locked(todo: list):
    """Read the links that are not cached yet. Caller holds _BROWSER_LOCK."""
    todo = [url for url in todo if url and url not in _BROWSER_CACHE]
    if not todo:
        return

    try:
        from playwright.sync_api import sync_playwright

        headless = os.getenv("PLAYWRIGHT_HEADLESS", "0") == "1"
        channel = os.getenv("PLAYWRIGHT_CHANNEL", "chrome")
        profile = os.getenv(
            "PLAYWRIGHT_PROFILE",
            os.path.join(tempfile.gettempdir(), "fitscore_pw_profile"),
        )
        tries = max(1, int(os.getenv("PLAYWRIGHT_TRIES", "2")))

        # Stop all browser checks after this many seconds. A blocked site
        # must not hold the whole job search.
        budget = max(5.0, float(os.getenv("PLAYWRIGHT_BUDGET_SECONDS", "15")))
        deadline = time.monotonic() + budget
        blocked_hosts = _BLOCKED_HOSTS

        with sync_playwright() as p:
            try:
                context = p.chromium.launch_persistent_context(
                    profile,
                    channel=channel,
                    headless=headless,
                    locale="en-IN",
                    args=["--disable-blink-features=AutomationControlled"],
                )
            except Exception:
                # No system Chrome in the container: use the bundled Chromium.
                context = p.chromium.launch_persistent_context(
                    profile,
                    headless=headless,
                    locale="en-IN",
                    args=["--disable-blink-features=AutomationControlled"],
                )

            page = context.new_page()

            for url in todo:
                host = urlparse(url).netloc.lower()
                if host in blocked_hosts or time.monotonic() > deadline:
                    # The site already blocked us, or time is up. Drop it.
                    _BROWSER_CACHE[url] = ""
                    continue

                text = ""

                for attempt in range(tries):
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=25000)
                        page.wait_for_timeout(2500)
                        title = page.title() or ""
                        text = title + " " + (page.inner_text("body") or "")
                    except Exception as error:
                        title = ""
                        text = ""
                        print(f"⚠️ Browser check try {attempt + 1}: {url[:60]}: {error}")

                    if not ACCESS_DENIED.search(title + " " + text[:500]):
                        break

                    # Blocked. Wait, then try the same link again.
                    time.sleep(2)

                if ACCESS_DENIED.search(text[:500]):
                    print(f"⚠️ Browser check blocked: {url[:70]}")
                    blocked_hosts.add(host)
                    text = ""

                _BROWSER_CACHE[url] = re.sub(r"\s+", " ", text)
                time.sleep(1)

            context.close()
    except Exception as error:
        print(
            "⚠️ Browser check not available: "
            f"{type(error).__name__}: {error}"
        )


def _blocked_page(url: str) -> str:
    """Page text for a blocked site, or empty when the browser failed."""
    if url not in _BROWSER_CACHE:
        _browser_page_texts([url])
    return _BROWSER_CACHE.get(url, "")


def _html_to_text(html: str) -> str:
    page = re.sub(
        r"<script.*?</script>|<style.*?</style>", " ", html,
        flags=re.S | re.I,
    )
    page = re.sub(r"<[^>]+>", " ", page)
    return re.sub(r"\s+", " ", page)


def _fetch_page_text(url: str) -> str:
    """Plain text of a job page, or an empty string when the site blocks us.
    Job schema dates (datePosted / validThrough) are added as plain words."""
    try:
        response = requests.get(url, headers=PAGE_HEADERS, timeout=12)
        if response.status_code != 200:
            return ""

        html = response.text
        hints = []

        posted = re.search(r'"datePosted"\s*:\s*"(\d{4}-\d{2}-\d{2})', html, re.I)
        if posted:
            hints.append(f"Posted {posted.group(1)}")

        valid = re.search(r'"validThrough"\s*:\s*"(\d{4}-\d{2}-\d{2})', html, re.I)
        if valid:
            try:
                if date.fromisoformat(valid.group(1)) < date.today():
                    hints.append("job expired")
            except ValueError:
                pass

        return " ".join(hints) + " " + _html_to_text(html)
    except Exception:
        return ""


LINKEDIN_JOB_ID = re.compile(r"linkedin\.com/jobs/view/(?:[^/?#]*-)?(\d{6,})")


def _linkedin_job_id(url: str):
    match = LINKEDIN_JOB_ID.search(url or "")
    return match.group(1) if match else None


def _linkedin_guest_text(job_id: str) -> str:
    """Public LinkedIn job card. It shows the true post age and if the
    job is closed. The normal page blocks our server."""
    url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
    try:
        response = requests.get(url, headers=PAGE_HEADERS, timeout=12)
        if response.status_code != 200:
            return ""
        return _html_to_text(response.text)
    except Exception:
        return ""


# Job links contain the years of experience, for example:
# naukri.com/job-listings-...-2-to-6-years-181226...
URL_EXPERIENCE = re.compile(r"-(\d+)-to-(\d+)-years", re.I)

# "2-5 years", "2 to 6 yrs", "3+ years", "2 years of experience".
RANGE_EXPERIENCE = re.compile(
    r"(\d+)\s*(?:-|–|—|to)\s*(\d+)\s*\+?\s*(?:years?|yrs?)", re.I
)
PLUS_EXPERIENCE = re.compile(r"(\d+)\s*\+\s*(?:years?|yrs?)", re.I)
SINGLE_EXPERIENCE = re.compile(
    r"(\d+)\s*(?:years?|yrs?)\s*(?:of\s+)?(?:work\s+|relevant\s+|hands[- ]on\s+)?experience",
    re.I,
)
FRESHER_WORDS = re.compile(
    r"\b(fresher|freshers|entry[- ]level|no experience|0\s*(?:-|to)\s*1\s*year)\b",
    re.I,
)


def _required_years(job: dict):
    """Lowest years of experience the job asks for, or None."""
    url = job.get("applyUrl") or job.get("url") or ""
    text = " ".join(
        str(job.get(key) or "")
        for key in ("title", "experience", "description")
    )

    found = []

    match = URL_EXPERIENCE.search(url)
    if match:
        found.append(int(match.group(1)))

    if FRESHER_WORDS.search(text):
        found.append(0)

    for match in RANGE_EXPERIENCE.finditer(text):
        found.append(int(match.group(1)))
    for match in PLUS_EXPERIENCE.finditer(text):
        found.append(int(match.group(1)))
    for match in SINGLE_EXPERIENCE.finditer(text):
        found.append(int(match.group(1)))

    return min(found) if found else None


_PROFILE_CACHE = {}
_PROFILE_LOCK = threading.Lock()


def analyze_resume_with_gemini(resume_text: str):
    """Ask Gemini to read the resume: years of experience, level and
    target roles. Works for any resume, with no code change.
    Returns a dict, or None on any problem."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None

    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        model = os.getenv("GEMINI_JOB_MODEL", "gemini-3.5-flash-lite")
        prompt = f"""Read this resume. It can be for any field (software, design, marketing,
finance, sales, support, teaching, healthcare, and so on).
Reply ONLY with JSON, no markdown, in this shape:
{{
  "years_experience": 0,
  "level": "fresher / junior / mid / senior",
  "roles": ["up to 3 job titles this person can apply for now"],
  "location": "city mentioned in the resume, or empty"
}}

Rules:
- roles must fit the field and skills in this resume, not a fixed list.
- years_experience is the years of paid work in the job's field.
  A new graduate with no full-time job in that field is 0.
- Count only work that fits the target roles. Training, courses and
  college projects are not work years.

Resume:
{(resume_text or '')[:4000]}"""

        response = client.models.generate_content(model=model, contents=prompt)
        text = (getattr(response, "text", "") or "").replace("```json", "").replace("```", "").strip()
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None

        data = json.loads(match.group(0))
        if not isinstance(data, dict):
            return None

        try:
            years = max(0.0, float(data.get("years_experience", 0) or 0))
        except (TypeError, ValueError):
            years = 0.0

        roles = [
            str(role).strip()
            for role in (data.get("roles") or [])
            if str(role).strip()
        ][:3]

        level = str(data.get("level") or "").strip().lower()

        # "Fresher" means entry level, so no work years count.
        if level == "fresher":
            years = 0.0

        profile = {
            "years": years,
            "level": level,
            "roles": roles,
            "location": str(data.get("location") or "").strip(),
            "source": "gemini",
        }
        print(
            f"🤖 Gemini resume analysis: {profile['level'] or '?'} "
            f"({years:g} year(s)), roles: {roles}"
        )
        return profile

    except Exception as error:
        print(f"⚠️ Gemini resume analysis skipped: {error}")
        return None


def _candidate_years(resume_text: str) -> float:
    """Years of work experience the resume shows. Set
    CANDIDATE_EXPERIENCE_YEARS in .env to override it."""
    override = (os.getenv("CANDIDATE_EXPERIENCE_YEARS") or "").strip()
    if override:
        try:
            return max(0.0, float(override))
        except ValueError:
            pass

    matches = re.findall(
        r"(\d+(?:\.\d+)?)\+?\s*years?\s+(?:of\s+)?(?:work\s+|professional\s+|industry\s+|full[- ]time\s+)?experience",
        resume_text or "",
        re.I,
    )
    if matches:
        return max(float(value) for value in matches)

    # No stated years of work: treat the resume as entry level.
    return 0.0


def _resume_profile(resume_text: str) -> dict:
    """Resume profile: Gemini when it works, local rules when it does not.
    Cached per resume, so one analysis asks Gemini only once."""
    key = (os.getenv("CANDIDATE_EXPERIENCE_YEARS") or "", hash(resume_text or ""))
    if key in _PROFILE_CACHE:
        return _PROFILE_CACHE[key]

    # All job sources run at the same time. Wait for the first analysis, so
    # the model is called once per resume and not once per source.
    with _PROFILE_LOCK:
        if key in _PROFILE_CACHE:
            return _PROFILE_CACHE[key]

        profile = analyze_resume_with_gemini(resume_text)
        if profile is None:
            profile = {
                "years": _candidate_years(resume_text),
                "level": "",
                "roles": [],
                "location": "",
                "source": "local",
            }

        # A value in .env always wins.
        override = (os.getenv("CANDIDATE_EXPERIENCE_YEARS") or "").strip()
        if override:
            try:
                profile["years"] = max(0.0, float(override))
            except ValueError:
                pass

        _PROFILE_CACHE[key] = profile
        return profile


SENIOR_TITLE = re.compile(
    r"\b(senior|sr\.?|lead|principal|staff|manager|director|architect|head|chief|expert|vice president|vp)\b",
    re.I,
)


def _senior_title(title: str) -> bool:
    """True for a title like 'Senior Engineer' or 'Lead Analyst'.
    'Lead Generation' in marketing is not a senior title."""
    text = re.sub(r"lead\s+generation", "", title or "", flags=re.I)
    return bool(SENIOR_TITLE.search(text))


def _experience_too_high(job: dict, candidate_years: float):
    """True if the job asks for more experience than the candidate has."""
    needed = _required_years(job)
    if needed is None:
        return False, None

    # Allow a small margin above the candidate's level, not a full year.
    limit = candidate_years + 0.5
    if needed > limit:
        return True, needed
    return False, needed


# Naukri job links end with DDMMYY and a 6-digit code, for example
# ...-penetration-tester-...-181226506094 = posted on 18 Dec 2026.
NAUKRI_ID = re.compile(r"naukri\.com/job-listings-.*?-(\d{2})(\d{2})(\d{2})\d{6,}")


def _naukri_posted(url: str):
    """(age in days, date) from a Naukri job link, or None."""
    match = NAUKRI_ID.search(url or "")
    if not match:
        return None

    day, month, year = (int(match.group(i)) for i in (1, 2, 3))
    try:
        posted = date(2000 + year, month, day)
    except ValueError:
        return None

    days = (date.today() - posted).days
    if days < 0 or days > 3650:
        return None
    return days, posted.isoformat()


def _job_status(job: dict, max_age_days: int, candidate_years: float):
    """Check one job page. Returns (keep, reason)."""
    url = job.get("applyUrl") or job.get("url") or ""

    # Job list pages and senior titles never fit an entry-level search.
    if _is_search_page(url, job.get("title") or ""):
        return False, "job list page"

    if candidate_years < 2 and _senior_title(job.get("title") or ""):
        return False, "senior title for an entry level candidate"

    # Experience check first. It does not need the page.
    too_high, needed = _experience_too_high(job, candidate_years)
    if too_high:
        return False, (
            f"asks for {needed}+ years, candidate has {candidate_years:g}"
        )

    # Naukri hides its page text from scripts, but the link has the date.
    naukri = _naukri_posted(url)
    if naukri:
        age_days, iso = naukri
        job["posted"] = iso
        if age_days > max_age_days:
            return False, f"old post (Naukri date {iso}, {age_days} days)"

    # LinkedIn blocks our normal page read. Use its public job card.
    # Other blocked sites (foundit) are read by a real browser.
    page = ""
    if _is_blocked_site(url):
        page = _blocked_page(url)
        if not page:
            return False, "site blocks checks and browser check failed"
    else:
        linkedin_id = _linkedin_job_id(url)
        if linkedin_id:
            page = _linkedin_guest_text(linkedin_id)
        if not page and not naukri:
            page = _fetch_page_text(url)

    if page:
        closed = CLOSED_PATTERNS.search(page)
        if closed:
            return False, f"closed page ({closed.group(0)[:40]})"

        # The first relative date on the page is the true posting date.
        age = AGE_PATTERN.search(page)
        if age:
            job["posted"] = age.group(0).strip()
            page_age = _parse_age_days(age.group(0))
            if page_age is not None and page_age > max_age_days:
                return False, f"old post ({age.group(0).strip()})"
        else:
            iso = ISO_POSTED_PATTERN.search(page)
            if iso:
                job["posted"] = iso.group(1)
                page_age = _parse_age_days(iso.group(1))
                if page_age is not None and page_age > max_age_days:
                    return False, f"old post ({iso.group(1)})"

        return True, ""

    # The site blocked us, so use the date the model stated.
    model_age = _parse_age_days(str(job.get("posted") or ""))
    if model_age is not None and model_age > max_age_days:
        return False, f"old post ({job.get('posted')})"

    return True, ""


def _blocked_urls_to_check(jobs: list, candidate_years: float) -> list:
    """Blocked-site links that still pass the quick checks."""
    urls = []
    seen = set()

    for job in jobs:
        url = (job.get("applyUrl") or job.get("url") or "").strip()
        if not url or url in seen or not _is_blocked_site(url):
            continue

        title = (job.get("title") or "").strip()
        if _is_search_page(url, title):
            continue
        if candidate_years < 2 and _senior_title(title):
            continue

        too_high, _needed = _experience_too_high(job, candidate_years)
        if too_high:
            continue

        seen.add(url)
        urls.append(url)

    return urls


def filter_job_list(jobs: list, resume_text: str = "") -> list:
    """Quick filter for jobs from any source (Adzuna, free web, Groq...).
    Drops job list pages, old posts (when the job has a date), and jobs
    that ask for much more experience than the candidate has.
    No page fetch here, so it stays fast.
    """
    if not jobs:
        return []

    profile = _resume_profile(resume_text)
    candidate_years = profile.get("years", 0.0)
    max_age = _max_age_days()

    # Check blocked-site links in one real browser. Search pages, senior
    # titles and too-senior jobs do not need a browser check.
    blocked_urls = _blocked_urls_to_check(jobs, candidate_years)
    if blocked_urls:
        _browser_page_texts(blocked_urls)

    kept = []
    dropped = {"list page": 0, "old": 0, "experience": 0, "unverified": 0}

    for job in jobs:
        url = (job.get("applyUrl") or job.get("url") or "").strip()
        title = (job.get("title") or "").strip()

        if not url or not title:
            continue
        if _is_search_page(url, title):
            dropped["list page"] += 1
            continue

        age = _parse_age_days(str(job.get("posted") or job.get("created") or ""))
        if age is not None and age > max_age:
            dropped["old"] += 1
            continue

        if _is_blocked_site(url):
            text = _blocked_page(url)
            if not text or CLOSED_PATTERNS.search(text):
                dropped["unverified"] += 1
                continue
            age_match = AGE_PATTERN.search(text)
            if age_match:
                page_age = _parse_age_days(age_match.group(0))
                if page_age is not None and page_age > max_age:
                    dropped["old"] += 1
                    continue
            job["posted"] = (age_match.group(0).strip() if age_match else job.get("posted", ""))

        if candidate_years < 2 and _senior_title(title):
            dropped["experience"] += 1
            continue

        too_high, _needed = _experience_too_high(job, candidate_years)
        if too_high:
            dropped["experience"] += 1
            continue

        kept.append(job)

    print(
        f"🧹 Filtered {len(jobs) - len(kept)} jobs "
        f"(old: {dropped['old']}, list pages: {dropped['list page']}, "
        f"too senior: {dropped['experience']}, "
        f"unverified sites: {dropped['unverified']})"
    )
    return kept


def _keep_open_recent(
    jobs: list, limit: int, max_age_days: int, candidate_years: float = 0.0
) -> list:
    """Drop closed, old and too-senior jobs. Run the checks at the same time."""
    if not jobs:
        return []

    # Read all blocked links in one real browser before the parallel checks.
    blocked = _blocked_urls_to_check(jobs, candidate_years)
    if blocked:
        _browser_page_texts(blocked)

    with ThreadPoolExecutor(max_workers=min(5, len(jobs))) as pool:
        checks = list(
            pool.map(
                lambda job: _job_status(job, max_age_days, candidate_years),
                jobs,
            )
        )

    kept = []
    for job, (keep, reason) in zip(jobs, checks):
        if not job.get("company") or job["company"] == "Unknown":
            keep, reason = False, "no company name"
        if keep:
            kept.append(job)
        else:
            print(f"🚫 Dropped Groq job: {job.get('title', '?')[:50]} — {reason}")

    return kept[:limit]


def _build_prompt(resume_text: str, location: str, limit: int, profile=None) -> str:
    # Send the whole resume, so the model sees the experience and education.
    resume_snippet = re.sub(r"[ \t]+", " ", resume_text or "").strip()[:5000]
    max_age = _max_age_days()
    today = date.today().isoformat()
    month_year = date.today().strftime("%B %Y")
    profile = profile or {}
    years = profile.get("years")
    if years is None:
        years = _candidate_years(resume_text)
    level = (
        "entry level (fresher, 0 to 1 years)"
        if years < 1
        else f"about {years:g} years of work experience"
    )
    roles = profile.get("roles") or []
    roles_line = (
        f"Target roles: {', '.join(roles)}.\n" if roles else ""
    )

    return f"""Today is {today}. Search the web for FRESH, currently open job postings that fit this resume.

Location preference: {location}
{roles_line}Find up to {limit} jobs. All must be posted in the last {max_age} days and still accept applications.

Candidate experience: {level}. Only include jobs that need this level or less.

Rules:
- Only use job posts you found in the search results.
- Use date words in your searches, for example "jobs posted today", "jobs this week", "hiring {month_year}", "posted 2 days ago".
- The resume can be for any field. The job can be full-time, part-time, internship, contract or remote. Use only the target roles, skills and education from the resume below.
- Use the target roles and the skills from the resume below to pick the right jobs.
- Read the required experience in each job. Skip every job that asks for more experience than the candidate has. For an entry level candidate, skip jobs that ask for 2 years or more.
- Open each job page and check it before you include it.
- Skip any job that says "no longer accepting applications", "job expired", "applications closed" or similar.
- Skip any job older than {max_age} days, for example "Posted 2 months ago" or "30+ days ago". Do not guess the date. If the page does not show a clear recent date, skip the job.
- Prefer job boards for {location} and company career pages that show the post date.
- Never invent a company, title or URL.
- Copy each URL exactly as it appears.
- Give a 2 to 3 sentence description of the role and its required skills,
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
    "source": "linkedin.com / naukri.com / foundit.in / other",
    "posted": "date from the page, e.g. 2026-12-18 or 2 days ago",
    "experience": "required years as written, e.g. 0-1 years or Fresher",
    "description": "2-3 sentences with the required skills"
  }}
]"""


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


def _jobs_from_tools(executed_tools, limit: int):
    """Fallback: turn the browser search results into job cards."""
    jobs = []
    seen = set()

    for tool in executed_tools or []:
        if tool.get("type") != "browser_search":
            continue

        results = (tool.get("search_results") or {}).get("results") or []

        for item in results:
            url = (item.get("url") or "").strip()
            title = (item.get("title") or "").strip()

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
                return jobs

    return jobs


# Links to job search pages, not to one job post.
SEARCH_PAGE_URL = re.compile(
    r"linkedin\.com/jobs/[a-z0-9-]+-jobs/?$"
    r"|linkedin\.com/jobs/search"
    r"|/jobs/search"
    r"|/job-search"
    r"|/jobs\?"
    r"|/search\?"
    r"|-[a-z0-9-]+-jobs/?(?:$|\?)"
    r"|/jobs-in-",
    re.I,
)

# Titles of pages that list many jobs, in any field.
LIST_PAGE_TITLE = re.compile(
    r"^[\d,]+\+?\s+jobs\b"
    r"|\bjobs\s+in\b"
    r"|\bjob openings\b"
    r"|\bjobs?\b.*\b(apply to|vacancies|hiring now)\b"
    r"|\bjobs\s*$"
    r"|\(job list\)",
    re.I,
)


def _is_search_page(url: str, title: str) -> bool:
    """True for a page that lists many jobs or is a site home page,
    not one job post."""
    parsed = urlparse(url or "")
    if parsed.scheme in ("http", "https") and parsed.path.strip("/") == "":
        return True
    if SEARCH_PAGE_URL.search(url):
        return True
    return bool(LIST_PAGE_TITLE.search(title or ""))


def _company_from_title(title: str) -> str:
    """Company name from a title like 'Engineer at Acme' or 'Engineer | Acme'."""
    match = re.search(r"(?:\bat\s+|@)\s*([^|]+)", title or "", re.I)
    if match:
        name = match.group(1).strip(" -,|")
        name = re.sub(r",\s*[A-Z]{2}$", "", name).strip()
        return name
    if "|" in (title or ""):
        return title.split("|")[-1].strip()
    return ""


def _normalize(raw_jobs, limit: int, prefix: str = "GROQ"):
    jobs = []
    seen = set()

    for index, item in enumerate(raw_jobs or []):
        if not isinstance(item, dict):
            continue

        url = (item.get("url") or item.get("applyUrl") or "").strip()
        title = (item.get("title") or "").strip()

        if not url or not title:
            continue

        if _is_search_page(url, title):
            continue

        # A fallback link from the search tool has no company. It is
        # often a search page or an old post, so drop it.
        if prefix == "GROQLINK" and not (item.get("company") or "").strip():
            continue

        key = (title.lower(), (item.get("company") or "").lower())
        if key in seen:
            continue
        seen.add(key)

        source = (item.get("source") or urlparse(url).netloc or "web").strip()
        company = (item.get("company") or "").strip()
        if not company or company.lower() == "unknown":
            company = _company_from_title(title) or "Unknown"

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


def _free_fallback(resume_text: str, limit: int, profile: dict) -> list:
    """Free job sources, used when the Groq limit is hit. No model quota."""
    jobs = []

    try:
        from free_web_search import search_jobs_web_free
        from search_queries import search_words

        roles = profile.get("roles") or search_words(resume_text, limit=3)
        jobs = search_jobs_web_free(resume_text, limit=limit, roles=roles)
    except Exception as error:
        print(f"⚠️ Free web fallback failed: {error}")

    if len(jobs) < limit:
        try:
            from free_job_feeds import search_free_job_feeds

            jobs.extend(search_free_job_feeds(resume_text, limit=limit))
        except Exception as error:
            print(f"⚠️ Free feed fallback failed: {error}")

    cleaned = []
    seen = set()

    for job in jobs:
        url = (job.get("applyUrl") or job.get("url") or "").strip()
        title = (job.get("title") or "").strip()

        if not url or not title or url in seen:
            continue
        if _is_search_page(url, title):
            continue
        if not (job.get("company") or "").strip() or job.get("company") == "Unknown":
            continue

        seen.add(url)
        job.setdefault("posted", "")
        job.setdefault("experience", "")
        cleaned.append(job)

    # Same checks as the Groq jobs: closed pages and old posts are dropped.
    cleaned = _keep_open_recent(
        cleaned, limit, _max_age_days(), profile.get("years", 0.0)
    )

    if cleaned:
        print(f"🆓 Free fallback returned {len(cleaned)} jobs")
    return cleaned


def search_jobs_with_groq(resume_text: str, limit: int = 10):
    """
    Search live job posts with a Groq model and the browser search tool.
    If the Groq limit is hit, free sources are used instead, so the
    function still returns jobs when it can.
    """
    config = _config()

    if not config["key"]:
        print("⚠️ GROQ_API_KEY missing, skipping Groq job search")
        return []

    location = os.getenv("JOB_SEARCH_LOCATION", "India")

    # Read the resume once: years of experience and target roles.
    profile = _resume_profile(resume_text)
    candidate_years = profile.get("years", 0.0)

    # Ask for extra jobs, because the filters below drop some of them.
    ask = limit + 4

    body = {
        "model": config["model"],
        "messages": [
            {
                "role": "user",
                "content": _build_prompt(resume_text, location, ask, profile),
            }
        ],
        "temperature": 0.2,
        "max_tokens": 3000,
        "reasoning_effort": "low",
    }

    if config["web"]:
        body["tools"] = [{"type": "browser_search"}]

    headers = {
        "Authorization": f"Bearer {config['key']}",
        "Content-Type": "application/json",
    }

    try:
        payload = None

        for attempt, model in enumerate(_models()):
            body["model"] = model

            print(
                f'🔎 Groq web job search: "{location}", limit {limit}, model {model}'
            )

            response = requests.post(API_URL, headers=headers, json=body, timeout=120)

            if response.status_code == 200:
                payload = response.json()
                break

            print(f"❌ Groq job search {model}: {_hint(response.status_code, response.text)}")

            # A wrong model name or a full daily quota is worth the next name.
            # The fallback model has its own quota.
            if response.status_code in (400, 404, 429) and attempt + 1 < len(_models()):
                continue

            break

        if payload is None:
            print("🆓 Groq is not available, using free job sources")
            return _free_fallback(resume_text, limit, profile)

        choice = (payload.get("choices") or [{}])[0]
        message = choice.get("message") or {}

        jobs = _normalize(_extract_json(message.get("content") or ""), ask)

        # Keep the pages the search tool read when the model answers with prose.
        if len(jobs) < ask:
            extra = _normalize(
                _jobs_from_tools(message.get("executed_tools"), ask),
                ask,
                prefix="GROQLINK",
            )
            known_urls = {job["applyUrl"] for job in jobs}

            for job in extra:
                if job["applyUrl"] in known_urls:
                    continue
                jobs.append(job)
                known_urls.add(job["applyUrl"])

                if len(jobs) >= ask:
                    break

        # Drop closed, old and too-senior jobs. Only keep fresh, open posts.
        print(f"👤 Candidate experience: {candidate_years:g} year(s)")
        jobs = _keep_open_recent(jobs, limit, _max_age_days(), candidate_years)

        usage = payload.get("usage") or {}
        print(
            f"✅ Groq web search returned {len(jobs)} fresh jobs "
            f"({usage.get('total_tokens')} tokens)"
        )

        # If every Groq job was dropped, fill the list from free sources.
        if not jobs:
            print("🆓 No Groq job passed the checks, using free job sources")
            jobs = _free_fallback(resume_text, limit, profile)

        return jobs

    except Exception as error:
        print(f"❌ Groq web job search failed: {error}")
        print("🆓 Groq call failed, using free job sources")
        try:
            return _free_fallback(resume_text, limit, _resume_profile(resume_text))
        except Exception as fallback_error:
            print(f"❌ Free job fallback failed: {fallback_error}")
            return []
