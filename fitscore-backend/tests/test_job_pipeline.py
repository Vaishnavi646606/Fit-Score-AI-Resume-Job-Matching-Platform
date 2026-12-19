"""Tests for the job search helpers and filters.

Run from fitscore-backend:
    python -m unittest discover -s tests -v

These tests do not use the network. The browser check and the model calls
are off or replaced with fixed text.
"""

import os
import sys
import unittest
from datetime import date, timedelta
from unittest.mock import patch

# Turn off network and model calls before the app modules read the .env file.
# Values already in the environment win over the .env file.
os.environ["GEMINI_API_KEY"] = ""
os.environ["PLAYWRIGHT_CHECK"] = "0"
os.environ["CANDIDATE_EXPERIENCE_YEARS"] = "0"
os.environ["JOB_MAX_AGE_DAYS"] = "7"

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import groq_job_search as groq  # noqa: E402
import openrouter_job_search as openrouter  # noqa: E402
from openrouter_job_search import _normalize as normalize_openrouter  # noqa: E402


class TestAgeParsing(unittest.TestCase):
    def test_relative_dates(self):
        self.assertEqual(groq._parse_age_days("today"), 0)
        self.assertEqual(groq._parse_age_days("yesterday"), 1)
        self.assertEqual(groq._parse_age_days("Posted 2 days ago"), 2)
        self.assertEqual(groq._parse_age_days("Posted 3 weeks ago"), 21)
        self.assertEqual(groq._parse_age_days("30+ days ago"), 30)
        self.assertEqual(groq._parse_age_days("Posted 2 months ago"), 60)

    def test_iso_date(self):
        old = (date.today() - timedelta(days=10)).isoformat()
        self.assertEqual(groq._parse_age_days(old + "T10:00:00Z"), 10)

    def test_empty_and_bad(self):
        self.assertIsNone(groq._parse_age_days(""))
        self.assertIsNone(groq._parse_age_days("not a date"))


class TestNaukriDate(unittest.TestCase):
    def test_date_comes_from_job_id(self):
        posted = date.today() - timedelta(days=3)
        url = (
            "https://www.naukri.com/job-listings-security-analyst-2-to-4-years-"
            f"{posted.day:02d}{posted.month:02d}{posted.year % 100:02d}506094"
        )
        age, iso = groq._naukri_posted(url)
        self.assertEqual(iso, posted.isoformat())
        self.assertEqual(age, 3)

    def test_non_naukri_url(self):
        self.assertIsNone(groq._naukri_posted("https://example.com/job/123"))


class TestRequiredYears(unittest.TestCase):
    def test_ranges_and_plus(self):
        self.assertEqual(groq._required_years({"description": "2-5 years"}), 2)
        self.assertEqual(groq._required_years({"description": "2 to 6 yrs"}), 2)
        self.assertEqual(groq._required_years({"description": "3+ years"}), 3)
        self.assertEqual(groq._required_years({"description": "Fresher"}), 0)

    def test_url_experience(self):
        job = {"applyUrl": "https://www.naukri.com/job-listings-x-2-to-6-years-123456"}
        self.assertEqual(groq._required_years(job), 2)

    def test_no_experience_stated(self):
        self.assertIsNone(groq._required_years({"title": "Security Analyst"}))

    def test_candidate_limit(self):
        job = {"description": "2 years of experience required"}
        self.assertTrue(groq._experience_too_high(job, 0)[0])
        self.assertTrue(groq._experience_too_high(job, 1)[0])
        self.assertFalse(groq._experience_too_high(job, 1.5)[0])
        self.assertFalse(groq._experience_too_high(job, 4)[0])


class TestSeniorTitle(unittest.TestCase):
    def test_senior_titles(self):
        for title in (
            "Senior Software Engineer",
            "Sr. Analyst",
            "Lead Application Security Specialist",
            "Principal Engineer",
            "Engineering Manager",
            "Security Architect",
            "Staff Developer",
        ):
            self.assertTrue(groq._senior_title(title), title)

    def test_not_senior_titles(self):
        for title in (
            "Software Engineer",
            "Junior Developer",
            "Lead Generation Executive",
            "Security Analyst I",
            "Cyber Security Intern",
        ):
            self.assertFalse(groq._senior_title(title), title)


