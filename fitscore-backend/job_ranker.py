import re

from matcher import calculate_score


def _title_relevance(title: str, role_terms) -> int:
    """0 when the title has no role word, 1 when it does."""
    low = title.lower()

    for term in role_terms or []:
        words = [w for w in re.findall(r"[a-z0-9+.#]+", term.lower()) if len(w) > 3]
        # Match whole words only. "security" must not match "cybersecurity".
        hits = sum(
            1
            for word in words
            if re.search(r"\b" + re.escape(word) + r"\b", low)
        )
        if words and hits >= max(1, len(words) - 1):
            return 1

    return 0


def _title_only_terms(role_terms):
    """Keep the terms that name a role, not a single skill.

    "python" must not lift a "Python Developer" job for a data analyst
    resume, so only real titles are used for the title check.
    """
    try:
        from search_queries import TITLE_WORDS
    except Exception:
        return role_terms

    titled = []

    for term in role_terms or []:
        words = re.findall(r"[a-z0-9+.#]+", term.lower())
        if any(word in TITLE_WORDS for word in words):
            titled.append(term)

    return titled or list(role_terms or [])


def rank_jobs(resume_text: str, jobs: list, use_embeddings: bool = False, verbose: bool = False, role_terms=None) -> list:
    """
    Match one resume against multiple jobs and return jobs ranked by FitScore.

    The scoring stays on this machine by default. One network call per job
    would make a 60 job list too slow to wait for.
    """
    ranked_jobs = []

    for job in jobs:
        title = str(job.get("title") or "").strip()
        company = str(job.get("company") or "").strip()

        job_description = str(job.get("description") or "").strip()

        # Some search results only give a title. Use it, so the job is
        # still scored and shown instead of being dropped.
        if not job_description:
            job_description = f"{title} {company}".strip()

        if not job_description:
            continue

        result = calculate_score(
            resume_text,
            job_description,
            use_embeddings=use_embeddings,
            verbose=verbose,
        )

        apply_url = (
            job.get("applyUrl")
            or job.get("apply_url")
            or job.get("redirect_url")
            or job.get("url")
            or job.get("link")
            or job.get("fallbackUrl")
            or job.get("fallback_url")
        )

        score = result["score"]

        # A role word in the title is the strongest sign that the job fits.
        # A job with no role word in the title loses points, so unrelated
        # jobs do not ride on shared words alone.
        title_terms = _title_only_terms(role_terms)

        if title_terms:
            strong_skill_match = len(result["matched_skills"]) >= 4

            if _title_relevance(title, title_terms):
                score = min(score + 4, 98)
            else:
                # A job with another title stays below jobs that name the
                # role. Shared skills alone are not enough to lift it.
                score = max(0, score - (10 if strong_skill_match else 16))

        # A board search page is useful, but it is not one job post.
        # Push it below real posts, so the list opens with actual openings.
        if title.lower().endswith("(job list)"):
            score = max(0, score - 10)

        # Keep the written reason in line with the score after the
        # title adjustment above.
        why = result["why_this_score"]
        if score != result["score"]:
            parts = why.split(". ", 1)
            tail = parts[1] if len(parts) > 1 else ""
            why = f"Your FitScore is {score}/100. {tail}".strip()

        ranked_jobs.append({
            "job_id": job.get("job_id"),
            "title": title,
            "company": company or "Not stated",
            "location": job.get("location") or "Not stated",
            "source": job.get("source") or "web",
            "applyUrl": apply_url or "",
            "posted": job.get("created") or job.get("posted") or "",
            "score": score,
            "score_breakdown": {
                "skills_match": result["skills_match"],
                "semantic_similarity": result["semantic_similarity"],
                "tfidf_similarity": result["tfidf_similarity"],
                "experience_match": result["experience_match"],
                "education_match": result["education_match"],
            },
            "matched_skills": result["matched_skills"],
            "related_skills": result["related_skills"],
            "missing_skills": result["missing_skills"],
            "why_this_score": why,
        })

    # Highest FitScore first
    ranked_jobs.sort(
        key=lambda job: job["score"],
        reverse=True
    )

    # Add rank
    for index, job in enumerate(ranked_jobs, start=1):
        job["rank"] = index

    return ranked_jobs
