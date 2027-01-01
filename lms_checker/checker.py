"""One check: read everything, then save and queue the result in one step."""

import time

from .changes import DAY, apply_courses, apply_deadlines, apply_failures
from .config import load_config
from .errors import CheckError, CredentialsRejected
from .pause import is_same, remember
from .vault import read_credentials

DEADLINE_LOOKBACK = 7 * DAY  # so that a deadline moved into the recent past is still seen


class Reading:
    def __init__(self):
        self.failures = {}
        self.rejected = None  # set only when CAS rejected the credentials in this run
        self.passed = set()
        self.complete = False
        self.courses = None
        self.contents = {}
        self.deadlines = None


def _attempt(reading, key, action):
    """Run one step. Record its failure and return None, or return its result."""
    try:
        result = action()
    except CheckError as error:
        reading.failures[key] = error
        return None
    reading.passed.add(key)
    return result


def _login(moodle, config, credentials, rejected, reading):
    # The salt makes each rejection's code unique: later skips repeat the same code
    # and stay quiet, while a new rejection is told again.
    if not (rejected and is_same(rejected, credentials)):
        try:
            return moodle.login(*credentials)
        except CredentialsRejected:
            rejected = reading.rejected = remember(credentials)
    raise CheckError(
        f"rejected_{rejected['salt']}",
        f"The university sign-in rejected the username or password in vault item "
        f"'{config.vault_item}'. Sign-in is paused so that repeated attempts do not lock the "
        "account. Correct the vault item, then run `rbw sync` on the host. To try the same "
        "credentials once more, run `lms-checker retry-login`.",
    )


def _watched_courses(moodle, config, reading):
    current = moodle.courses("inprogress")
    if not current:
        raise CheckError(
            "empty", "The LMS returned an empty course list. The saved courses were kept."
        )
    missing = config.include_courses - current.keys() - config.exclude_courses
    if missing:
        everything = moodle.courses("all")
        for course_id in sorted(missing):
            if course_id in everything:
                current[course_id] = everything[course_id]
            else:
                reading.failures[f"include:{course_id}"] = CheckError(
                    "missing",
                    f"Course {course_id} from include_courses is not in your LMS course list.",
                )
    courses = {key: course for key, course in current.items() if key not in config.exclude_courses}
    if not courses:
        raise CheckError("all_excluded", "exclude_courses removes every current course.")
    return courses


def _course_content(moodle, course, old):
    try:
        content = moodle.course_content(course)
    except CheckError:
        raise
    except Exception as error:
        raise CheckError(
            "parse", f"The page of course '{course['name']}' could not be read ({type(error).__name__})."
        ) from None
    if old and old["modules"] and not content["modules"]:
        raise CheckError(
            "empty", f"Course '{course['name']}' suddenly shows no items. Its saved items were kept."
        )
    return content


def read_lms(saved_courses, rejected, now):
    reading = Reading()
    config = _attempt(reading, "config", load_config)
    if config is None:
        return reading
    credentials = _attempt(reading, "vault", lambda: read_credentials(config.vault_item))
    if credentials is None:
        return reading

    from .moodle import Moodle  # needs third-party packages; a missing one must become a notice

    moodle = Moodle()
    _attempt(reading, "login", lambda: _login(moodle, config, credentials, rejected, reading))
    if "login" in reading.failures:
        return reading
    reading.courses = _attempt(
        reading, "courses", lambda: _watched_courses(moodle, config, reading)
    )
    if reading.courses is None:
        return reading

    for course_id, course in reading.courses.items():
        old = saved_courses.get(course_id, {}).get("content")
        content = _attempt(
            reading, f"course:{course_id}", lambda: _course_content(moodle, course, old)
        )
        if content is not None:
            reading.contents[course_id] = content
    reading.deadlines = _attempt(
        reading, "deadlines", lambda: moodle.deadlines(now - DEADLINE_LOOKBACK)
    )
    reading.complete = True
    return reading


def run(store):
    now = time.time()
    with store.update() as saved:
        # Save once before signing in. If the state cannot be written, a rejection could not
        # be remembered either, and every run would submit the same credentials.
        pass
    reading = read_lms(saved["courses"], saved.get("rejected_login"), now)
    with store.update() as state:
        known_courses = set(state["courses"])
        if reading.rejected:
            state["rejected_login"] = reading.rejected
        elif "login" in reading.passed:
            state.pop("rejected_login", None)
        apply_failures(state, reading.failures, None if reading.complete else reading.passed)
        if reading.courses is not None:
            apply_courses(state, reading.courses, reading.contents)
        if reading.deadlines is not None:
            apply_deadlines(state, reading.deadlines, reading.courses, known_courses, now)
