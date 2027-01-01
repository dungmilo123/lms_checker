"""Talks to the LMS. Every problem is raised as CheckError, never returned as empty data."""

import hashlib
import html
import re
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .errors import CheckError, CredentialsRejected

LMS_HOST = "lms.hcmut.edu.vn"
LMS = f"https://{LMS_HOST}"
CAS_LOGIN = (
    "https://sso.hcmut.edu.vn/cas/login"
    f"?service={LMS}/login/index.php?authCAS=CAS"
)
# The university runs CAS 3.5.1. It answers a wrong login with HTTP 200, the same form,
# and this text in #msg. Other texts (locked account, throttling, outage) are not a rejection.
CAS_REJECTION = "cannot be determined to be authentic"
CAS_HEADERS = {"Accept-Language": "en"}  # asks CAS for the English text above
TIMEOUT = (10, 30)  # seconds to connect, seconds between received bytes
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)
PAGE_SIZE = 50  # the most the calendar API returns at once
MAX_PAGES = 40
# Moodle event types that are a real due time, not an opening or grading time.
DEADLINE_EVENTS = {("assign", "due"), ("quiz", "close")}


def text_of(tag):
    return " ".join(tag.get_text(" ", strip=True).split())


def _has_class(tag, name):
    return name in (tag.get("class") or [])


