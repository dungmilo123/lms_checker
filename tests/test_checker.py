import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest

from conftest import LOGIN_PAGE, PASSWORD, activity, cas_form, course_page, label
from lms_checker import checker, cli, pause, vault
from lms_checker.state import Store

LAUNCHER = Path(__file__).parent.parent / "lms-checker"


# --- reading pages ---


def test_items_without_accesshide_instancename_or_link(app):
    no_name = '<li class="activity modtype_page" id="module-7"><div class="activity-item" data-activityname="Plain"></div></li>'
    app.baseline()
    app.lms.pages["101"] = course_page(
        activity(1, "Slides"), label(2, "Room changed"),
        activity(5, "No suffix", hidden=""), label(6, "Exam in hall B"), no_name,
    )
    assert app.check() == 0
    news = app.report()["items"]
    assert [(n["kind"], n["title"]) for n in news] == [
        ("item_added", "No suffix"), ("item_added", "Exam in hall B"), ("item_added", "Plain"),
    ]
    assert news[1]["url"] == "https://lms.hcmut.edu.vn/course/view.php?id=101#module-6"
    assert app.state()["courses"]["101"]["content"]["modules"]["1"]["name"] == "Slides"


def test_edited_label_is_a_text_change(app):
    app.baseline()
    app.lms.pages["101"] = course_page(activity(1, "Slides"), label(2, "Room is B4"))
    assert app.check() == 0
    (news,) = app.report()["items"]
    assert (news["kind"], news["before"], news["after"]) == ("item_text_changed", "Room changed", "Room is B4")


def test_rename_removal_and_restricted_item_opening(app):
    closed = '<li class="activity quiz modtype_quiz" id="module-4"><span class="instancename">Test</span></li>'
    app.lms.pages["101"] = course_page(activity(1, "Slides"), label(2, "Room"), closed)
    app.baseline()
    app.lms.pages["101"] = course_page(activity(1, "Slides v2"), activity(4, "Test", "quiz"))
    assert app.check() == 0
    assert app.kinds() == ["item_renamed", "item_opened", "item_removed"]


def test_course_with_one_section_per_page(app):
    def main(*summaries):
        return '<body id="page-course-view-topics">' + "".join(
            f'<li class="section section-summary" data-sectionid="{n}" data-id="{500 + n}"></li>' for n in summaries
        )
    app.lms.pages["102"] = {None: main(1), "1": course_page(activity(3, "Lab guide"))}
    app.baseline()
    app.lms.pages["102"]["1"] = course_page(activity(3, "Lab guide"), activity(8, "Extra"))
    assert app.check() == 0
    assert [n["title"] for n in app.report()["items"]] == ["Extra"]


# --- runs ---


def test_first_run_queues_one_notice_and_upcoming_deadlines(app, soon):
    app.lms.deadline(50, soon)
    app.lms.deadline(51, time.time() - 3600, name="Too late")
    app.lms.deadline(52, soon, name="Opens", kind="quiz", eventtype="open")
    app.lms.deadline(53, soon, name="Other course", course="999")
    assert app.check() == 0
    first, deadline = app.report()["items"]
    assert first["summary"] == "Now watching 2 courses."
    assert [c["items"] for c in first["courses"]] == [2, 1]
    assert (deadline["kind"], deadline["title"]) == ("deadline_new", "Homework")
    assert deadline["course"]["name"] == "Algebra & Logic"
    assert deadline["due"].endswith("+07:00")
    assert datetime.fromisoformat(deadline["due"]).timestamp() == soon
    assert deadline["url"] == "https://lms.hcmut.edu.vn/mod/assign/view.php?id=50"
    assert app.state_dir.stat().st_mode & 0o777 == 0o700
    assert app.state_file.stat().st_mode & 0o777 == 0o600


def test_unchanged_run_exits_10_and_old_news_exits_0(app, soon):
    app.lms.deadline(50, soon)
    assert app.check() == 0
    before = app.report()
    assert app.check() == 0  # nothing new, but the first news is still waiting
    assert app.report() == before
    app.clear()
    assert app.check() == 10
    assert app.report() == {"batch_id": None, "count": 0, "items": []}