class TestSearchPage(unittest.TestCase):
    def test_list_pages(self):
        self.assertTrue(
            groq._is_search_page(
                "https://www.tryzipply.com/jobs/security-engineer/india",
                "27 Security Engineer Jobs in India (December 2026) | Zipply",
            )
        )
        self.assertTrue(
            groq._is_search_page(
                "https://www.linkedin.com/jobs/search/?keywords=security",
                "Security jobs",
            )
        )
        self.assertTrue(
            groq._is_search_page("https://example.com/security-jobs", "Security Jobs")
        )
        self.assertTrue(
            groq._is_search_page(
                "https://www.hirist.tech/",
                "Find Your Dream Tech Job at hirist.tech - India's #1 IT Job",
            )
        )

    def test_single_job(self):
        self.assertFalse(
            groq._is_search_page(
                "https://www.naukri.com/job-listings-security-analyst-181226506094",
                "Security Analyst",
            )
        )
        self.assertFalse(
            groq._is_search_page(
                "https://careers.example.com/jobs/security-analyst",
                "Security Analyst - Example",
            )
        )


class TestCompanyFromTitle(unittest.TestCase):
    def test_at_and_at_sign(self):
        self.assertEqual(
            groq._company_from_title("Senior Pentest Engineer at Carrier"), "Carrier"
        )
        self.assertEqual(
            groq._company_from_title("Security Engineer @ChargePoint"), "ChargePoint"
        )
        self.assertEqual(
            groq._company_from_title("Palo Alto Networks"), ""
        )

    def test_pipe(self):
        self.assertEqual(
            groq._company_from_title("Junior Penetration Tester | NullStrike Security"),
            "NullStrike Security",
        )


class TestExtractJson(unittest.TestCase):
    def test_plain_and_fenced(self):
        raw = '[{"title": "A", "company": "B", "url": "https://x.com/1"}]'
        self.assertEqual(len(groq._extract_json(raw)), 1)
        fenced = "```json\n" + raw + "\n```"
        self.assertEqual(len(groq._extract_json(fenced)), 1)

    def test_prose_around_array(self):
        text = 'Here are jobs: [{"title": "A"}] hope this helps'
        self.assertEqual(groq._extract_json(text), [{"title": "A"}])

    def test_bad_json(self):
        self.assertEqual(groq._extract_json("no json here"), [])
        self.assertEqual(groq._extract_json("[broken"), [])


class TestNormalize(unittest.TestCase):
    def test_groq_normalize_fills_company_and_drops_list_page(self):
        raw = [
            {
                "title": "Security Analyst at Acme",
                "url": "https://careers.acme.com/jobs/security-analyst",
                "posted": "2 days ago",
                "experience": "0-1 years",
                "description": "Test the apps.",
            },
            {
                "title": "1000 Security Jobs in India",
                "url": "https://example.com/security-jobs",
            },
        ]
        jobs = groq._normalize(raw, limit=10)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "Acme")
        self.assertEqual(jobs[0]["posted"], "2 days ago")
        self.assertEqual(jobs[0]["experience"], "0-1 years")

    def test_openrouter_normalize_keeps_fields(self):
        raw = [
            {
                "title": "Penetration Tester at Beta",
                "url": "https://beta.example/jobs/pentest",
                "posted": "yesterday",
                "experience": "0-2 years",
                "description": "VAPT work.",
            },
            {
                "title": "27 Security Engineer Jobs in India | Board",
                "url": "https://board.example/jobs/security-engineer/india",
            },
        ]
        jobs = normalize_openrouter(raw, limit=10)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "Beta")
        self.assertEqual(jobs[0]["posted"], "yesterday")


class TestJobStatus(unittest.TestCase):
    def base_job(self, **extra):
        job = {
            "title": "Security Analyst",
            "company": "Acme",
            "applyUrl": "https://careers.acme.com/jobs/security-analyst",
            "description": "Fresher welcome. Test web apps.",
        }
        job.update(extra)
        return job

    def test_open_recent_job_is_kept(self):
        with patch.object(
            groq, "_fetch_page_text", return_value="Posted 2 days ago Apply Now"
        ):
            keep, reason = groq._job_status(self.base_job(), 7, 0)
        self.assertTrue(keep)
        self.assertEqual(reason, "")

    def test_closed_job_is_dropped(self):
        with patch.object(
            groq,
            "_fetch_page_text",
            return_value="This job is no longer accepting applications",
        ):
            keep, reason = groq._job_status(self.base_job(), 7, 0)
        self.assertFalse(keep)
        self.assertIn("closed", reason)

    def test_old_job_is_dropped(self):
        with patch.object(
            groq, "_fetch_page_text", return_value="Posted 2 months ago Apply Now"
        ):
            keep, reason = groq._job_status(self.base_job(), 7, 0)
        self.assertFalse(keep)
        self.assertIn("old post", reason)

    def test_old_job_with_no_page_uses_date(self):
        job = self.base_job(posted="2024-01-01")
        with patch.object(groq, "_fetch_page_text", return_value=""):
            keep, reason = groq._job_status(job, 7, 0)
        self.assertFalse(keep)
        self.assertIn("old post", reason)

    def test_too_senior_job_is_dropped_for_fresher(self):
        job = self.base_job(description="2-4 years of experience required")
        with patch.object(groq, "_fetch_page_text", return_value="Apply Now"):
            keep, reason = groq._job_status(job, 7, 0)
        self.assertFalse(keep)
        self.assertIn("asks for 2+ years", reason)

    def test_senior_job_is_kept_for_senior(self):
        job = self.base_job(
            title="Senior Security Analyst",
            description="5 years of experience required",
        )
        with patch.object(groq, "_fetch_page_text", return_value="Apply Now"):
            keep, reason = groq._job_status(job, 7, 5)
        self.assertTrue(keep, reason)


