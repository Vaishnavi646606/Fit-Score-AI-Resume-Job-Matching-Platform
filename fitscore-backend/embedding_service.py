import os
import re
from functools import lru_cache

import numpy as np
from google import genai
from google.genai import types

_client = None

# Word list for the fast, offline word-vector similarity.
_VOCAB = [
    "python", "java", "javascript", "typescript", "sql", "react", "node",
    "django", "flask", "fastapi", "docker", "kubernetes", "terraform",
    "aws", "azure", "gcp", "linux", "git", "jenkins", "ansible", "ci",
    "machine", "learning", "deep", "pytorch", "tensorflow", "nlp", "data",
    "engineer", "analyst", "science", "spark", "airflow", "etl", "pandas",
    "penetration", "testing", "pentest", "vapt", "burp", "nmap", "metasploit",
    "owasp", "vulnerability", "siem", "splunk", "soc", "incident", "response",
    "malware", "forensics", "threat", "firewall", "compliance", "ceh", "oscp",
    "cissp", "red", "blue", "team", "network", "security", "application",
    "cloud", "devsecops", "iso", "27001", "risk", "audit", "web", "api",
    "backend", "frontend", "full", "stack", "developer", "devops", "support",
    "manager", "intern", "senior", "junior", "lead", "remote", "contract",
]
_INDEX = {word: index for index, word in enumerate(_VOCAB)}


def _get_client():
    global _client
    if _client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY is not configured")
        _client = genai.Client(api_key=api_key)
    return _client


@lru_cache(maxsize=64)
def get_embedding(text: str):
    """384-dim normalized embedding. Cached, so the resume is embedded only once per request."""
    result = _get_client().models.embed_content(
        model="gemini-embedding-001",
        contents=text[:6000],
        config=types.EmbedContentConfig(output_dimensionality=384),
    )
    vec = np.array(result.embeddings[0].values, dtype=float)
    return vec / np.linalg.norm(vec)


def calculate_semantic_similarity(resume_text: str, jd_text: str) -> float:
    a = get_embedding(resume_text)
    b = get_embedding(jd_text)
    return round(float(np.dot(a, b)) * 100, 2)


@lru_cache(maxsize=2048)
def _local_vector(text: str):
    """Small word vector, built on this machine, with no network call."""
    words = set(re.findall(r"[a-z][a-z0-9+#./-]{1,}", (text or "").lower()))
    vector = np.zeros(len(_VOCAB), dtype=float)
    for word in words:
        index = _INDEX.get(word)
        if index is not None:
            vector[index] = 1.0
    norm = np.linalg.norm(vector)
    return vector / norm if norm else vector


def calculate_semantic_similarity_local(resume_text: str, jd_text: str) -> float:
    """Word overlap similarity. Fast and offline, so job ranking stays quick."""
    a = _local_vector(resume_text)
    b = _local_vector(jd_text)
    if not a.any() or not b.any():
        return 0.0
    return round(float(np.dot(a, b)) * 100, 2)