class Moodle:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._sesskey = None

    def _request(self, method, url, what, **kwargs):
        try:
            response = self.session.request(method, url, timeout=TIMEOUT, **kwargs)
        except requests.RequestException as error:
            # The original message can hold a ticket URL, so keep only its type.
            reason = type(error).__name__
        else:
            status = response.status_code
            if status < 400:
                return response
            if status < 500:
                raise CheckError(f"http_{status}", f"{what} returned HTTP {status}.")
            reason = f"HTTP {status}"
        raise CheckError("unavailable", f"{what} is not available ({reason}).")

    def _logged_in_page(self, response, what):
        """Parse a page, and reject login pages that arrive with HTTP 200."""
        soup = BeautifulSoup(response.content, "html.parser")
        body = soup.body
        if (
            urlsplit(response.url).hostname != LMS_HOST
            or body is None
            or _has_class(body, "notloggedin")
            or body.get("id", "").startswith("page-login")
            or soup.select_one('input[type="password"]')
        ):
            raise CheckError(
                "login_page",
                f"{what} showed a login page instead of its content. The session may have expired.",
            )
        return soup

    def login(self, username, password):
        page = self._request("GET", CAS_LOGIN, "The sign-in page", headers=CAS_HEADERS)
        form = BeautifulSoup(page.content, "html.parser").find("form")
        if form is None:
            raise CheckError("no_form", "The sign-in page has no login form.")
        data = {
            field["name"]: field.get("value", "")
            for field in form.find_all("input")
            if field.get("name")
        }
        data.update(
            username=username, password=password, _eventId="submit", submit="Login"
        )
        answer = self._request(
            "POST", CAS_LOGIN, "The sign-in page",
            data=data, headers=CAS_HEADERS, allow_redirects=False,
        )
        if answer.status_code not in (302, 303):
            self._explain_refusal(answer, username, password)
        target = urljoin(CAS_LOGIN, answer.headers.get("Location", ""))
        if urlsplit(target).hostname != LMS_HOST:
            raise CheckError("redirect", "Sign-in did not lead back to the LMS.")
        landing = self._request("GET", target, "The LMS after sign-in")
        self._logged_in_page(landing, "The LMS after sign-in")
        match = re.search(r'"sesskey":"(\w+)"', landing.text)
        if not match:
            raise CheckError("no_sesskey", "The LMS page after sign-in has no session key.")
        self._sesskey = match.group(1)

    def _explain_refusal(self, answer, username, password):
        soup = BeautifulSoup(answer.content, "html.parser")
        error = soup.select_one("#msg.errors")
        reason = text_of(error) if error else ""
        if CAS_REJECTION in reason and soup.select_one('input[type="password"]'):
            raise CredentialsRejected("rejected", "The university sign-in rejected the login.")
        message = (
            "The sign-in page did not accept the login and did not clearly say that the "
            "password is wrong. The next check tries again."
        )
        if reason and username not in reason and password not in reason:
            message += f" It said: {reason[:200]}"
        raise CheckError("not_accepted", message)

    def _ajax(self, method, args, what):
        response = self._request(
            "POST",
            f"{LMS}/lib/ajax/service.php",
            what,
            params={"sesskey": self._sesskey, "info": method},
            json=[{"index": 0, "methodname": method, "args": args}],
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if answer is None:
            self._logged_in_page(response, what)
            raise CheckError("not_json", f"{what} did not return JSON.")
        # Moodle wraps call errors in the list, and sends some errors as a bare object.
        first = answer[0] if isinstance(answer, list) and answer else answer
        if not isinstance(first, dict) or first.get("error") or "data" not in first:
            exception = first.get("exception") if isinstance(first, dict) else None
            code = exception.get("errorcode") if isinstance(exception, dict) else None
            code = code if re.fullmatch(r"\w+", str(code or "")) else "unknown"
            raise CheckError(f"api_{code}", f"{what} returned an error ({code}).")
        return first["data"]

    def courses(self, classification):
        """Return {id: {"name", "url"}} for a Moodle timeline classification."""
        what = "The course list"
        data = self._ajax(
            "core_course_get_enrolled_courses_by_timeline_classification",
            {"offset": 0, "limit": 0, "classification": classification, "sort": "fullname"},
            what,
        )
        try:
            return {
                str(int(course["id"])): {
                    "name": html.unescape(course["fullname"]),
                    "url": f"{LMS}/course/view.php?id={int(course['id'])}",
                }
                for course in data["courses"]
            }
        except (KeyError, TypeError, ValueError):
            raise CheckError("parse", f"{what} has an unexpected shape.") from None

    def deadlines(self, since):
        """Return {key: deadline} for assignment and quiz deadlines after `since`."""
        what = "The deadline list"
        found = {}
        after = 0
        for _ in range(MAX_PAGES):
            data = self._ajax(
                "core_calendar_get_action_events_by_timesort",
                {
                    "timesortfrom": int(since),
                    "aftereventid": after,
                    "limitnum": PAGE_SIZE,
                    "limittononsuspendedevents": True,
                },
                what,
            )
            try:
                events = data["events"]
                for event in events:
                    module = event.get("modulename")
                    if (module, event.get("eventtype")) not in DEADLINE_EVENTS:
                        continue
                    # `instance` is the course module id here. It stays the same when
                    # Moodle swaps the event for a personal or group extension.
                    found[f"{module}:{int(event['instance'])}"] = {
                        "name": html.unescape(event.get("activityname") or event["name"]),
                        "course_id": str(int(event["course"]["id"])),
                        "due": int(event["timesort"]),
                        "url": f"{LMS}/mod/{module}/view.php?id={int(event['instance'])}",
                    }
                if len(events) < PAGE_SIZE:
                    return found
                after = int(events[-1]["id"])
            except (KeyError, TypeError, ValueError, AttributeError):
                raise CheckError("parse", f"{what} has an unexpected shape.") from None
        raise CheckError("too_many", f"{what} did not end after {MAX_PAGES} pages.")

    def course_content(self, course):
        """Return {"sections": {id: name}, "modules": {id: module}}."""
        what = f"The page of course '{course['name']}'"
        soup = self._course_page(course["url"], what)
        content = parse_course(soup, course["url"], what)

        # A course can show one section per page. Its main page then has only summaries.
        for section in soup.select("li.section.section-summary"):
            number = section.get("data-sectionid") or section.get("id", "").removeprefix("section-")
            if not number.isdigit():
                raise CheckError("parse", f"{what} has a section without a number.")
            page = self._course_page(f"{course['url']}&section={number}", what)
            content["modules"].update(parse_course(page, course["url"], what)["modules"])
        return content

    def _course_page(self, url, what):
        soup = self._logged_in_page(self._request("GET", url, what), what)
        page_id = soup.body.get("id", "")
        if not page_id.startswith(("page-course-view", "page-course-section")):
            raise CheckError("not_course", f"{what} is not a course page (closed or moved?).")
        if page_id.endswith("-onetopic"):
            # This format shows only the open tab, which would look like removed items.
            raise CheckError("format", f"{what} uses the unsupported 'onetopic' layout.")
        return soup


def parse_course(soup, course_url, what="The course page"):
    sections = {}
    modules = {}
    for index, tag in enumerate(soup.select("li.section")):
        name = tag.select_one(".sectionname")
        sections[_section_id(tag, index)] = text_of(name) if name else "Unnamed section"
    if not sections:
        raise CheckError("no_sections", f"{what} has no sections. Its layout may have changed.")
    for tag in soup.select("li.activity"):
        key, module = _parse_module(tag, course_url)
        modules[key] = module
    return {"sections": sections, "modules": modules}


def _section_id(tag, index):
    return tag.get("data-id") or tag.get("data-sectionid") or tag.get("id") or f"index-{index}"


def _parse_module(tag, course_url):
    kind = next(
        (name.removeprefix("modtype_") for name in tag.get("class", []) if name.startswith("modtype_")),
        "unknown",
    )
    # Screen-reader suffixes such as "File" are not part of the name. They are often absent.
    for hidden in tag.select(".instancename .accesshide"):
        hidden.decompose()

    name_tag = tag.select_one(".instancename")
    link = (name_tag and name_tag.find_parent("a", href=True)) or tag.select_one("a.aalink[href]")
    if link is None and kind != "label":
        link = tag.select_one(f'a[href*="/mod/{kind}/"]')
    url = urljoin(course_url, link["href"]) if link else None

    text_tag = tag.select_one(".activity-altcontent, .contentwithoutlink, .contentafterlink")
    if text_tag is None and kind == "label":
        # Buttons and completion marks change when the owner clicks them.
        for noise in tag.select(
            "button, .activity-completion, .completion-info, [data-region='completion-info']"
        ):
            noise.decompose()
        text_tag = tag
    text = text_of(text_tag) if text_tag else ""

    item = tag.select_one("[data-activityname]")
    name = (
        (name_tag and text_of(name_tag))
        or (item and " ".join(item["data-activityname"].split()))
        or (text[:80] + ("…" if len(text) > 80 else ""))
        or ("Text note" if kind == "label" else "Unnamed activity")
    )

    module_id = _module_id(tag, url)
    if module_id is None:
        digest = hashlib.sha256(f"{kind}\0{name}\0{text}".encode()).hexdigest()
        return f"text-{digest[:16]}", {"type": kind, "name": name, "url": url, "text": text}
    return module_id, {"type": kind, "name": name, "url": url, "text": text}


def _module_id(tag, url):
    match = re.fullmatch(r"module-(\d+)", tag.get("id", ""))
    if match:
        return match.group(1)
    if tag.get("data-id", "").isdigit():
        return tag["data-id"]
    match = re.search(r"/mod/\w+/view\.php\?(?:.*&)?id=(\d+)", url or "")
    return match.group(1) if match else None