class TestFilterJobList(unittest.TestCase):
    def setUp(self):
        groq._PROFILE_CACHE.clear()

    def tearDown(self):
        os.environ["CANDIDATE_EXPERIENCE_YEARS"] = "0"
        groq._PROFILE_CACHE.clear()

    def sample_jobs(self):
        return [
            {
                "title": "Security Analyst",
                "company": "Acme",
                "applyUrl": "https://acme.example/jobs/1",
                "description": "Fresher welcome.",
            },
            {
                "title": "Old Security Analyst",
                "company": "OldCo",
                "applyUrl": "https://old.example/jobs/1",
                "description": "Fresher welcome.",
                "posted": "2020-01-01",
            },
            {
                "title": "100 Security Jobs in India",
                "company": "Board",
                "applyUrl": "https://board.example/jobs/security-in-india",
                "description": "Many jobs.",
            },
            {
                "title": "Senior Security Analyst",
                "company": "BigCo",
                "applyUrl": "https://big.example/jobs/1",
                "description": "Fresher welcome.",
            },
            {
                "title": "Security Engineer",
                "company": "MidCo",
                "applyUrl": "https://mid.example/jobs/1",
                "description": "2-4 years of experience required.",
            },
            {
                "title": "Penetration Tester",
                "company": "SecCo",
                "applyUrl": "https://sec.example/jobs/1",
                "description": "0-1 years. Burp Suite, Nmap.",
            },
        ]

    def test_fresher_filter(self):
        kept = groq.filter_job_list(self.sample_jobs(), "Fresher resume text")
        titles = [job["title"] for job in kept]
        self.assertEqual(titles, ["Security Analyst", "Penetration Tester"])

    def test_senior_filter(self):
        os.environ["CANDIDATE_EXPERIENCE_YEARS"] = "5"
        kept = groq.filter_job_list(self.sample_jobs(), "Senior resume text")
        titles = [job["title"] for job in kept]
        self.assertIn("Senior Security Analyst", titles)
        self.assertIn("Security Engineer", titles)
        self.assertNotIn("100 Security Jobs in India", titles)
        self.assertNotIn("Old Security Analyst", titles)

    def test_foundit_dropped_when_browser_check_off(self):
        jobs = [
            {
                "title": "Security Analyst",
                "company": "FounditCo",
                "applyUrl": "https://www.foundit.in/job/123",
                "description": "Fresher welcome.",
            }
        ]
        self.assertEqual(groq.filter_job_list(jobs, "Fresher resume"), [])


class TestTitleRelevance(unittest.TestCase):
    def test_whole_word_match(self):
        from job_ranker import _title_relevance

        self.assertEqual(_title_relevance("Cybersecurity BD", ["Security Analyst"]), 0)
        self.assertEqual(
            _title_relevance("Application Security Engineer", ["Application Security Engineer"]),
            1,
        )
        self.assertEqual(
            _title_relevance("Cyber Security Analyst", ["Cyber Security Analyst"]),
            1,
        )


class TestJobKey(unittest.TestCase):
    def test_same_job_two_boards(self):
        from main import _job_key

        first = {
            "title": "Associate - Application Security via LLM at TIAA, Pune",
            "company": "TIAA, Pune",
        }
        second = {
            "title": "Associate - Application Security via LLM",
            "company": "TIAA",
        }
        self.assertEqual(_job_key(first), _job_key(second))

    def test_different_companies(self):
        from main import _job_key

        first = {"title": "Security Analyst", "company": "Acme Ltd"}
        second = {"title": "Security Analyst", "company": "Beta Ltd"}
        self.assertNotEqual(_job_key(first), _job_key(second))


class TestApiHealth(unittest.TestCase):
    def test_health(self):
        from fastapi.testclient import TestClient
        from main import app

        client = TestClient(app)
        response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertIn("sources", body)


if __name__ == "__main__":
    unittest.main()
