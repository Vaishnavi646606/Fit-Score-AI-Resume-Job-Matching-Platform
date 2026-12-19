from fastapi import FastAPI, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from rag_service import generate_rag_explanation
import time

import shutil
import os
import re
import uuid
import json
import hashlib
import threading
import requests
from concurrent.futures import (
    ThreadPoolExecutor,
    TimeoutError as FutureTimeoutError,
    wait,
)

from env_path import load_env

load_env()

from job_ranker import rank_jobs
from adzuna_service import search_adzuna_jobs
from gemini_job_search import search_jobs_with_gemini
from openrouter_job_search import search_jobs_with_openrouter
from groq_job_search import search_jobs_with_groq, filter_job_list, _resume_profile
from free_web_search import search_jobs_web_free
from free_job_feeds import search_free_job_feeds

from parser import (
    extract_text_from_pdf,
    extract_skills,
    extract_keywords,
    extract_skills_with_fallback,
)

from matcher import calculate_score
from llm_service import generate_llm_explanation
from memory_utils import log_memory
from auth_service import register as register_user, login as login_user, make_token


app = FastAPI()
log_memory("main_import_complete")


@app.on_event("startup")
async def log_startup_memory():
    log_memory("fastapi_startup_complete")


# ==================================================
# CORS CONFIGURATION
# ==================================================

FRONTEND_URL = (os.getenv("FRONTEND_URL") or "").rstrip("/")