def test_changed_deadline(app, soon):
    app.lms.deadline(50, soon)
    app.baseline()
    app.lms.events[0].update(timesort=soon + 3600, id=9999)  # an extension has a new event id
    app.lms.deadline(51, soon, name="Quiz 1", kind="quiz", eventtype="close")
    assert app.check() == 0
    added, changed = app.report()["items"]
    assert (added["kind"], added["title"]) == ("deadline_new", "Quiz 1")
    assert changed["kind"] == "deadline_changed"
    assert datetime.fromisoformat(changed["previous_due"]).timestamp() == soon
    assert datetime.fromisoformat(changed["due"]).timestamp() == soon + 3600


def test_submitted_work_leaving_the_timeline_is_not_news(app, soon):
    app.lms.deadline(50, soon)
    app.baseline()
    events, app.lms.events = app.lms.events, []
    assert app.check() == 10
    app.lms.events = events
    assert app.check() == 10


def test_deadlines_are_read_past_the_first_page(app, soon):
    for number in range(120):
        app.lms.deadline(1000 + number, soon + number)
    assert app.check() == 0
    assert app.kinds().count("deadline_new") == 120


def test_course_joins_and_leaves(app):
    app.baseline()
    app.lms.courses = {"101": "Algebra", "103": "Chemistry"}
    app.lms.pages["103"] = course_page(activity(9, "Intro"))
    assert app.check() == 0
    assert app.kinds() == ["course_added", "course_removed"]


def test_include_and_exclude(app):
    app.lms.past_courses = {"90": "Old course"}
    app.lms.pages["90"] = course_page(activity(9, "Intro"))
    app.configure('include_courses = [90, 91]\nexclude_courses = ["102"]\n')
    assert app.check() == 0
    assert set(app.state()["courses"]) == {"101", "90"}
    assert "Course 91" in app.report()["items"][0]["summary"]


# --- failures keep the saved state and are reported once ---


@pytest.mark.parametrize("bad_page", [500, 404, LOGIN_PAGE, '<body id="page-enrol-index">', course_page(), '<body id="page-course-view-topics">'])
def test_course_failure_keeps_state_then_recovers(app, bad_page):
    app.baseline()
    saved = app.state()["courses"]
    good = app.lms.pages["101"]
    app.lms.pages["101"] = bad_page
    app.lms.pages["102"] = course_page(activity(3, "Lab guide"), activity(4, "New"))
    assert app.check() == 0
    assert app.kinds() == ["failure", "item_added"]  # the other course is still checked
    assert app.state()["courses"]["101"] == saved["101"]
    app.clear()
    assert app.check() == 10  # same failure: told once
    app.lms.pages["101"] = good
    assert app.check() == 0
    assert app.kinds() == ["recovery"]
    app.clear()
    assert app.check() == 10


def test_login_page_with_http_200_from_the_api(app):
    app.baseline()
    saved = app.state()["courses"]
    app.lms.ajax_login_page = True
    assert app.check() == 0
    (news,) = app.report()["items"]
    assert news["kind"] == "failure" and "login page" in news["summary"]
    assert app.state()["courses"] == saved


def test_empty_course_list(app):
    app.baseline()
    saved = app.state()["courses"]
    app.lms.courses = {}
    assert app.check() == 0
    assert app.kinds() == ["failure"]
    assert app.state()["courses"] == saved


def test_rejected_credentials_are_submitted_once(app):
    app.baseline()
    saved = app.state()["courses"]
    app.lms.password = "changed-at-the-university"
    app.lms.requests.clear()
    assert app.check() == 0
    (news,) = app.report()["items"]
    assert news["kind"] == "failure" and "retry-login" in news["summary"]
    app.clear()
    app.lms.requests.clear()
    for _ in range(3):
        assert app.check() == 10
    assert app.lms.requests == []  # not even the sign-in page is opened
    assert app.state()["courses"] == saved


def test_changed_vault_password_resumes_sign_in(app):
    app.baseline()
    app.lms.password = "second-password"
    app.check()
    app.clear()
    app.rbw(password="wrong-again")
    app.lms.requests.clear()
    assert app.check() == 0  # a new rejection is told, then paused again
    assert app.kinds() == ["failure"]
    app.clear()
    assert app.check() == 10
    assert app.lms.logins() == 1
    app.rbw(password="second-password")
    assert app.check() == 0
    assert app.kinds() == ["recovery"]
    assert "rejected_login" not in app.state()
    text = app.state_file.read_text()
    assert "second-password" not in text and "wrong-again" not in text


