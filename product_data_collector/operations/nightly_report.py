"""Checkpoint supplier measurements and decide when to retry."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re
import time

from domeggook_API.persistence.storage import load_state, save_state
from .runner import KST


OWNERCLAN_OPERATION_RPM = {"itemhistories": 80, "itemsbykeys": 80, "allitems": 80, "auth": 20}
RPM = {"domeggook": 100, "ownerclan": max(OWNERCLAN_OPERATION_RPM.values())}
OWNERCLAN_QUERY = re.compile(r"\b(itemHistories|itemsByKeys|allItems)\s*\(", re.IGNORECASE)
TRANSIENT_STATUS = {408, 500, 502, 503, 504}


def now():
    return datetime.now(timezone.utc)


def parse_time(value):
    return datetime.fromisoformat(value) if value else None


def retry_after_at(value):
    if not value:
        return None
    try:
        if value.isdecimal():
            return now() + timedelta(seconds=int(value))
        at = parsedate_to_datetime(value)
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def budget_reset(reason, at):
    local = at.astimezone(KST)
    if reason == "exhausted:second":
        return local.replace(microsecond=0) + timedelta(seconds=1)
    if reason == "exhausted:minute":
        return local.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if reason == "exhausted:hour":
        return local.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    if reason == "exhausted:day":
        return local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if reason == "exhausted:month":
        return (local.replace(day=28) + timedelta(days=4)).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


class Report:
    """Checkpoint measurements separately from the supplier and scoring checkpoints."""

    def __init__(self, path, source, stop, *, account_rpm=None):
        self.path = path
        self.stop = stop
        account_rpm = RPM[source] if account_rpm is None else account_rpm
        self.state = load_state(path) or {
            "source": source, "configuredRpm": account_rpm, "startedAt": now().isoformat(), "stages": {},
        }
        self.interval = 60 / account_rpm
        self.operation_rates = {}
        if source == "ownerclan":
            self.operation_rates = {name: min(rate, account_rpm) for name, rate in OWNERCLAN_OPERATION_RPM.items()}
        if self.operation_rates:
            self.state["configuredOperationRpm"] = self.operation_rates
        self.operation = None
        self.sent_by_operation = {}
        self.sent_at = None
        self.stage = None
        self.tick = time.monotonic()
        self.reset_attempt()

    def reset_attempt(self):
        self.transient = False
        self.retry_after = None
        self.response_retry_after = None
        self.http_status = None
        self.budget_reason = None

    def check_stop(self):
        if self.stop.is_set():
            raise InterruptedError("nightly shutdown")
        if self.retry_after and self.retry_after > now():
            raise InterruptedError("supplier requested a deferred retry")

    def wait_for_slot(self, request_payload=None):
        self.check_stop()
        current = time.monotonic()
        due = self.sent_at + self.interval if self.sent_at is not None else current
        if self.operation_rates:
            query = request_payload.get("query", "") if isinstance(request_payload, dict) else ""
            match = OWNERCLAN_QUERY.search(query)
            self.operation = match[1].lower() if match else "auth"
            self.state["currentOperation"] = self.operation
            self.state["currentOperationRpm"] = self.operation_rates[self.operation]
            if self.operation in self.sent_by_operation:
                prior = self.sent_by_operation[self.operation]
                due = max(due, prior + 60 / self.state["currentOperationRpm"])
        self.stop.wait(max(0, due - current))
        self.check_stop()

    def before_request(self):
        self.check_stop()
        self.sent_at = time.monotonic()
        if self.operation:
            self.sent_by_operation[self.operation] = self.sent_at

    def note_error(self, reason):
        if self.stage:
            stage = self.state["stages"][self.stage]
            counts = stage.setdefault("errorsByReason", {})
            counts[reason] = counts.get(reason, 0) + 1
            stage["lastError"] = {"reason": reason, "at": now().isoformat()}

    def http(self, *, status=None, retry_after=None, transient=False, error=None):
        if self.stage:
            stage = self.state["stages"][self.stage]
            stage["httpAttempts"] = stage.get("httpAttempts", 0) + 1
            if transient or status is not None and status >= 400:
                stage["httpFailures"] = stage.get("httpFailures", 0) + 1
                self.note_error(error or (f"HTTP {status}" if status else "transport_error"))
        self.transient = transient or status in TRANSIENT_STATUS
        self.http_status = status
        self.response_retry_after = retry_after_at(retry_after)
        self.retry_after = self.response_retry_after if self.transient else None
        self.flush()

    def budget_stopped(self, reason):
        self.budget_reason = reason
        self.note_error(reason)
        if reason == "provider_restricted" and self.stage:
            stage = self.state["stages"][self.stage]
            stage["restrictionSignals"] = stage.get("restrictionSignals", 0) + 1
            self.state["lastRestriction"] = {
                "status": self.http_status, "at": now().isoformat(),
                "retryAfterAt": self.response_retry_after.isoformat() if self.response_retry_after else None,
            }
        self.flush()

    def flush(self):
        tick = time.monotonic()
        if self.stage:
            stage = self.state["stages"][self.stage]
            stage["activeSeconds"] += tick - self.tick
            observed = stage.get("processed", 0) - stage.get("baseline", 0)
            seconds = stage["activeSeconds"] + stage.get("retryWaitSeconds", 0)
            target = stage.get("target")
            stage["itemsPerHour"] = round(3600 * observed / seconds, 2) if observed > 0 and seconds else None
            stage["remainingSecondsEstimate"] = (
                round(max(0, target - stage["processed"]) * seconds / observed)
                if observed > 0 and seconds and target is not None else None
            )
            remaining = stage["remainingSecondsEstimate"]
            stage["estimatedStageSeconds"] = round(seconds + remaining) if remaining is not None else None
        self.tick = tick
        self.state["updatedAt"] = now().isoformat()
        self.state["wallSeconds"] = (now() - parse_time(self.state["startedAt"])).total_seconds()
        save_state(self.path, self.state)

    def enter(self, name):
        if self.stage == name:
            return
        if self.stage:
            self.flush()
        self.stage = name
        self.state["phase"] = name
        self.state["stages"].setdefault(name, {"activeSeconds": 0, "retryWaitSeconds": 0})
        self.tick = time.monotonic()
        self.flush()

    def progress(self, name, processed, target):
        self.enter(name)
        stage = self.state["stages"][name]
        stage.setdefault("baseline", processed)
        stage["processed"] = processed
        if target is not None and target >= processed:
            stage["target"] = target
        elif stage.get("target", processed) < processed:
            stage.pop("target")
        self.flush()

    def detail_progress(self, name="details"):
        count = self.state["stages"][name].get("processed", 0)
        self.progress(name, count, None)
        return lambda _name, done, target: self.progress(name, count + done, count + target)

    def finish_attempt(self):
        self.flush()
        self.stage = None

    def wait_until(self, at, phase, reason):
        self.state.update(status="waiting", reason=reason, retryAt=at.isoformat(), waitPhase=phase,
                          waitingSince=now().isoformat())
        self.flush()
        return self.resume_wait()

    def resume_wait(self):
        at = parse_time(self.state.get("retryAt"))
        if at is None:
            return True
        remaining = (at - now()).total_seconds()
        while remaining > 0 and not self.stop.wait(min(60, remaining)):
            remaining = (at - now()).total_seconds()
        if self.stop.is_set():
            return False
        phase = self.state.pop("waitPhase")
        start = parse_time(self.state.pop("waitingSince"))
        if phase in self.state["stages"]:
            self.state["stages"][phase]["retryWaitSeconds"] += max(0, (at - start).total_seconds())
        self.state.pop("retryAt")
        self.state.update(status="running", reason=None)
        self.flush()
        return True


def retry_decision(report, job):
    metrics = job.get("metrics", {})
    current = now()
    if report.budget_reason:
        at = budget_reset(report.budget_reason, current)
        return at, report.budget_reason
    if metrics.get("reason") in {"detail_retries_exhausted", "detail_blocked"}:
        return None, metrics["reason"]

    due = parse_time(metrics.get("nextRetryAt"))
    if metrics.get("reason") in {"refresh_pending", "transient_detail"} and due:
        floor = 60 if metrics["reason"] == "transient_detail" else 1
        return max(due, current + timedelta(seconds=floor), report.retry_after or current), metrics["reason"]

    missing_detail = metrics.get("reason") == "IncompleteDetails"
    if report.transient or missing_detail:
        streak = report.state.get("transientStreak", 0) + 1
        report.state["transientStreak"] = streak
        if streak > 2:
            return None, "repeated_transient_failure"
        delay = 60 if report.state["source"] == "ownerclan" else (90 if streak == 1 else 900)
        at = current + timedelta(seconds=delay)
        return max(at, report.retry_after or at), "detail_missing" if missing_detail else "transient_http"

    if job.get("error") == "attempts_exhausted":
        return None, "attempts_exhausted"
    return None, job.get("error") or "incomplete_job"