CORS_ORIGINS = [
    "https://fit-score-beta.vercel.app",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
if FRONTEND_URL and FRONTEND_URL not in CORS_ORIGINS:
    CORS_ORIGINS.append(FRONTEND_URL)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==================================================
# HOME
# ==================================================

@app.get("/")
def home():
    return {
        "status": "FitScore Python API Running!",
        "version": "2.0",
    }


class AuthBody(BaseModel):
    email: str
    password: str
    name: str = ""


@app.post("/auth/register")
def auth_register(body: AuthBody):
    user, error = register_user(body.email, body.password, body.name)

    if error:
        return JSONResponse({"success": False, "message": error}, status_code=400)

    return {"success": True, "token": make_token(user["email"]), "user": user}


@app.post("/auth/login")
def auth_login(body: AuthBody):
    user, error = login_user(body.email, body.password)

    if error:
        return JSONResponse({"success": False, "message": error}, status_code=401)

    return {"success": True, "token": make_token(user["email"]), "user": user}


@app.get("/auth/google")
@app.get("/auth/github")
def auth_social():
    """Social login is not wired yet. Send the user to the app with a
    guest token so the demo flow still works."""
    frontend = os.getenv("FRONTEND_URL", "http://localhost:5173")
    token = make_token("guest@fitscore.dev")
    return RedirectResponse(f"{frontend}/auth-callback?token={token}")


@app.get("/health")
def health():
    """Small check the frontend and hosts can call."""
    return {
        "ok": True,
        "mode": "live",
        "sources": {
            "adzuna": bool(os.getenv("ADZUNA_APP_ID") and os.getenv("ADZUNA_API_KEY")),
            "free_web": os.getenv("FREE_WEB_SEARCH", "1") != "0",
            "openrouter": bool(os.getenv("OPENROUTER_API_KEY")) and os.getenv("OPENROUTER_WEB_SEARCH", "1") != "0",
            "groq": bool(os.getenv("GROQ_API_KEY")) and os.getenv("GROQ_WEB_SEARCH", "1") != "0",
            "browser_check": os.getenv("PLAYWRIGHT_CHECK", "1") != "0",
            "gemini": bool(os.getenv("GEMINI_API_KEY")),
            "free_feeds": True,
        },
    }


# ==================================================
# JOB COLLECTION HELPERS
# ==================================================


def _normalize_words(text: str) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", str(text or "").lower())
    return re.sub(r"\s+", " ", text).strip()


def _job_key(job):
    """Key used to drop the same job when two boards return it.

    Title suffixes like "at TIAA, Pune" and company location words are
    ignored, so one job from two boards becomes one result.
    """
    title = _normalize_words(job.get("title"))
    title = re.sub(r"\s+at\s+.*$", "", title)
    title = title.replace("job list", "").strip()

    company = _normalize_words(job.get("company"))
    company = company.split(" ")[0] if company else ""
    return title, company


def _safe_source(name: str, fetch):
    """Run one job source. A broken source must not stop the others."""
    import time

    start = time.perf_counter()

    try:
        jobs = fetch() or []
        print(
            f"⏱️ {name} took {time.perf_counter() - start:.2f} seconds "
            f"and returned {len(jobs)} jobs"
        )
        return name, jobs

    except Exception as error:
        print(f"❌ {name} error: {error}")
        return name, []


# Job results depend on the resume, not on the job description. Keep the
# result for a short time, so a new JD for the same resume does not pay for
# another OpenRouter call or use more Groq quota.
_JOB_CACHE = {}
_JOB_CACHE_LOCK = threading.Lock()


def _job_cache_key(resume_text: str, roles, top_n: int):
    digest = hashlib.sha256(
        (resume_text or "").encode("utf-8", errors="ignore")
    ).hexdigest()
    return digest, tuple(roles or []), top_n


def _job_cache_get(key):
    try:
        minutes = float(os.getenv("JOB_CACHE_MINUTES", "15"))
    except ValueError:
        minutes = 15.0
    if minutes <= 0:
        return None

    with _JOB_CACHE_LOCK:
        item = _JOB_CACHE.get(key)
        if not item:
            return None
        saved_at, jobs = item
        if time.time() - saved_at > minutes * 60:
            _JOB_CACHE.pop(key, None)
            return None
        return [dict(job) for job in jobs]


def _job_cache_set(key, jobs):
    try:
        minutes = float(os.getenv("JOB_CACHE_MINUTES", "15"))
    except ValueError:
        minutes = 15.0
    if minutes <= 0 or not jobs:
        return

    with _JOB_CACHE_LOCK:
        _JOB_CACHE[key] = (time.time(), [dict(job) for job in jobs])
        # Keep the cache small in a long-running server.
        if len(_JOB_CACHE) > 50:
            oldest = min(_JOB_CACHE, key=lambda k: _JOB_CACHE[k][0])
            _JOB_CACHE.pop(oldest, None)


def _run_sources(sources, timeout: float):
    """Run sources together and return the jobs that finish in time."""
    if not sources:
        return []

    pool = ThreadPoolExecutor(max_workers=len(sources))
    futures = {
        pool.submit(_safe_source, name, fetch): name for name, fetch in sources
    }

    # Do not wait forever for one slow source. Use the jobs that arrived
    # in time and skip the rest.
    done, pending = wait(futures, timeout=max(1.0, timeout))

    jobs = []
    for future in done:
        try:
            name, found = future.result()
        except Exception as error:
            print(f"❌ source error: {error}")
            continue
        print(f"✅ {name} returned {len(found)} jobs")
        jobs.extend(found)

    for future in pending:
        future.cancel()
        print(
            f"⏭️ {futures[future]} did not finish in {timeout:g}s, skipped"
        )

    pool.shutdown(wait=False, cancel_futures=True)
    return jobs


def collect_and_rank_jobs(resume_text: str, roles=None):
    """Ask job sources, then rank what comes back.

    Stage 1: Adzuna, free web search, OpenRouter and Gemini grounded.
    Stage 2: Groq runs only when stage 1 gives few jobs. Groq has a small
    daily token quota, so this saves it for the times it is needed.
    """
    limit = int(os.getenv("JOB_SEARCH_LIMIT", "10"))
    top_n = int(os.getenv("JOB_RESULT_LIMIT", "10"))

    # Use the roles read from the resume. Gemini roles are job titles, so
    # job board searches and the title check get better words.
    if not roles:
        profile = _resume_profile(resume_text)
        roles = profile.get("roles") or []
    if not roles:
        from search_queries import search_words
        roles = search_words(resume_text, limit=3)

    cache_key = _job_cache_key(resume_text, roles, top_n)
    cached = _job_cache_get(cache_key)
    if cached is not None:
        print(f"♻️ Cached job results: {len(cached)} jobs")
        return cached

    print(f"🔎 Job search words: {roles}")

    budget = max(10.0, float(os.getenv("JOB_SEARCH_TIMEOUT_SECONDS", "60")))
    deadline = time.monotonic() + budget

    primary_sources = [
        ("Adzuna", lambda: search_adzuna_jobs(resume_text, queries=roles)),
        ("Free web search", lambda: search_jobs_web_free(resume_text, limit=limit, roles=roles)),
        ("OpenRouter web", lambda: search_jobs_with_openrouter(resume_text, limit=limit)),
        ("Gemini grounded", lambda: search_jobs_with_gemini(resume_text, limit=limit)),
    ]

    all_jobs = _run_sources(
        primary_sources,
        timeout=min(budget, float(os.getenv("PRIMARY_SEARCH_TIMEOUT_SECONDS", "30"))),
    )

    # Groq has a free daily quota. Use it when the other sources found few
    # jobs, or when the user asks for it.
    min_jobs = int(os.getenv("GROQ_MIN_JOBS", str(limit * 3)))
    always_groq = os.getenv("GROQ_ALWAYS_SEARCH", "0") == "1"
    remaining = deadline - time.monotonic()

    if (always_groq or len(all_jobs) < min_jobs) and remaining > 4:
        print(f"🔎 Groq web starts (stage 1 found {len(all_jobs)} jobs)")
        all_jobs.extend(
            _run_sources(
                [("Groq web", lambda: search_jobs_with_groq(resume_text, limit=limit))],
                timeout=remaining,
            )
        )
    else:
        print(
            f"⏭️ Groq web skipped: stage 1 found {len(all_jobs)} jobs "
            f"(quota saved). Set GROQ_ALWAYS_SEARCH=1 to always call it."
        )

    # Key-free feeds are a fallback only. They carry few India roles.
    if len(all_jobs) < 5:
        name, jobs = _safe_source(
            "Free feeds",
            lambda: search_free_job_feeds(resume_text, limit=int(os.getenv("FREE_FEED_LIMIT", "30"))),
        )
        all_jobs.extend(jobs)

    # Remove duplicates by title + company.
    unique_jobs = []
    seen_jobs = set()

    for job in all_jobs:
        if not (job.get("applyUrl") or job.get("url") or job.get("redirect_url")):
            continue

        key = _job_key(job)
        if not key[0] or key in seen_jobs:
            continue

        seen_jobs.add(key)
        unique_jobs.append(job)

    print(f"🧮 {len(unique_jobs)} unique jobs after de-duplication")

    # Same checks for every source: drop job list pages, old posts and jobs
    # that ask for much more experience than the resume shows.
    unique_jobs = filter_job_list(unique_jobs, resume_text)
    print(f"🧮 {len(unique_jobs)} jobs after date, level and list-page checks")

    # When every checked job is gone, try the key-free feeds as a last resort.
    if not unique_jobs:
        name, jobs = _safe_source(
            "Free feeds",
            lambda: search_free_job_feeds(
                resume_text, limit=int(os.getenv("FREE_FEED_LIMIT", "30"))
            ),
        )
        unique_jobs = filter_job_list(jobs, resume_text)

    if not unique_jobs:
        print("⚠️ No jobs found from any source")
        return []

    print("🧠 Ranking jobs...")
    start = time.perf_counter()

    ranked_jobs = rank_jobs(resume_text, unique_jobs, role_terms=roles)

    print(f"⏱️ Job ranking took {time.perf_counter() - start:.2f} seconds")

    ranked_jobs = ranked_jobs[:top_n]

    print(f"🏆 Ranked {len(ranked_jobs)} jobs (showing top {top_n})")

    _job_cache_set(cache_key, ranked_jobs)
    return ranked_jobs


# ==================================================
# ANALYZE RESUME
# ==================================================

@app.post("/analyze")
def analyze_resume(
    resume: UploadFile = File(...),
    jd: str = Form(...),
):
    log_memory(
        "analyze_start",
        resume=resume.filename,
    )
    request_start = time.perf_counter()
    print("⏱️ ANALYZE REQUEST START")
    print("\n🚀 Starting resume analysis...")
    print(f"📄 Resume file: {resume.filename}")
    print(f"📝 JD provided: {len(jd)} chars")
    print(f"🔍 Resume content-type: {resume.content_type}")
    print(f"🔍 JD first 200 chars: {jd[:200]}")

    temp_path = f"temp_{uuid.uuid4()}.pdf"

    with open(temp_path, "wb") as f:
        shutil.copyfileobj(resume.file, f)

    try:

        # ==================================================
        # 1. EXTRACT RESUME TEXT
        # ==================================================

        print("📥 Extracting text from PDF...")

        step_start = time.perf_counter()
        resume_text = extract_text_from_pdf(temp_path)
        print(f"⏱️ PDF extraction took {time.perf_counter() - step_start:.2f} seconds")

        print(f"✅ Extracted {len(resume_text)} characters from resume")

        print(
            f"🪪 Resume text preview: {resume_text[:500]}"
        )

        if len(resume_text) < 50:
            print(
                "❌ Resume text extraction failed: "
                "too little text extracted"
            )

            return JSONResponse(
                status_code=422,
                content={
                    "success": False,
                    "error": "Could not read text from this PDF. Upload a text-based PDF, not a scan.",
                    "extractedTextLength": len(resume_text),
                    "extractedSkills": [],
                    "jdKeywords": [],
                    "matchedSkills": [],
                },
            )


        # ==================================================
        # 2. EXTRACT SKILLS AND KEYWORDS
        # ==================================================

        try:

            resume_skills = extract_skills_with_fallback(
                resume_text
            )

            jd_skills = extract_skills_with_fallback(
                jd
            )

        except Exception:

            resume_skills = extract_skills(
                resume_text
            )

            jd_skills = extract_skills(
                jd
            )


        print(
            f"✅ Resume skills: {resume_skills}"
        )

        print(
            f"✅ JD skills: {jd_skills}"
        )


        resume_keywords = extract_keywords(
            resume_text
        )

        jd_keywords = extract_keywords(
            jd
        )


        print(
            f"🔑 Resume keywords: {resume_keywords}"
        )

        print(
            f"🔑 JD keywords: {jd_keywords}"
        )


        # ==================================================
        # 3. CALCULATE FIT SCORE
        # ==================================================

        print("🔍 Calculating match score...")
        step_start = time.perf_counter()


        result = calculate_score(
            resume_text,
            jd
        )
        print(
            f"⏱️ Resume/JD scoring took "
            f"{time.perf_counter() - step_start:.2f} seconds"
        )


        # ==================================================
        # 4. START THE SLOW WORK AT THE SAME TIME
        # ==================================================

        # Job search, the LLM explanation and the RAG explanation each wait
        # on the network. Running them together makes the answer much faster.

        print("🚀 Starting job search, LLM and RAG in parallel...")

        pool = ThreadPoolExecutor(max_workers=3)

        # Search words come from this resume, so they are shown in the answer.
        # Gemini reads the resume once and gives real job titles for the
        # board searches. Local words are used when Gemini is not available.
        from search_queries import search_words

        profile = _resume_profile(resume_text)
        search_terms = profile.get("roles") or search_words(resume_text, limit=3)
        result["search_words"] = search_terms

        jobs_future = pool.submit(collect_and_rank_jobs, resume_text, search_terms)
        llm_future = pool.submit(generate_llm_explanation, resume_text, jd, result)
        rag_future = pool.submit(generate_rag_explanation, resume_text, jd, 3)


        # ==================================================
        # 6. MATCHED SKILLS / KEYWORDS
        # ==================================================

        matched_skills = (
            result.get("matchedSkills")
            or result.get("matched_skills")
            or []
        )

        extracted_keywords = (
            result.get("keywords")
            or []
        )


        print(
            f"🎯 Matched skills from score pipeline: "
            f"{matched_skills}"
        )

        print(
            f"📚 Keywords from score pipeline: "
            f"{extracted_keywords}"
        )


        # ==================================================
        # 7. ATTACH EXTRACTED FIELDS
        # ==================================================

        result["extractedTextLength"] = len(
            resume_text
        )

        result["extracted_text"] = (
            resume_text[:2000] + "..."
            if len(resume_text) > 2000
            else resume_text
        )

        result["jd_text"] = (
            jd[:2000] + "..."
            if len(jd) > 2000
            else jd
        )

        result["extracted_skills"] = {
            "resume": resume_skills,
            "jd": jd_skills,
        }

        result["extractedSkills"] = resume_skills

        result["jdKeywords"] = jd_keywords

        result["matchedSkills"] = matched_skills


        # ==================================================
        # 8. RADAR DATA
        # ==================================================

        if not result.get("radarData"):

            result["radarData"] = [
                {
                    "subject": "Skills",
                    "A": result.get(
                        "skillsScore",
                        0
                    ),
                },
                {
                    "subject": "Experience",
                    "A": result.get(
                        "experienceScore",
                        0
                    ),
                },
                {
                    "subject": "Education",
                    "A": result.get(
                        "educationScore",
                        0
                    ),
                },
                {
                    "subject": "Keywords",
                    "A": min(
                        len(extracted_keywords) * 8,
                        100,
                    ),
                },
                {
                    "subject": "ATS",
                    "A": result.get(
                        "score",
                        0
                    ),
                },
            ]


       
        # ==================================================
        # 9. COLLECT JOB SEARCH, LLM AND RAG
        # ==================================================

        # collect_and_rank_jobs stops waiting for sources at this limit.
        # Give it a small margin to rank what came back.
        job_timeout = float(os.getenv("JOB_SEARCH_TIMEOUT_SECONDS", "60")) + 10

        try:
            ranked_jobs = jobs_future.result(timeout=job_timeout)

            print(
                f"⏱️ Job search pipeline finished after "
                f"{time.perf_counter() - request_start:.2f} seconds"
            )

        except (FutureTimeoutError, TimeoutError):
            print(
                f"⚠️ Job search is still running after {job_timeout:g}s. "
                "Return the score without jobs."
            )
            ranked_jobs = []

        except Exception as job_error:
            print(f"❌ Job recommendation error: {job_error}")

            import traceback
            traceback.print_exc()

            ranked_jobs = []

        # ==================================================
        # 10. LLM EXPLANATION
        # ==================================================

        # A slow model must not hold the whole answer back.
        llm_timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "18"))

        try:
            result["llm_explanation"] = llm_future.result(timeout=llm_timeout)
            print("✅ LLM explanation generated")

        except Exception as llm_error:
            print(f"⚠️ LLM explanation skipped: {llm_error}")
            result["llm_explanation"] = {
                "why_fit": [],
                "strengths": [],
                "missing_skills": result.get("missingSkills") or [],
                "resume_improvements": result.get("suggestions") or [],
                "job_recommendations": [],
                "overall_explanation": "The AI explanation was not available.",
            }

        # ==================================================
        # 11. RAG EXPLANATION
        # ==================================================

        rag_timeout = float(os.getenv("RAG_TIMEOUT_SECONDS", "10"))

        try:
            result["rag_explanation"] = rag_future.result(timeout=rag_timeout)

        except Exception as rag_error:
            print(f"⚠️ RAG explanation skipped: {rag_error}")
            result["rag_explanation"] = {
                "retrieved_jobs": [],
                "context_summary": "",
                "recommendations": [],
            }

        pool.shutdown(wait=False)

        # ==================================================
        # 11b. ATTACH JOBS TO RESULT
        # ==================================================

        result["jobs"] = ranked_jobs

        # ==================================================
        # 12. FINAL LOGS
        # ==================================================

        print(
            f"✅ Analysis complete: "
            f"Score={result.get('score')}, "
            f"Matched="
            f"{len(result.get('matchedSkills') or [])}"
        )

        print(
            f"📊 Final skills score: "
            f"{result.get('skillsScore')}"
        )

        print(
            f"📊 Final experience score: "
            f"{result.get('experienceScore')}"
        )

        print(
            f"📊 Final education score: "
            f"{result.get('educationScore')}"
        )

        print(
            f"📊 Final radarData: "
            f"{result.get('radarData')}"
        )

        print(
            f"🎯 Final job count: "
            f"{len(ranked_jobs)}"
        )

        print(
            "📤 Final response payload:",
            json.dumps(result)[:3000],
        )


        
        # ==================================================
        # 13. RETURN ANALYSIS
        # ==================================================

        print(
            f"⏱️ TOTAL ANALYZE TIME: "
            f"{time.perf_counter() - request_start:.2f} seconds"
        )

        return {
            "success": True,
            "data": result,
        }



    except Exception as e:

        print(
            f"❌ Analysis error: {str(e)}"
        )

        import traceback

        traceback.print_exc()

        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": f"Analysis failed: {str(e)}",
            },
        )


    finally:

        if os.path.exists(temp_path):

            os.remove(temp_path)

            print(
                "🧹 Cleaned up temp file"
            )