def test_retry_login_allows_one_more_attempt(app):
    assert app.run("retry-login") == 0
    assert not app.state_file.exists()
    app.baseline()
    app.lms.password = "changed-at-the-university"
    app.check()
    app.clear()
    app.lms.requests.clear()
    assert app.run("retry-login") == 0
    assert app.check() == 0  # the answer to the retry is told
    assert app.kinds() == ["failure"]
    app.clear()
    assert app.check() == 10
    assert app.lms.logins() == 1
    assert app.run("retry-login") == 0
    app.lms.password = PASSWORD
    assert app.check() == 0
    assert app.kinds() == ["recovery"]


def test_pause_survives_a_locked_vault(app):
    app.baseline()
    app.lms.password = "changed-at-the-university"
    app.check()
    app.rbw(unlocked=False)
    app.check()
    app.rbw()
    app.clear()
    app.lms.requests.clear()
    assert app.check() == 0
    assert [(n["kind"], n["failure"]) for n in app.report()["items"]] == [("recovery", "vault")]
    assert app.lms.requests == []


@pytest.mark.parametrize(
    "refusal",
    [
        (200, cas_form()),  # for example an expired form
        (200, cas_form("This account has been locked.")),
        (200, "<html><body>Maintenance</body></html>"),
        (401, cas_form()),
        (403, "Access Denied"),
        (503, cas_form("The credentials you provided cannot be determined to be authentic.")),
    ],
)
def test_unclear_refusals_are_retried_every_run(app, refusal):
    app.baseline()
    app.lms.password = "changed-at-the-university"
    app.lms.refusal = refusal
    app.lms.requests.clear()
    assert app.check() == 0
    assert app.kinds() == ["failure"]
    app.clear()
    assert app.check() == 10  # told once, but still tried
    assert app.lms.logins() == 2
    app.lms.password = PASSWORD
    assert app.check() == 0
    assert app.kinds() == ["recovery"]


def test_network_error_is_retried_every_run(app):
    app.baseline()
    app.lms.down = True
    assert app.check() == 0
    app.clear()
    assert app.check() == 10
    app.lms.down = False
    assert app.check() == 0
    assert app.kinds() == ["recovery"]


def test_same_password_gets_a_different_digest_each_time():
    first, second = pause.remember(("student", PASSWORD)), pause.remember(("student", PASSWORD))
    assert first["digest"] != second["digest"]
    assert pause.is_same(first, ("student", PASSWORD))
    assert not pause.is_same(first, ("other", PASSWORD))


def test_locked_vault(app):
    app.baseline()
    app.rbw(unlocked=False)
    app.lms.requests.clear()
    assert app.check() == 0
    (news,) = app.report()["items"]
    assert "vault is locked" in news["summary"]
    assert app.lms.requests == []
    assert app.rbw_log.read_text().splitlines()[-1] == "unlocked"
    app.clear()
    assert app.check() == 10
    app.rbw()
    assert app.check() == 0
    assert app.kinds() == ["recovery"]


def test_hanging_rbw_is_stopped(app, monkeypatch):
    monkeypatch.setattr(vault, "TIMEOUT_SECONDS", 0.2)
    app.rbw(body="exec sleep 30\n")
    started = time.monotonic()
    assert app.check() == 0
    assert time.monotonic() - started < 5
    assert "did not answer" in app.report()["items"][0]["summary"]


def test_vault_outage_does_not_hide_or_clear_a_course_failure(app):
    app.baseline()
    app.lms.pages["101"] = 500
    app.check()
    app.clear()
    app.rbw(unlocked=False)
    app.check()
    app.clear()
    app.rbw()
    assert app.check() == 0
    assert [n["failure"] for n in app.report()["items"]] == ["vault"]


def test_unexpected_crash_is_queued_without_its_message(app, monkeypatch):
    app.baseline()
    monkeypatch.setattr(checker, "apply_courses", lambda *_: 1 / 0)
    assert app.check() == 0
    assert "ZeroDivisionError" in app.report()["items"][0]["summary"]
    app.clear()
    assert app.check() == 10


