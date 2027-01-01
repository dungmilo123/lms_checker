"""Compares a fresh reading with the saved state and queues the differences."""

from datetime import datetime
from zoneinfo import ZoneInfo

from .state import add_news

TIMEZONE = "Asia/Ho_Chi_Minh"
DAY = 24 * 3600
FORGET_DEADLINES_AFTER = 180 * DAY
MAX_TEXT = 1000


def due_time(timestamp):
    return datetime.fromtimestamp(timestamp, ZoneInfo(TIMEZONE)).isoformat()


def _due_words(timestamp):
    return f"{datetime.fromtimestamp(timestamp, ZoneInfo(TIMEZONE)):%Y-%m-%d %H:%M} ({TIMEZONE})"


def _excerpts(old, new):
    """Shorten long texts, but keep the first difference visible."""
    same = 0
    for left, right in zip(old, new):
        if left != right:
            break
        same += 1
    start = max(0, same - 100) if max(len(old), len(new)) > MAX_TEXT else 0

    def cut(text):
        end = start + MAX_TEXT
        return ("…" if start else "") + text[start:end] + ("…" if len(text) > end else "")

    return {"before": cut(old), "after": cut(new)}


def _about(course_id, course):
    return {"course": {"id": course_id, "name": course["name"], "url": course["url"]}}


def compare_course(state, course_id, course, old, new):
    about = _about(course_id, course)
    where = course["name"]

    def news(kind, summary, **details):
        add_news(state, kind, f"{where}: {summary}", **about, **details)

    for key, name in new["sections"].items():
        if key not in old["sections"]:
            news("section_added", f"new section '{name}'", title=name, url=course["url"])
        elif old["sections"][key] != name:
            news(
                "section_renamed",
                f"section '{old['sections'][key]}' is now '{name}'",
                title=name, url=course["url"], before=old["sections"][key], after=name,
            )
    for key, name in old["sections"].items():
        if key not in new["sections"]:
            news("section_removed", f"section '{name}' was removed", title=name, url=course["url"])

    for key, item in new["modules"].items():
        name = item["name"]
        details = {
            "title": name,
            "item_type": item["type"],
            "url": item["url"] or f"{course['url']}#module-{key}",
        }
        before = old["modules"].get(key)
        if before is None:
            news("item_added", f"new {item['type']} '{name}'", text=item["text"][:MAX_TEXT], **details)
            continue
        # A label has no name of its own: Moodle derives it from the text.
        if item["type"] != "label" and before["name"] != name:
            news(
                "item_renamed", f"'{before['name']}' is now '{name}'",
                before=before["name"], after=name, **details,
            )
        if before["text"] != item["text"]:
            news("item_text_changed", f"text of '{name}' changed", **_excerpts(before["text"], item["text"]), **details)
        if item["url"] and not before["url"]:
            news("item_opened", f"'{name}' can now be opened", **details)
    for key, item in old["modules"].items():
        if key not in new["modules"]:
            news("item_removed", f"'{item['name']}' was removed", title=item["name"], item_type=item["type"], url=course["url"])


def apply_courses(state, courses, contents):
    """`courses` is every watched course. `contents` has only those that were read."""
    saved = state["courses"]
    first_run = not state["baseline"]
    if first_run and not contents:
        return  # nothing was read, so this is not a baseline yet

    for course_id, course in courses.items():
        old = saved.get(course_id)
        content = contents.get(course_id)
        if old is None and not first_run:
            add_news(
                state, "course_added", f"Now also watching course '{course['name']}'.",
                **_about(course_id, course),
            )
        elif old and old["content"] and content:
            compare_course(state, course_id, course, old["content"], content)
        saved[course_id] = {**course, "content": content or (old and old["content"])}

    for course_id in saved.keys() - courses.keys():
        course = saved.pop(course_id)
        add_news(
            state, "course_removed", f"No longer watching course '{course['name']}': "
            "it is not in the current course list.",
            **_about(course_id, course),
        )

    if first_run:
        state["baseline"] = True
        add_news(
            state, "baseline", f"Now watching {len(courses)} courses.",
            courses=[
                {
                    "id": course_id,
                    "name": course["name"],
                    "items": len(contents[course_id]["modules"]) if course_id in contents else None,
                }
                for course_id, course in courses.items()
            ],
        )


def apply_deadlines(state, deadlines, courses, known_courses, now):
    """`known_courses` are the courses that were already watched before this run."""
    saved = state["deadlines"]
    first_reading = saved is None
    if first_reading:
        saved = state["deadlines"] = {}

    for key, item in sorted(deadlines.items(), key=lambda pair: pair[1]["due"]):
        course_id = item["course_id"]
        if course_id not in courses:
            continue
        old = saved.get(key)
        saved[key] = item
        details = {
            **_about(course_id, courses[course_id]),
            "title": item["name"],
            "url": item["url"],
            "due": due_time(item["due"]),
            "timezone": TIMEZONE,
        }
        label = f"{courses[course_id]['name']}: '{item['name']}'"
        if old is None:
            if item["due"] >= now or not (first_reading or course_id not in known_courses):
                add_news(state, "deadline_new", f"{label} is due {_due_words(item['due'])}.", **details)
        elif old["due"] != item["due"]:
            add_news(
                state, "deadline_changed",
                f"{label} is now due {_due_words(item['due'])}, was {_due_words(old['due'])}.",
                previous_due=due_time(old["due"]), **details,
            )

    # A missing deadline is not news: Moodle also hides it once the work is submitted.
    for key in [k for k, item in saved.items() if item["due"] < now - FORGET_DEADLINES_AFTER]:
        del saved[key]


def apply_failures(state, failures, passed):
    """`passed` holds the steps that worked, or None when every step was tried."""
    active = state["failures"]
    for key, error in failures.items():
        old = active.get(key)
        if old is None or old["code"] != error.code:
            add_news(state, "failure", error.message, failure=key)
        active[key] = {"code": error.code, "message": error.message}
    for key in list(active):
        if key not in failures and (passed is None or key in passed):
            old = active.pop(key)
            add_news(state, "recovery", f"Working again. Earlier problem: {old['message']}", failure=key)
