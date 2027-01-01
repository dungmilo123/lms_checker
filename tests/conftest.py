"""Stubs for the LMS and for rbw. All names, ids and pages here are made up."""

import json
import os
import stat
import time
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from requests.adapters import BaseAdapter

from lms_checker import cli, moodle

PASSWORD = "synthetic-Passw0rd"
SESSKEY = "synthKey123"
TICKET = "ST-synthetic-ticket"
REJECTED = "The credentials you provided cannot be determined to be authentic."


def cas_form(error=""):
    message = f'<div id="msg" class="errors">{error}</div>' if error else ""
    return f'<form>{message}<input name="lt" value="x"><input name="password" type="password"></form>'


LOGIN_PAGE = '<html><body id="page-login-index" class="notloggedin"><form><input type="password"></form></body></html>'


def label(module_id, text):
    return (
        f'<li class="activity label modtype_label" id="module-{module_id}">'
        f'<div class="activity-item"><div class="activity-altcontent"><p>{text}</p></div></div></li>'
    )


def activity(module_id, name, kind="resource", hidden=' <span class="accesshide">File</span>', text=""):
    return (
        f'<li class="activity {kind} modtype_{kind}" id="module-{module_id}">'
        f'<a class="aalink" href="https://lms.hcmut.edu.vn/mod/{kind}/view.php?id={module_id}">'
        f'<span class="instancename">{name}{hidden}</span></a>'
        f'<div class="activity-altcontent">{text}</div></li>'
    )


def course_page(*items, section="Week 1", body_id="page-course-view-topics"):
    return (
        f'<html><body id="{body_id}"><ul><li class="section" id="section-1" data-sectionid="1" data-id="501">'
        f'<h3 class="sectionname">{section}</h3><ul>{"".join(items)}</ul></li></ul></body></html>'
    )


class FakeLMS(BaseAdapter):
    """Answers at the transport level, so real redirects and timeouts settings are used."""

    def __init__(self):
        super().__init__()
        self.courses = {"101": "Algebra &amp; Logic", "102": "Physics"}
        self.past_courses = {}
        self.pages = {
            "101": course_page(activity(1, "Slides"), label(2, "Room changed")),
            "102": course_page(activity(3, "Lab guide", hidden="")),
        }
        self.events = []
        self.password = PASSWORD  # what the university accepts
        self.refusal = (200, cas_form(REJECTED))
        self.ajax_login_page = False
        self.down = False
        self.requests = []
        self.during = None  # called on every course page request

    def close(self):
        pass

    def logins(self):
        """How many times credentials were submitted."""
        return sum(r.method == "POST" and "sso." in r.url for r in self.requests)

    def deadline(self, module_id, due, name="Homework", course="101", kind="assign", eventtype="due"):
        self.events.append(
            {
                "id": 9000 + len(self.events), "name": f"{name} is due", "activityname": name,
                "modulename": kind, "instance": module_id, "eventtype": eventtype,
                "timesort": int(due), "course": {"id": int(course)},
            }
        )

    def send(self, request, timeout=None, **_):
        assert timeout, "every request needs a timeout"
        self.requests.append(request)
        if self.down:
            raise requests.ConnectionError(f"cannot reach {request.url}?ticket={TICKET}")
        status, body, headers = self.answer(request)
        response = requests.Response()
        response.status_code = status
        response._content = body.encode()
        response.headers.update({"Content-Type": "text/html; charset=utf-8", **headers})
        response.url = request.url
        response.request = request
        response.raw = None
        return response

    def answer(self, request):
        url = urlsplit(request.url)
        query = {key: value[0] for key, value in parse_qs(url.query).items()}
        if url.hostname == "sso.hcmut.edu.vn":
            if request.method == "GET":
                return 200, cas_form(), {}
            if parse_qs(request.body)["password"] == [self.password]:
                return 302, "", {"Location": f"https://lms.hcmut.edu.vn/login/index.php?authCAS=CAS&ticket={TICKET}"}
            return *self.refusal, {}
        if url.path == "/login/index.php":
            return 302, "", {"Location": "https://lms.hcmut.edu.vn/my/"}
        if url.path == "/my/":
            return 200, f'<html><body id="page-my-index"><script>{{"sesskey":"{SESSKEY}"}}</script></body></html>', {}
        if url.path == "/lib/ajax/service.php":
            return self.ajax(json.loads(request.body)[0])
        if url.path == "/course/view.php":
            if self.during:
                self.during()
            page = self.pages[query["id"]]
            if isinstance(page, dict):
                page = page[query.get("section")]
            return (page, "", {}) if isinstance(page, int) else (200, page, {})
        raise AssertionError(f"unexpected request {request.url}")

    def ajax(self, call):
        if self.ajax_login_page:
            return 200, LOGIN_PAGE, {}
        args = call["args"]
        if "courses" in call["methodname"]:
            listed = self.courses if args["classification"] == "inprogress" else {**self.courses, **self.past_courses}
            data = {"courses": [{"id": int(key), "fullname": name} for key, name in listed.items()]}
        else:
            events = [e for e in self.events if e["timesort"] >= args["timesortfrom"]]
            events.sort(key=lambda e: (e["timesort"], e["id"]))
            ids = [e["id"] for e in events]
            start = ids.index(args["aftereventid"]) + 1 if args["aftereventid"] else 0
            data = {"events": events[start : start + args["limitnum"]]}
        return 200, json.dumps([{"error": False, "data": data}]), {}


