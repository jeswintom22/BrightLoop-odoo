"""Run an explicitly enabled BrightLoop deployment job without logging secrets."""
import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class JobError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward the internal token to another origin.


def config(environ):
    origin = environ.get("API_BASE_URL", "").strip().rstrip("/")
    token = environ.get("INTERNAL_JOB_TOKEN", "").strip()
    if not origin or not token:
        raise JobError("Configure both API_BASE_URL and INTERNAL_JOB_TOKEN in Actions secrets.")
    try:
        parts = urlsplit(origin)
        _ = parts.port
        valid = (
            parts.scheme == "https" and parts.hostname and not parts.username
            and not parts.password and not parts.path and not parts.query
            and not parts.fragment and not any(c.isspace() for c in origin)
        )
    except ValueError:
        valid = False
    if not valid:
        raise JobError("API_BASE_URL must be an HTTPS origin (no path, credentials or query).")
    if any(c in token for c in "\r\n"):
        raise JobError("INTERNAL_JOB_TOKEN must be a single-line value.")
    return origin, token


def make_post(origin, token):
    opener = build_opener(NoRedirect())

    def post(path):
        request = Request(
            origin + "/api/v1/internal/" + path,
            data=b"{}",
            headers={"X-Internal-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with opener.open(request, timeout=90) as response:
                if response.status != 200:
                    raise JobError(f"{path}: unexpected HTTP {response.status}")
                body = json.load(response)
        except HTTPError as exc:
            raise JobError(f"{path}: HTTP {exc.code}; check the deployed API logs.") from None
        except (URLError, TimeoutError, OSError):
            raise JobError(f"{path}: request failed or timed out; check API availability.") from None
        except (ValueError, UnicodeError):
            raise JobError(f"{path}: invalid JSON response.") from None
        if not isinstance(body, dict):
            raise JobError(f"{path}: expected a JSON object.")
        return body

    return post


def count(body, key):
    value = body.get(key)
    if type(value) is not int or value < 0:
        raise JobError(f"API returned an invalid or missing {key} count.")
    return value


def run(job, post, report=print):
    if job == "billing":
        for batch in range(1, 21):
            body = post("billing/run")
            failed = count(body, "failed")
            remaining = count(body, "remaining")
            report(f"Billing batch {batch}: {remaining} remaining, {failed} failed.")
            if failed:
                raise JobError("Billing batch reported failures; inspect billing runs before retrying.")
            if remaining == 0:
                break
        else:
            raise JobError("Billing did not finish within 20 batches.")
        body = post("notifications/run")
        failed = count(body, "failed")
        report(f"Scheduled notifications: {failed} failed.")
    elif job == "retries":
        body = post("notifications/retries")
        failed = count(body, "failed")
        report(f"Notification retries: {count(body, 'retried')} retried, {failed} failed.")
    else:
        raise JobError("Unknown internal job.")
    if failed:
        raise JobError("Notification delivery failures remain; inspect notification history.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", choices=("billing", "retries"))
    args = parser.parse_args()
    try:
        origin, token = config(os.environ)
        run(args.job, make_post(origin, token))
    except JobError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
