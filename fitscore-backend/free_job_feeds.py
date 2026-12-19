"""
Key-free live job feeds. No signup, no API key.

Remotive, RemoteOK and Arbeitnow publish public JSON feeds, so this keeps
job search working even when Adzuna or Gemini keys are missing.

Every job is shaped like adzuna_service.py output so job_ranker.py can score it.
"""

import html
import re
from concurrent.futures import ThreadPoolExecutor

import requests

TIMEOUT = 12
HEADERS = {"User-Agent": "FitScore/1.0 (job matching demo)"}

# Words we look for in a job to judge relevance. Only the ones that also
# appear in the resume are used, so the filter follows the resume.
SKILL_VOCAB = [
    "python", "java", "javascript", "typescript", "sql", "react", "node",
    "django", "flask", "fastapi", "docker", "kubernetes", "terraform",
    "aws", "azure", "gcp", "linux", "git", "jenkins", "ci/cd", "ansible",
    "machine learning", "deep learning", "pytorch", "tensorflow", "nlp",
    "data engineer", "data analyst", "etl", "spark", "airflow",
    "penetration", "pentest", "vapt", "burp", "nmap", "metasploit",
    "owasp", "vulnerability", "siem", "splunk", "soc", "incident response",
    "malware", "forensics", "threat", "firewall", "iso 27001", "soc 2",
    "compliance", "ceh", "oscp", "cissp", "red team", "blue team",
    "network security", "application security", "cloud security", "devsecops",
]


def _resume_terms(resume_text: str):
    text = (resume_text or "").lower()
    terms = [word for word in SKILL_VOCAB if word in text]
    return terms or ["engineer"]