def test_time_limit_is_queued(app, monkeypatch):
    app.baseline()
    app.lms.during = lambda: (_ for _ in ()).throw(cli.Interrupted("SIGALRM"))
    assert app.check() == 0
    assert "stopped after 15 minutes" in app.report()["items"][0]["summary"]


def test_unwritable_state_is_neither_news_nor_no_news(app, monkeypatch):
    def full(*_):
        raise OSError(28, "No space left on device", "state.json")
    monkeypatch.setattr("lms_checker.state.os.replace", full)
    assert app.check() == 1
    assert app.lms.logins() == 0  # a rejection could not be remembered


def test_damaged_state_is_kept_and_reported(app):
    app.baseline()
    app.state_file.write_text('{"version": 1')
    assert app.run("report") == 1
    assert app.check() == 0
    assert app.kinds() == ["failure", "baseline"]
    (backup,) = app.state_dir.glob("state-damaged-*")
    assert backup.read_text() == '{"version": 1'


# --- queue ---


def test_ack_race(app):
    app.baseline()
    app.lms.pages["101"] = course_page(activity(1, "Slides"), label(2, "Room changed"), activity(5, "A"))
    app.check()
    batch = app.report()["batch_id"]
    app.lms.pages["102"] = course_page(activity(3, "Lab guide"), activity(6, "B"))
    app.check()
    assert app.run("ack", batch) == 0
    assert [n["title"] for n in app.report()["items"]] == ["B"]
    assert app.run("ack", batch) == 0  # repeating it clears nothing more
    assert [n["title"] for n in app.report()["items"]] == ["B"]


def test_ack_during_a_check_is_not_undone(app):
    app.check()
    batch = app.report()["batch_id"]
    app.lms.pages["102"] = course_page(activity(3, "Lab guide"), activity(6, "B"))

    def ack():
        app.lms.during = None
        assert cli.main(["ack", batch]) == 0

    app.lms.during = ack
    assert app.check() == 0
    assert [n["title"] for n in app.report()["items"]] == ["B"]


def test_unknown_batches_clear_nothing(app):
    assert app.run("ack", "00000000-1-1") == 2
    app.check()
    state_id = app.state()["id"]
    for batch in ("nonsense", "00000000-1-1", f"{state_id}-1-99", f"{state_id}-2-1"):
        assert app.run("ack", batch) == 2
    assert app.kinds() == ["baseline"]


class Killed(BaseException):
    pass


@pytest.mark.parametrize("after_replace", [False, True])
def test_crash_around_the_save_never_loses_a_change(app, monkeypatch, after_replace):
    app.baseline()
    app.lms.pages["102"] = course_page(activity(3, "Lab guide"), activity(6, "B"))
    replace = os.replace

    def die(source, target):
        if '"title": "B"' not in Path(source).read_text():
            return replace(source, target)  # not the save that holds the change
        if after_replace:
            replace(source, target)
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr("lms_checker.state.os.replace", die)
        with pytest.raises(Killed):
            app.check()
    has_item = "6" in app.state()["courses"]["102"]["content"]["modules"]
    assert has_item == bool(app.state()["queue"]) == after_replace
    assert app.check() == 0
    assert [n["title"] for n in app.report()["items"]] == ["B"]


def test_overlapping_check_does_nothing(app):
    app.baseline()
    app.lms.requests.clear()
    with Store().run_lock() as acquired:
        assert acquired
        assert app.check() == 10
    assert app.lms.requests == []


# --- the real executable, through a symlink and from another directory ---


def test_launcher_with_bad_config_then_locked_vault(app, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(LAUNCHER)
    (tmp_path / "json.py").write_text("raise SystemExit('imported from the current directory')")

    def run(*args):
        return subprocess.run([link, *args], cwd=tmp_path, capture_output=True, text=True, timeout=20)

    app.configure("vault_item = ")
    assert run("check").returncode == 0
    app.configure('vault_itm = "x"')
    app.rbw(unlocked=False)
    assert run("check").returncode == 0
    app.configure("")
    assert run("check").returncode == 0
    report = json.loads(run("report").stdout)
    assert sorted((n["failure"], n["kind"]) for n in report["items"]) == [
        ("config", "failure"), ("config", "failure"), ("config", "recovery"), ("vault", "failure"),
    ]
    assert run("ack", report["batch_id"]).returncode == 0
    assert run("check").returncode == 10
