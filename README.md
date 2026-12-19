# FitScore — AI Resume Fit Check and Job Matcher

FitScore checks how well a resume fits a job description. It gives a score out of 100, shows matched and missing skills, writes suggestions, and lists fresh, open jobs that fit the resume.

**Live demo:** https://fit-score-beta.vercel.app/

## Features

- **Resume analysis:** Upload a PDF resume and paste a job description.
- **Fit score:** Score out of 100 from skills, semantic similarity, TF-IDF, experience, and education.
- **Skill gaps:** Matched and missing skills with honest suggestions.
- **Fresh job matches:** Jobs come from Adzuna, free web search, OpenRouter, Gemini, Groq, and free job feeds. Old, closed, and too-senior jobs are dropped.
- **History:** Past analyses are saved in the browser.
- **Login:** Email and password, Google, and GitHub.

## Tech stack

| Part | Tools |
|---|---|
| Frontend | React, Vite, React Router, Recharts, React Dropzone |
| Node API | Node.js, Express, Mongoose, Passport, JWT |
| Python API | FastAPI, Uvicorn, pdfplumber, scikit-learn, NumPy, google-genai |
| Database | MongoDB Atlas |
| Job sources | Adzuna, DuckDuckGo (ddgs), OpenRouter, Gemini, Groq, Remotive, RemoteOK, Arbeitnow, Jobicy, Himalayas, The Muse |
| Browser check | Playwright (Chrome) |

## Project structure

```text
Fit-Score-AI-Resume-Job-Matching-Platform/
├── resume-screener-v2-pkg/   # React + Vite frontend
├── fitscore-api/             # Node.js + Express API
├── fitscore-backend/         # Python + FastAPI analysis API
├── .env.example              # Environment variable template
└── README.md
```

## Requirements

- Node.js 18 or newer and npm
- Python 3.10 or newer
- MongoDB Atlas connection (for login and saved analyses)
- Google Chrome (for the optional foundit browser check)

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/Vaishnavi646606/Fit-Score-AI-Resume-Job-Matching-Platform.git
cd Fit-Score-AI-Resume-Job-Matching-Platform
```

### 2. Create the environment file

All three parts read one `.env` file at the project root.

```bash
cp .env.example .env
```

Fill in the keys you have. The app starts without optional keys and skips the sources that need them.

- Required: `MONGODB_URI`
- For login: `JWT_SECRET`, `SESSION_SECRET` (or `AUTH_SECRET`)
- For job search: `ADZUNA_APP_ID`, `ADZUNA_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`
- Optional paid web search: `OPENROUTER_API_KEY` and `OPENROUTER_WEB_SEARCH=1` (default is `0`)
- For OAuth: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`

Do not commit `.env` or any API keys.

### 3. Start the Python API

```bash
cd fitscore-backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
python dev_server.py
```

The API runs on `http://127.0.0.1:8000` by default. Set `PORT` to change it.

### 4. Start the Node API

```bash
cd fitscore-api
npm install
npm start
```

The API runs on `http://127.0.0.1:5000` by default.

### 5. Start the frontend

```bash
cd resume-screener-v2-pkg
npm install
npm run dev -- --port 5173 --host 127.0.0.1
```

Open `http://127.0.0.1:5173`. Set `VITE_API_URL` in the root `.env` to the API the frontend should call. Use `http://127.0.0.1:8000` for the Python API or `http://127.0.0.1:5000` for the Node API.

## API routes

### Python API (`fitscore-backend`)

| Method | Route | Purpose |
|---|---|---|
| GET | `/health` | Service status and active job sources |
| POST | `/analyze` | Resume PDF + job description text; returns score, skills, explanation, and jobs |
| POST | `/rank-jobs` | Rank a list of jobs for a resume |
| POST | `/parse` | Extract skills and text length from a resume PDF |
| POST | `/auth/register` | Create an account |
| POST | `/auth/login` | Sign in |

### Node API (`fitscore-api`)

| Method | Route | Purpose |
|---|---|---|
| GET | `/health` | Service status |
| POST | `/auth/register` | Create an account |
| POST | `/auth/login` | Sign in |
| GET | `/auth/me` | Current user from a JWT token |
| GET | `/auth/google`, `/auth/github` | OAuth login |
| POST | `/analyze` | Resume analysis with auth, database save, and job ranking |

## File support

- Resume: **PDF only** (`.pdf`, text-based). Scanned PDFs are not supported.
- Upload one file at a time.
- The job description must have at least 50 characters.

## Job search settings

Job search runs in two stages:

1. Adzuna, free web search, OpenRouter (if on), and Gemini grounded search.
2. Groq, only when stage 1 finds fewer than `GROQ_MIN_JOBS` (default 30) jobs, or when `GROQ_ALWAYS_SEARCH=1`.

Key-free feeds run as a fallback when too few jobs are found. Results are cached for `JOB_CACHE_MINUTES` (default 15 minutes) for the same resume.

Filters drop:

- Job list pages
- Posts older than `JOB_MAX_AGE_DAYS` (default 7 days)
- Jobs that need more experience than the candidate has
- Senior titles for candidates with less than 2 years of experience
- Jobs that cannot be verified (for example foundit when the browser check fails)

## Tests and checks

```bash
# Python unit tests
cd fitscore-backend
python -m unittest discover -s tests

# Frontend lint and build
cd resume-screener-v2-pkg
npm run lint
npm run build
```

## Environment variables

See `.env.example` for the full list with comments. Important groups:

- Frontend: `VITE_API_URL`, `FRONTEND_URL`, `BACKEND_URL`
- Database: `MONGODB_URI`
- Auth: `JWT_SECRET`, `SESSION_SECRET`, `AUTH_SECRET`, OAuth keys
- Job boards: `ADZUNA_*`, `JOB_SEARCH_LOCATION`, `JOB_SEARCH_LIMIT`, `JOB_RESULT_LIMIT`, `JOB_MAX_AGE_DAYS`
- AI models: `GEMINI_API_KEY`, `GEMINI_JOB_MODEL`, `OPENROUTER_*`, `GROQ_*`
- Free search: `FREE_WEB_*`, `FREE_FEED_LIMIT`, `LLM_SEARCH_WORDS`
- Timeouts: `JOB_SEARCH_TIMEOUT_SECONDS`, `PRIMARY_SEARCH_TIMEOUT_SECONDS`, `LLM_TIMEOUT_SECONDS`, `RAG_TIMEOUT_SECONDS`
- Browser check: `PLAYWRIGHT_*`

## Deployment notes

- Frontend: deploy `resume-screener-v2-pkg` to Vercel. Set `VITE_API_URL` to the public API URL.
- Node API: deploy `fitscore-api` to a Node host. Set `FRONTEND_URL`, `BACKEND_URL`, `MONGODB_URI`, and OAuth keys.
- Python API: deploy `fitscore-backend` with the Dockerfile or `python dev_server.py`. On a server, set `PLAYWRIGHT_HEADLESS=1` or run under `xvfb` (the Docker image does this).
- Never put keys in the repository. Add them in the host's environment settings.

## License

MIT. See `LICENSE`.