def _clean(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(text))
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _remotive(limit: int):
    jobs = []
    try:
        print("🔎 Remotive feed...")
        response = requests.get(
            "https://remotive.com/api/remote-jobs",
            params={"limit": limit},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        for job in response.json().get("jobs", []):
            jobs.append({
                "job_id": f"REMOTIVE_{job.get('id')}",
                "title": job.get("title", "Unknown"),
                "company": job.get("company_name", "Unknown"),
                "location": job.get("candidate_required_location") or "Remote",
                "applyUrl": job.get("url", ""),
                "source": "Remotive",
                "tags": job.get("tags") or [],
                "description": _clean(job.get("description", ""))[:2000],
            })
        print(f"✅ Remotive: {len(jobs)} jobs")
    except Exception as error:
        print(f"❌ Remotive error: {error}")
    return jobs


def _remoteok(limit: int):
    jobs = []
    try:
        print("🔎 RemoteOK feed...")
        response = requests.get(
            "https://remoteok.com/api",
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        data = response.json()
        for job in data:
            # The first item is a legal notice, not a job.
            if not isinstance(job, dict) or not job.get("position"):
                continue

            jobs.append({
                "job_id": f"REMOTEOK_{job.get('id')}",
                "title": job.get("position", "Unknown"),
                "company": job.get("company", "Unknown"),
                "location": job.get("location") or "Remote",
                "applyUrl": job.get("url") or job.get("apply_url", ""),
                "source": "RemoteOK",
                "tags": job.get("tags") or [],
                "description": _clean(job.get("description", ""))[:2000],
            })

            if len(jobs) >= limit:
                break
        print(f"✅ RemoteOK: {len(jobs)} jobs")
    except Exception as error:
        print(f"❌ RemoteOK error: {error}")
    return jobs


def _arbeitnow(limit: int):
    jobs = []
    try:
        print("🔎 Arbeitnow feed...")
        response = requests.get(
            "https://www.arbeitnow.com/api/job-board-api",
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        for job in response.json().get("data", [])[:limit]:
            jobs.append({
                "job_id": f"ARBEITNOW_{job.get('slug')}",
                "title": job.get("title", "Unknown"),
                "company": job.get("company_name", "Unknown"),
                "location": job.get("location") or ("Remote" if job.get("remote") else "Europe"),
                "applyUrl": job.get("url", ""),
                "source": "Arbeitnow",
                "tags": job.get("tags") or [],
                "description": _clean(job.get("description", ""))[:2000],
            })
        print(f"✅ Arbeitnow: {len(jobs)} jobs")
    except Exception as error:
        print(f"❌ Arbeitnow error: {error}")
    return jobs


def _jobicy(limit: int):
    jobs = []
    try:
        print("🔎 Jobicy feed...")
        response = requests.get(
            "https://jobicy.com/api/v2/remote-jobs",
            params={"count": limit},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        for job in response.json().get("jobs", []):
            jobs.append({
                "job_id": f"JOBICY_{job.get('id')}",
                "title": job.get("jobTitle", "Unknown"),
                "company": job.get("companyName", "Unknown"),
                "location": job.get("jobGeo") or "Remote",
                "applyUrl": job.get("url", ""),
                "source": "Jobicy",
                "tags": job.get("jobIndustry") or [],
                "description": _clean(job.get("jobDescription", ""))[:2000],
            })
        print(f"✅ Jobicy: {len(jobs)} jobs")
    except Exception as error:
        print(f"❌ Jobicy error: {error}")
    return jobs


def _himalayas(limit: int):
    jobs = []
    try:
        print("🔎 Himalayas feed...")
        response = requests.get(
            "https://himalayas.app/jobs/api",
            params={"limit": limit},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        for job in response.json().get("jobs", []):
            jobs.append({
                "job_id": f"HIMALAYAS_{job.get('guid') or job.get('id')}",
                "title": job.get("title", "Unknown"),
                "company": job.get("companyName", "Unknown"),
                "location": " / ".join(job.get("locationRestrictions") or []) or "Remote",
                "applyUrl": job.get("applicationLink") or job.get("guid", ""),
                "source": "Himalayas",
                "tags": job.get("categories") or [],
                "description": _clean(job.get("description", ""))[:2000],
            })
        print(f"✅ Himalayas: {len(jobs)} jobs")
    except Exception as error:
        print(f"❌ Himalayas error: {error}")
    return jobs


def _themuse(limit: int):
    jobs = []
    try:
        print("🔎 The Muse feed...")
        response = requests.get(
            "https://www.themuse.com/api/public/jobs",
            params={"page": 1, "descending": "true"},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        for job in response.json().get("results", [])[:limit]:
            locations = [item.get("name", "") for item in job.get("locations") or []]
            jobs.append({
                "job_id": f"MUSE_{job.get('id')}",
                "title": job.get("name", "Unknown"),
                "company": (job.get("company") or {}).get("name", "Unknown"),
                "location": ", ".join(locations) or "Remote",
                "applyUrl": (job.get("refs") or {}).get("landing_page", ""),
                "source": "The Muse",
                "tags": [item.get("name", "") for item in job.get("categories") or []],
                "description": _clean(job.get("contents", ""))[:2000],
            })
        print(f"✅ The Muse: {len(jobs)} jobs")
    except Exception as error:
        print(f"❌ The Muse error: {error}")
    return jobs


def search_free_job_feeds(resume_text: str, limit: int = 30):
    """
    Fetch live jobs from the key-free feeds, then keep the ones that share
    words with the resume. Keeps ranking fast and the results relevant.
    """
    feeds = [_remotive, _remoteok, _arbeitnow, _jobicy, _himalayas, _themuse]

    all_jobs = []
    # Ask every feed at the same time, so the slowest one sets the wait.
    with ThreadPoolExecutor(max_workers=len(feeds)) as pool:
        for jobs in pool.map(lambda feed: feed(limit), feeds):
            all_jobs.extend(jobs)

    if not all_jobs:
        return []

    terms = _resume_terms(resume_text)
    print(f"🧮 Free feeds: filtering with {len(terms)} resume terms")

    def title_score(job):
        title = str(job.get("title", "")).lower()
        tags = " ".join(str(tag) for tag in job.get("tags") or []).lower()

        score = 0
        for term in terms:
            if term in title:
                score += 4
            elif term in tags:
                score += 2
        return score

    def relevance(job):
        body = str(job.get("description", "")).lower()
        body_score = sum(1 for term in terms if term in body)
        return title_score(job) * 2 + body_score

    # The title or the tags must mention a resume term. A weak match in the
    # description alone is what produced unrelated jobs.
    shortlist = [job for job in all_jobs if title_score(job) > 0]

    ranked = sorted(shortlist, key=relevance, reverse=True)

    relevant = [job for job in ranked if relevance(job) > 0]

    if not relevant:
        print("⚠️ Free feeds: no job matched the resume terms")
        return []

    print(f"🧮 Free feeds: {len(all_jobs)} jobs, {len(relevant)} relevant")

    return relevant[:limit]
