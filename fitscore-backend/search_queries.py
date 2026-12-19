"""Build job search words from the resume itself.

No fixed role list. The words come from the lines of the resume:

1. Short phrases that contain a job title word (engineer, analyst, ...).
2. The most used technical words in the resume.

The same builder is used for every resume, so a frontend resume and a
security resume get different search words with no code change.
"""

import os
import re
from collections import Counter

# Words that name a job title. This is a small list of title words, not a
# list of roles. The role itself is read from each resume.
TITLE_WORDS = {
    "engineer", "engineering", "developer", "analyst", "consultant",
    "architect", "administrator", "specialist", "manager", "designer",
    "scientist", "tester", "lead", "officer", "executive", "associate",
    "intern", "technician", "programmer", "devops", "sre", "trainee",
    "recruiter", "sourcer", "accountant", "writer", "editor",
}

# Words that carry no job meaning inside a phrase.
NOISE = {
    "with", "and", "the", "for", "from", "using", "experience", "years",
    "year", "strong", "good", "knowledge", "hands", "on", "of", "in", "to",
    "a", "an", "my", "at", "is", "are", "as", "by", "or", "skilled",
    "proficient", "expert", "certified", "professional", "summary",
    "skills", "technical", "education", "certifications", "projects",
    "training", "labs", "profile", "about", "me", "contact", "details",
}

# Skills that are too common to find a fitting job.
WEAK_SKILLS = {
    "git", "github", "gitlab", "jira", "agile", "scrum", "kanban",
    "excel", "ms office", "office", "figma", "webpack", "jest",
    "hiring", "employee", "attendance", "payroll", "onboarding",
}

SECTION_WORDS = {
    "summary", "skills", "technical", "certifications", "education",
    "projects", "training", "labs", "profile", "contact", "experience",
    "languages", "interests", "achievements", "awards", "publications",
}


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip(" .,:;-|/•*")


def _segments(line: str):
    """Split a line into short parts: 'a | b, c' -> ['a', 'b', 'c']."""
    parts = re.split(r'[|•·;,:\"]|\s+/\s+|\s+-\s+|\t', line)
    return [_clean(part) for part in parts if part and part.strip()]


def _title_phrases(text: str):
    """Phrases from the resume that look like a job title."""
    phrases = []
    seen = set()

    for line in (text or "").lower().split("\n"):
        line = _clean(line)
        if not line:
            continue

        # Skip section headers and long paragraphs.
        words = line.split()
        if len(words) > 26:
            line = " ".join(words[:26])

        for part in _segments(line):
            words = [w for w in re.findall(r"[a-z0-9+.#-]+", part)]

            if not (1 <= len(words) <= 6):
                continue
            if not any(word in TITLE_WORDS for word in words):
                continue
            if all(word in SECTION_WORDS for word in words):
                continue

            # Cut the phrase at the first noise word that follows the title.
            kept = []
            for word in words:
                if word in NOISE and kept:
                    break
                if word in NOISE:
                    continue
                kept.append(word)

            if not kept or len(kept) > 5:
                continue
            if all(word in TITLE_WORDS for word in kept):
                # "engineer" alone is too wide to search for.
                if len(kept) == 1:
                    continue

            phrase = " ".join(kept)

            if phrase not in seen:
                seen.add(phrase)
                phrases.append(phrase)

    return phrases


def _skill_words(text: str, limit: int = 6):
    """Most used technical words in the resume, in order of first use."""
    try:
        from parser import SKILLS_DB
    except Exception:
        return []

    low = (text or "").lower()
    found = []

    for skill in SKILLS_DB:
        if len(skill) < 3:
            continue

        match = re.search(r"(?:^|[^a-z0-9])" + re.escape(skill) + r"(?:$|[^a-z0-9])", low)
        if match:
            found.append((match.start(), -len(skill), skill))

    # Longer names first at the same spot, so "javascript" wins over "java".
    found.sort()

    words = []
    for _, _, skill in found:
        if any(skill in known and len(skill) < len(known) for known in words):
            continue
        if skill not in words:
            words.append(skill)
        if len(words) >= limit:
            break

    return words


def build_search_queries(resume_text: str, limit: int = 3):
    """Job board search words for this resume. No fixed roles."""
    queries = []

    # 1. Job title phrases found in the resume.
    for phrase in _title_phrases(resume_text):
        # "associate frontend developer" adds nothing after
        # "frontend developer" was already taken.
        if any(phrase in taken or taken in phrase for taken in queries):
            continue

        queries.append(phrase)
        if len(queries) >= limit:
            return queries

    # 2. If the resume has no clear title line, use its main skills.
    if len(queries) < limit:
        words = [word for word in _skill_words(resume_text, limit=8) if word not in WEAK_SKILLS]

        for word in words:
            if word not in queries:
                queries.append(word)
            if len(queries) >= limit:
                break

    # 3. Last resort: the longest words in the summary.
    # Keeps the search moving, without a fixed role.
    if not queries:
        tokens = re.findall(r"[a-z][a-z+#.]{3,}", (resume_text or "").lower())
        for token, _ in Counter(tokens).most_common(20):
            if token in NOISE or token in TITLE_WORDS:
                continue
            queries.append(token)
            if len(queries) >= limit:
                break

    return queries


def search_words(resume_text: str, limit: int = 3):
    """Search words for every source. A model is used only when asked."""
    if os.getenv("LLM_SEARCH_WORDS", "0") == "1":
        try:
            from gemini_job_search import build_search_queries as llm_queries

            words = llm_queries(resume_text, limit=limit)
            if words:
                return words
        except Exception as error:
            print(f"⚠️ Model search words skipped: {error}")

    return build_search_queries(resume_text, limit=limit)
