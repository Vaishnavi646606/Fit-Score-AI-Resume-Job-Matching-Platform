import pdfplumber
import re


def get_nlp():
    """spaCy disabled to save RAM on the free tier; regex fallback is used."""
    return None

# Comprehensive skills database
SKILLS_DB = [
    # Programming Languages
    "python", "javascript", "typescript", "java", "c++", "c#",
    "php", "ruby", "swift", "kotlin", "golang", "rust", "scala",
    "perl", "groovy", "shell", "bash",
    
    # Frontend
    "react", "vue", "angular", "html", "css", "tailwind",
    "bootstrap", "next.js", "redux", "svelte", "flutter", "react native",
    
    # Backend
    "node.js", "express", "fastapi", "django", "flask",
    "spring boot", "laravel", "asp.net", "grpc", "graphql", "rest api",
    
    # Database
    "mongodb", "mysql", "postgresql", "redis", "firebase", "cassandra",
    "dynamodb", "elasticsearch", "oracle", "sqlserver", "mariadb",
    
    # DevOps / Cloud
    "docker", "kubernetes", "aws", "azure", "gcp", "heroku",
    "linux", "ubuntu", "nginx", "apache", "git", "github", "gitlab",
    "ci/cd", "jenkins", "gitlab ci", "github actions", "travis ci",
    
    # AI/ML
    "machine learning", "deep learning", "nlp", "tensorflow",
    "pytorch", "scikit-learn", "pandas", "numpy", "keras", "spacy",
    
    # Security / VAPT
    "cyber security", "cybersecurity", "information security",
    "application security", "network security", "cloud security",
    "web application security", "mobile security", "api security",
    "penetration testing", "pentest", "vapt", "vulnerability assessment",
    "vulnerability management", "security testing", "security analyst",
    "soc analyst", "red team", "blue team", "purple team", "devsecops",
    "burp suite", "burp", "nmap", "metasploit", "wireshark", "kali linux",
    "kali", "owasp top 10", "owasp", "sql injection", "xss", "csrf",
    "ssrf", "xxe", "jwt", "authentication flaws", "business logic flaws",
    "siem", "splunk", "qradar", "sentinel", "ids", "ips", "waf",
    "firewall", "endpoint security", "incident response", "threat hunting",
    "threat intelligence", "threat modeling", "malware analysis", "forensics",
    "risk assessment", "risk management", "compliance", "iso 27001",
    "soc 2", "pci dss", "gdpr", "hipaa", "security audit",
    "nessus", "qualys", "nexpose", "appscan", "checkmarx", "veracode",
    "fortify", "sonarqube", "semgrep", "trivy", "metasploit framework",
    "tcp/ip", "subnetting", "packet analysis", "password attacks",
    "social engineering", "zero trust", "vpc", "security groups",
    "terraform", "ansible", "helm", "prometheus", "grafana",
    "ceh", "oscp", "cissp", "comptia security+", "security+",
    "tryhackme", "hack the box", "portswigger", "bug bounty",

    # Other
    "agile", "scrum", "kanban", "jira", "figma", "sketch", "xd",
    "soap", "xml", "json", "yaml", "toml", "html5", "es6", "es7",
    "microservices", "serverless", "lambda", "api gateway",
    "websocket", "realtime", "socket.io", "mqtt"
]

def extract_text_from_pdf(file_path: str) -> str:
    """Extract all text from PDF"""
    text = ""
    try:
        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    text += page_text + "\n"
    except Exception as e:
        print(f"❌ PDF extraction error: {str(e)}")
        return ""
    
    return text.lower()

def extract_skills(text: str) -> list:
    """Extract skills from text using keyword matching"""
    text_lower = text.lower()
    found_skills = []
    
    for skill in SKILLS_DB:
        # Use word boundaries to avoid partial matches
        if re.search(r'\b' + re.escape(skill) + r'\b', text_lower):
            found_skills.append(skill)
    
    return list(set(found_skills))  # Remove duplicates
def extract_skills_with_fallback(text: str) -> list:
    """
    Extract skills using primary matching + fallback matching.
    Both results are combined so valid skills are not missed.
    """

    text_lower = text.lower()

    # Primary extraction
    primary_skills = set(extract_skills(text))

    # Fallback extraction
    tokens = re.findall(
        r"[a-zA-Z0-9\+\#\.]+",
        text_lower
    )
    token_set = set(tokens)

    fallback_skills = set()

    for skill in SKILLS_DB:
        skill_lower = skill.lower()
        skill_simple = re.sub(
            r"[^a-z0-9]",
            "",
            skill_lower
        )

        if (
            skill_lower in text_lower
            or skill_simple in token_set
        ):
            fallback_skills.add(skill)

    # Combine primary + fallback results
    all_skills = primary_skills | fallback_skills

    return sorted(all_skills)

def extract_keywords(text: str) -> list:
    """Extract important keywords using spaCy, with regex fallback."""
    keywords = set()
    nlp = get_nlp()  

    if nlp is not None:
        try:
            doc = nlp(text[:2000])  # Limit to first 2000 chars for performance
            for ent in doc.ents:
                if ent.label_ in ["PERSON", "ORG", "GPE"]:
                    keywords.add(ent.text.lower())

            for chunk in doc.noun_chunks:
                chunk_text = chunk.text.lower().strip()
                if 1 <= len(chunk_text.split()) <= 3:
                    keywords.add(chunk_text)
        except Exception as exc:
            print(f"⚠️ spaCy keyword extraction failed, falling back to regex: {exc}")

    if not keywords:
        # Regex fallback for noisy PDFs or missing spaCy model
        text_lower = text.lower()
        tokens = re.findall(r"\b[a-z][a-z0-9\+\#\-\.]{2,}\b", text_lower)
        stop_words = {
            "the", "and", "with", "for", "from", "that", "this", "have", "has", "are",
            "was", "were", "will", "your", "you", "our", "job", "role", "skills",
            "experience", "responsibilities", "required", "preferred", "resume", "cv",
            "team", "work", "working", "using", "used", "years", "year"
        }
        for token in tokens:
            if token not in stop_words:
                keywords.add(token)

    return list(keywords)[:10]  # Top 10 keywords

def extract_experience_years(text: str) -> int:
    """Extract years of experience from text"""
    patterns = [
        r'(\d+)\s*\+?\s*years?\s+(?:of\s+)?(?:professional\s+)?experience',
        r'(?:total|overall)\s+(?:of\s+)?(\d+)\s*\+?\s*years?',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return int(match.group(1))
    
    return 0