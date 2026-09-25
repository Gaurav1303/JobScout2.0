"""Experience requirements read from posting text, and provider detail fetches."""

from datetime import UTC, datetime

import httpx
import pytest

from jobscout.boards.experience import assess, mentions, requirement_lines
from jobscout.boards.models import ExperienceReq, FetchHints, Job
from jobscout.boards.providers.amazon import AmazonProvider
from jobscout.boards.providers.eightfold import EightfoldProvider
from jobscout.boards.providers.greenhouse import GreenhouseProvider
from jobscout.boards.providers.oracle_hcm import OracleHcmProvider
from jobscout.boards.providers.workday import WorkdayProvider

NOW = datetime.now(UTC)


def job(title="Software Engineer", *, locations=("Pune, India",), description="", source="test", detail_url=""):
    return Job(company="Acme", title=title, url="https://x", source=source, posted_at=NOW,
               locations=locations, description=description, detail_url=detail_url)


def client_with(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


# --------------------------------------------------------------------------- #
# Experience extraction - text from live postings seen on 2026-09-23
# --------------------------------------------------------------------------- #

AMAZON = """Basic qualifications:
- 3+ years of non-internship professional software development experience
- 2+ years of non-internship design or architecture experience
- 1+ years of Object Oriented Design experience
Preferred qualifications:
- 5+ years of full software development life cycle experience"""

MICROSOFT = """Required Qualifications:
Bachelor's Degree in Computer Science AND 2+ years technical engineering experience with coding
OR Master's Degree in Computer Science AND 1+ year(s) technical engineering experience
For Senior: Bachelor's Degree AND 4+ years technical engineering experience
Preferred Qualifications:
Bachelor's Degree AND 6+ years technical engineering experience"""

JPMORGAN = """Required qualifications, capabilities, and skills
Formal training or certification on software engineering concepts and 3+ years applied experience
Preferred qualifications, capabilities, and skills
Familiarity with modern front-end technologies"""


@pytest.mark.parametrize("title,text,label,fits", [
    ("Software Development Engineer II", AMAZON, "3+ yrs", True),        # preferred 5+ ignored
    ("Software Engineer 2 / Senior Software Engineer", MICROSOFT, "2+ yrs", True),  # two levels -> lenient
    ("Software Engineer III", JPMORGAN, "3+ yrs", True),
    ("Lead Software Engineer", "Formal training and 5+ years applied experience", "5+ yrs", False),
    ("Software Engineer", "We are looking for 3-5 years of experience in Java.", "3–5 yrs", True),
    ("Software Engineer", "You have 2 to 4 years of experience building services.", "2–4 yrs", True),
    ("Software Engineer", "Minimum of three years of experience in backend development", "3+ yrs", True),
    ("Software Engineer", "5+ years of experience preferred\n2+ years of experience required", "2+ yrs", True),
    ("Software Engineer", "0-2 years of experience", "0–2 yrs", False),  # fresher role
    ("Sr. Data Engineer", "4-6 yrs of experience in data engineering", "4–6 yrs", False),
    ("Software Engineer", "Serving customers for over 50 years.\n2+ years of experience", "2+ yrs", True),
])
def test_requirement_from_description(title, text, label, fits):
    req = assess(job(title, description=text))
    assert req.basis == "description"
    assert req.label() == label
    assert req.admits(3) is fits


@pytest.mark.parametrize("title,label,fits", [
    ("Senior Software Engineer", "~5+ yrs (title)", False),
    ("Software Engineer I", "~0–2 yrs (title)", False),
    ("Software Engineer II", "~2–6 yrs (title)", True),
    ("SDE 2", "~2–6 yrs (title)", True),
    ("Software Engineer 4 (MTS 4)", "~5+ yrs (title)", False),
    ("Principal Software Engineer", "~10+ yrs (title)", False),
])
def test_requirement_from_title_when_description_is_silent(title, label, fits):
    req = assess(job(title, description="Great team, interesting problems."))
    assert req.basis == "title"
    assert req.label() == label
    assert req.admits(3) is fits


def test_unknown_when_nothing_stated():
    req = assess(job("Software Engineer (Full Stack)", description="Build things."))
    assert req == ExperienceReq()
    assert req.label() == "not stated" and req.admits(3) is None


def test_preferred_section_is_dropped_until_a_required_header():
    lines = requirement_lines("Preferred:\n7+ years\nMinimum qualifications:\n2+ years")
    assert lines == ["Minimum qualifications:", "2+ years"]


def test_implausible_numbers_ignored():
    assert mentions("Join a team with 25+ years of experience") == []


# --------------------------------------------------------------------------- #
# Provider detail fetches - response shapes copied from the live endpoints
# --------------------------------------------------------------------------- #

def test_workday_detail():
    url = "https://mastercard.wd1.myworkdayjobs.com/wday/cxs/mastercard/CorporateCareers/job/Pune-India/Software-Engineer-II_R-289618"
    payload = {"jobPostingInfo": {"title": "Software Engineer II", "startDate": "2026-09-22",
               "jobDescription": "<p><b>Overview</b></p>What You Will Do<br>•Design<br>Qualifications<br>3+ years of Java experience"}}

    def handler(request):
        assert str(request.url) == url
        return httpx.Response(200, json=payload)

    j = WorkdayProvider._to_job({"title": "Software Engineer II", "externalPath": "/job/Pune-India/Software-Engineer-II_R-289618",
                                 "postedOn": "Posted Today"}, company="Mastercard",
                                host="mastercard.wd1.myworkdayjobs.com", tenant="mastercard", site="CorporateCareers")
    assert j.detail_url == url
    out = WorkdayProvider(client=client_with(handler)).fetch_details(j)
    assert "3+ years of Java experience" in out.description.splitlines()


def test_oracle_detail():
    payload = {"items": [{"Id": "210785193", "Title": "Software Engineer III",
               "ExternalDescriptionStr": "<div>Intro<br><strong>Required qualifications</strong></div><ul><li>3+ years applied experience</li></ul>"}]}
    j = OracleHcmProvider._to_job({"Id": "210785193", "Title": "Software Engineer III", "PostedDate": "2026-09-22"},
                                  company="JPMorgan Chase", job_base="https://jpmc/job",
                                  detail_url="https://jpmc.fa.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id=%22{id}%22,siteNumber=CX_1001")
    assert "Id=%22210785193%22,siteNumber=CX_1001" in j.detail_url
    out = OracleHcmProvider(client=client_with(lambda r: httpx.Response(200, json=payload))).fetch_details(j)
    assert assess(out).label() == "3+ yrs"


def test_eightfold_detail():
    payload = {"status": 200, "data": {"id": 1970393556981791, "jobDescription": "<b>Qualifications</b><br>2+ years technical engineering experience"}}
    j = EightfoldProvider._to_job({"id": 1970393556981791, "name": "SWE 2", "positionUrl": "/careers/job/1970393556981791"},
                                  company="Microsoft", base="https://apply.careers.microsoft.com", domain="microsoft.com")
    assert j.detail_url == ("https://apply.careers.microsoft.com/api/pcsx/position_details"
                            "?position_id=1970393556981791&domain=microsoft.com&hl=en")
    out = EightfoldProvider(client=client_with(lambda r: httpx.Response(200, json=payload))).fetch_details(j)
    assert assess(out).label() == "2+ yrs"
    assert EightfoldProvider.detail_concurrency == 2


def test_amazon_sections_keep_preferred_out_of_the_requirement():
    entry = {"title": "SDE II", "job_path": "/en/jobs/1/sde-ii", "posted_date": "September 22, 2026",
             "basic_qualifications": "- 3+ years of non-internship professional software development experience",
             "preferred_qualifications": "- 5+ years of full software development life cycle experience",
             "description": "Build things."}
    j = AmazonProvider._to_job(entry, company="Amazon", base="https://www.amazon.jobs")
    assert assess(j).label() == "3+ yrs"


def test_greenhouse_escaped_html_is_decoded():
    payload = {"jobs": [{"id": 1, "title": "SWE", "absolute_url": "u", "updated_at": "2026-09-22T00:00:00Z",
                         "location": {"name": "Pune, India"}, "departments": [],
                         "content": "&lt;p&gt;About us&lt;/p&gt;&lt;ul&gt;&lt;li&gt;3+ years of experience&lt;/li&gt;&lt;/ul&gt;"}]}
    [j] = GreenhouseProvider(client=client_with(lambda r: httpx.Response(200, json=payload))).fetch({"board": "a"}, FetchHints())
    assert "<" not in j.description
    assert j.description.splitlines() == ["About us", "3+ years of experience"]



# Lines exactly as html_to_text rendered them from live postings (run 11).
MS_SWE2_SENIOR_LIVE = "\n".join([
    "Qualifications",
    "Required/Minimum Qualifications",
    "\u200b \u200bBachelor's Degree in Computer Science or related technical field AND 7+ years technical "
    "engineering experience with coding in languages including, but not limited to, C, C++, C#, Java, "
    "JavaScript, or Python OR equivalent experience.",
    "Job Requirements: Other & Additional",
    "This position will be required to pass the Microsoft Cloud background check upon hire/transfer and every two years thereafter",
    "Preferred/Additional Qualifications",
    "\u200b \u200b- 5+ years of software engineering experience building large scale production services.",
])
MS_CORE_AI_LIVE = "\n".join([
    "Qualifications",
    "(Required and Preferred)",
    "Bachelor's / Master\u2019s Degree in Computer Science or related technical field AND 4+ years technical "
    "engineering experience with coding in languages including, but not limited to, C#, Java, or Python OR equivalent experience",
])
JPMC_SWE3_LIVE = "\n".join([
    "Required qualifications, capabilities, and skills",
    "Formal training or certification on software engineering concepts and 7+ years applied experience as a full stack developer",
    "Preferred qualifications, capabilities, and skills",
    "Exposure to cloud technologies",
])


@pytest.mark.parametrize("title,text,label", [
    ("Software Engineer 2 / Senior Software Engineer", MS_SWE2_SENIOR_LIVE, "7+ yrs"),
    ("Software Engineer II - AI/ML Infrastructure CoreAI", MS_CORE_AI_LIVE, "4+ yrs"),
    ("Software Engineer III", JPMC_SWE3_LIVE, "7+ yrs"),
])
def test_live_descriptions(title, text, label):
    assert assess(job(title, description=text)).label() == label


def test_or_masters_alternative_on_the_same_line_keeps_the_bachelors_requirement():
    line = ("Bachelor's Degree AND 2+ years technical engineering experience "
            "OR Master\u2019s Degree AND 1+ year(s) technical engineering experience OR equivalent experience.")
    assert assess(job(description=line)).label() == "2+ yrs"


def test_line_that_is_only_an_alternative_route_is_ignored():
    text = "Bachelor's Degree AND 3+ years experience\nOR Master\u2019s Degree AND 1+ year experience"
    assert assess(job(description=text)).label() == "3+ yrs"


def test_preferably_is_optional():
    text = "2+ years of experience\nengineers with preferably 8 years of experience in analog design"
    assert assess(job(description=text)).label() == "2+ yrs"