# ==================================================
# RANK JOBS ENDPOINT
# ==================================================

@app.post("/rank-jobs")
def rank_resume_jobs(
    resume: UploadFile = File(...),
    jobs: str = Form(...),
):

    log_memory(
        "rank_jobs_start",
        resume=resume.filename,
    )
    print(
        "\n🚀 Starting job ranking..."
    )

    temp_path = f"temp_{uuid.uuid4()}.pdf"

    with open(temp_path, "wb") as f:

        shutil.copyfileobj(
            resume.file,
            f
        )

    try:

        # ==================================================
        # 1. EXTRACT RESUME TEXT
        # ==================================================

        print(
            "📥 Extracting resume text..."
        )

        resume_text = extract_text_from_pdf(
            temp_path
        )

        if len(resume_text) < 50:

            return {
                "success": False,
                "error": "Resume text extraction failed",
            }


        print(
            f"✅ Resume extracted: "
            f"{len(resume_text)} characters"
        )


        # ==================================================
        # 2. PARSE JOB JSON
        # ==================================================

        try:

            jobs_data = json.loads(
                jobs
            )

        except json.JSONDecodeError:

            return {
                "success": False,
                "error": "Invalid jobs JSON format",
            }


        if not isinstance(
            jobs_data,
            list
        ):

            return {
                "success": False,
                "error": "Jobs must be a list",
            }


        print(
            f"📋 Jobs received: "
            f"{len(jobs_data)}"
        )


        # ==================================================
        # 3. RANK JOBS
        # ==================================================

        print(
            "🧠 Calculating job rankings..."
        )

        from search_queries import build_search_queries

        profile = _resume_profile(resume_text)
        ranked_jobs = rank_jobs(
            resume_text,
            jobs_data,
            role_terms=profile.get("roles") or build_search_queries(resume_text, limit=3),
        )


        print(
            f"🏆 Ranking complete: "
            f"{len(ranked_jobs)} jobs ranked"
        )


        # ==================================================
        # 4. RETURN
        # ==================================================

        return {
            "success": True,
            "total_jobs": len(ranked_jobs),
            "ranked_jobs": ranked_jobs,
        }


    except Exception as e:

        print(
            f"❌ Job ranking error: "
            f"{str(e)}"
        )

        import traceback

        traceback.print_exc()

        return {
            "success": False,
            "error": f"Job ranking failed: {str(e)}",
        }


    finally:

        if os.path.exists(temp_path):

            os.remove(temp_path)

            print(
                "🧹 Cleaned up temp file"
            )


# ==================================================
# PARSE RESUME
# ==================================================

@app.post("/parse")
def parse_resume(
    resume: UploadFile = File(...)
):

    print(
        f"\n📄 Parsing resume: "
        f"{resume.filename}"
    )

    temp_path = f"temp_{uuid.uuid4()}.pdf"

    with open(temp_path, "wb") as f:

        shutil.copyfileobj(
            resume.file,
            f
        )

    try:

        print(
            "📥 Extracting text..."
        )

        text = extract_text_from_pdf(
            temp_path
        )

        skills = extract_skills(
            text
        )


        print(
            f"✅ Extracted "
            f"{len(text)} chars, "
            f"found {len(skills)} skills"
        )


        return {
            "success": True,
            "skills": skills,
            "text_length": len(text),
        }


    except Exception as e:

        print(
            f"❌ Parse error: "
            f"{str(e)}"
        )

        return {
            "success": False,
            "error": str(e),
        }


    finally:

        if os.path.exists(temp_path):

            os.remove(temp_path)