class App:
    def __init__(self, lms, tmp_path, capsys):
        self.lms = lms
        self.capsys = capsys
        self.state_dir = tmp_path / "state" / "lms_checker"
        self.state_file = self.state_dir / "state.json"
        self.config_file = tmp_path / "config" / "lms_checker" / "config.toml"
        self.bin = tmp_path / "bin"
        self.rbw_log = tmp_path / "rbw.log"
        self.output = ""

    def run(self, *args):
        code = cli.main(list(args))
        captured = self.capsys.readouterr()
        self.output += captured.out + captured.err
        self.out = captured.out
        return code

    def check(self):
        return self.run("check")

    def report(self):
        assert self.run("report") == 0
        return json.loads(self.out)

    def kinds(self):
        return [item["kind"] for item in self.report()["items"]]

    def clear(self):
        batch = self.report()["batch_id"]
        assert self.run("ack", batch) == 0

    def baseline(self):
        assert self.check() == 0
        self.clear()

    def state(self):
        return json.loads(self.state_file.read_text())

    def configure(self, text):
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(text)

    def rbw(self, unlocked=True, body=None, password=PASSWORD):
        self.bin.mkdir(exist_ok=True)
        script = self.bin / "rbw"
        script.write_text(
            "#!/bin/sh\n"
            f'echo "$*" >> "{self.rbw_log}"\n'
            + (body or (
                'case "$*" in\n'
                f"  unlocked) exit {0 if unlocked else 1};;\n"
                '  "get --field username -- mybk.hcmut.edu.vn") echo student;;\n'
                f'  "get -- mybk.hcmut.edu.vn") echo "{password}";;\n'
                "  *) exit 1;;\n"
                "esac\n"
            ))
        )
        script.chmod(script.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def app(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}/usr/bin:/bin")
    lms = FakeLMS()

    class Session(requests.Session):
        def __init__(self):
            super().__init__()
            self.mount("https://", lms)

    monkeypatch.setattr(moodle.requests, "Session", Session)
    app = App(lms, tmp_path, capsys)
    app.rbw()
    yield app
    # Holds for every test: no secret reaches the output or any saved file.
    saved = "".join(path.read_text() for path in app.state_dir.glob("*")) if app.state_dir.exists() else ""
    for secret in (PASSWORD, SESSKEY, TICKET):
        assert secret not in app.output + saved
    commands = app.rbw_log.read_text() if app.rbw_log.exists() else ""
    assert PASSWORD not in commands
    assert all(line == "unlocked" or line.startswith("get ") for line in commands.splitlines())


@pytest.fixture
def soon():
    return int(time.time()) + 3 * 24 * 3600
