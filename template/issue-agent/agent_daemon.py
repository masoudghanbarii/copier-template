#!/usr/bin/env python3
"""
issue-agent daemon.

Consumes a smee.io relay stream (SSE) carrying GitHub webhooks (issues,
issue_comment), verifies HMAC signatures, dedupes and coalesces events,
then launches fully-autonomous headless OpenCode runs in the repo checkout.

Model chain: first entry is primary (Ollama Cloud); on a failed run the
next entry (local llama.cpp) is tried automatically.

python3.9+ / stdlib only. Installed and managed by setup.py (launchd).
"""

import hashlib
import hmac
import http.client
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "config.json")
LEDGER_PATH = os.path.join(SCRIPT_DIR, "state", "ledger.json")
LOG_DIR = os.path.join(SCRIPT_DIR, "logs")
OPCODE_FALLBACK = os.path.expanduser("~/.opencode/bin/opencode")

LOG_MAX_BYTES = 5 * 1024 * 1024
LOG = threading.Lock()


def now_ts():
    return time.time()


def utc_iso(ts=None):
    return datetime(
        *(time.gmtime(ts or now_ts())[:6]), tzinfo=timezone.utc
    ).isoformat()


def _rotate(path):
    try:
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX_BYTES:
            os.replace(path, path + ".1")
    except OSError:
        pass


def log(kind, **kw):
    entry = {"ts": utc_iso(), "kind": kind}
    entry.update(kw)
    with LOG:
        _rotate(os.path.join(LOG_DIR, "daemon.jsonl"))
        try:
            with open(os.path.join(LOG_DIR, "daemon.jsonl"), "a") as f:
                f.write(json.dumps(entry, default=str) + "\n")
        except OSError:
            pass
    print(json.dumps(entry, default=str), flush=True)


def notify(text):
    """Best-effort macOS notification."""
    try:
        subprocess.Popen(
            ["osascript", "-e",
             'display notification "{}" with title "Issue Agent"'.format(
                 text.replace('"', "'"))],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


REPORT_SH = os.path.join(SCRIPT_DIR, "agent-report.sh")
DEFAULT_MARKER = "<!-- issue-agent:autonomous-run -->"


def run_duration_text(queued_s, ran_s):
    """Run-done comment wording: queue wait and run time are separate facts.

    `duration_s` (queue -> finish) made a 30s no-op run behind a 3h queue read
    as 'Run finished in 11000s', which looks like a hang. Report both.
    """
    return "queued {q}s, ran {r}s".format(q=queued_s, r=ran_s)


def coerce_timestamp(value):
    """Coerce a stored ledger timestamp to float epoch seconds.

    Legacy ledgers hold strings (float-rendered or ISO-8601) next to floats;
    raw comparisons between them crash the handler. Usable int/float pass
    through; numeric and ISO strings are converted; anything else (including
    bool, which is an int subclass) yields None — callers must treat None as
    malformed, skip that entry and keep the event alive.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            pass
        try:
            iso = ("2000-01-01T00:00:00" if s.endswith(("Z", "z")) else None)
            if iso is not None:  # 'Z' suffix unsupported on python3.9
                s = s[:-1] + "+00:00"
            return float(datetime.fromisoformat(s).timestamp())
        except (ValueError, TypeError, OSError, OverflowError):
            return None
    return None


def prune_older(mapping, cutoff):
    """Prune `mapping`'s entries older than `cutoff`, coercing timestamps.

    Returns (kept, corrupt): `kept` carries normalized float values for every
    coercible entry >= cutoff; `corrupt` lists (key, value) pairs whose value
    could not be coerced. Never raises on malformed values.
    """
    kept, corrupt = {}, []
    for key, val in mapping.items():
        ts = coerce_timestamp(val)
        if ts is None:
            corrupt.append((key, val))
            continue
        if ts >= cutoff:
            kept[key] = ts
    return kept, corrupt


def report(repo_dir, issue, run_id, model, phase, message, marker=None):
    """Post a formatted progress comment on the issue (via agent-report.sh)."""
    env = os.environ.copy()
    env["ISSUE_AGENT_RUN_ID"] = str(run_id)
    env["ISSUE_AGENT_MODEL"] = str(model or "auto")
    env["ISSUE_AGENT_MARKER"] = marker or DEFAULT_MARKER
    try:
        subprocess.run(
            ["bash", REPORT_SH, str(issue), phase, message],
            cwd=repo_dir, env=env, timeout=60,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        log("report_error", run_id=run_id, phase=phase, issue=issue)


# --------------------------------------------------------------------------
# Ledger (dedupe + cooldown + run history)
# --------------------------------------------------------------------------

class Ledger:
    def __init__(self, path):
        self.path = path
        self.data = {"deliveries": {}, "issue_last_run": {}, "runs": []}
        self.lock = threading.Lock()
        self._load()

    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            for k in ("deliveries", "issue_last_run", "runs"):
                if k in d:
                    self.data[k] = d[k]
        except (OSError, ValueError):
            pass

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.data, f)
            os.replace(tmp, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass  # file must exist for chmod; replace() already persisted it
        except OSError as e:
            log("ledger_save_error", error=repr(e))

    def _log_corrupt(self, where, corrupt, limit=3):
        """Report malformed ledger timestamps without dropping the event."""
        for key, val in corrupt[:limit]:
            log("ledger_corrupt_entry", where=where, key=str(key)[:80],
                value_type=type(val).__name__, value_repr=repr(val)[:80],
                count=len(corrupt))

    def seen_delivery(self, did):
        with self.lock:
            seen = did in self.data["deliveries"]
            # prune: keep 7 days max; malformed timestamps are dropped, not fatal
            cutoff = now_ts() - 7 * 86400
            kept, corrupt = prune_older(self.data["deliveries"], cutoff)
            self._log_corrupt("deliveries", corrupt)
            self.data["deliveries"] = kept
            if not seen and did:
                self.data["deliveries"][did] = now_ts()
            self._save()
            return seen

    def last_run(self, key):
        with self.lock:
            return coerce_timestamp(
                self.data["issue_last_run"].get(key)) or 0.0

    def mark_run(self, key):
        with self.lock:
            self.data["issue_last_run"][key] = now_ts()
            cutoff = now_ts() - 14 * 86400
            kept, corrupt = prune_older(self.data["issue_last_run"], cutoff)
            self._log_corrupt("issue_last_run", corrupt)
            self.data["issue_last_run"] = kept
            self._save()

    def runs_in_last_hour(self):
        cutoff = now_ts() - 3600
        with self.lock:
            n = 0
            for r in self.data["runs"]:
                try:
                    ts = coerce_timestamp(r.get("ts_epoch"))
                    if ts is None:  # legacy entry: no epoch field
                        ts = coerce_timestamp(r.get("ts"))
                    if ts is not None and ts >= cutoff:
                        n += 1
                except Exception:
                    continue  # malformed entry: never crash the handler
            return n

    def record_run(self, rec):
        with self.lock:
            self.data["runs"].append(rec)
            self.data["runs"] = self.data["runs"][-300:]
            self._save()

    def next_run_id(self):
        with self.lock:
            return len(self.data["runs"]) + 1


# --------------------------------------------------------------------------
# smee.io SSE stream
# --------------------------------------------------------------------------

def sse_frames(resp):
    """Yield frames (lists of raw SSE lines) from an HTTP response stream."""
    buf = []
    for raw in resp:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        line = raw.rstrip("\r\n")
        if not line:  # blank line = frame boundary
            if buf:
                yield buf
                buf = []
        elif not line.startswith(":"):  # ignore SSE comments/keepalive
            buf.append(line)
    if buf:
        yield buf


def parse_frame(lines):
    event, data = None, []
    for line in lines:
        if line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data.append(line[len("data:"):].lstrip())
    if data:
        return event, "\n".join(data)
    return event, None


class SmeeStream:
    def __init__(self, url, handler, idle_timeout=120, alert_after_s=300):
        self.url = url
        self.handler = handler
        self.idle_timeout = idle_timeout  # socket read timeout -> self-healing
        self.stopping = False
        self.alert_after_s = float(alert_after_s)
        self.last_healthy_ts = now_ts()  # last confirmed stream/delivery health
        self.down_since = None           # start of the current down stretch

    def _connect(self):
        parsed = urlparse(self.url)
        host = parsed.hostname
        port = parsed.port or 443
        path = parsed.path or "/"
        conn = http.client.HTTPSConnection(host, port, timeout=self.idle_timeout)
        conn.request("GET", path, headers={
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
            "User-Agent": "issue-agent-daemon/1.0",
        })
        resp = conn.getresponse()
        if resp.status != 200:
            try:
                resp.read()
            except Exception:
                pass
            conn.close()
            raise RuntimeError("smee GET %s -> HTTP %s" % (path, resp.status))
        return conn, resp

    def _mark_down(self):
        if self.down_since is None:
            self.down_since = now_ts()

    def _mark_recovered(self, opened_ts):
        """First successful open after a failed stretch: log the loss window
        (webhooks during the gap are permanently lost) and optionally
        notify() locally when the gap exceeded `missed_deliveries_alert_s`."""
        last_good = self.last_healthy_ts
        gap_s = round(opened_ts - last_good, 1)
        self.last_healthy_ts = opened_ts
        self.down_since = None
        window = "{f}→{t}".format(f=utc_iso(last_good), t=utc_iso(opened_ts))
        log("smee_recovered", gap_s=gap_s, missed_window=window,
            down_stretch_s=round(opened_ts - last_good, 1))
        if gap_s >= self.alert_after_s:
            notify("smee back after {m}m gap ({w}) — webhooks in window LOST".format(
                m=int(gap_s // 60), w=window))

    def run(self):
        backoff = 1.0
        while not self.stopping:
            try:
                conn, resp = self._connect()
            except Exception as e:
                log("smee_reconnect", error=repr(e), retry_in=backoff)
                self._mark_down()
                if self._sleep(backoff):
                    break
                backoff = min(backoff * 2, 60.0)
                continue
            backoff = 1.0
            if self.down_since is not None:
                self._mark_recovered(now_ts())
            else:
                self.last_healthy_ts = now_ts()
            log("smee_stream_open", url=self.url)
            try:
                for frame in sse_frames(resp):
                    if self.stopping:
                        break
                    event_name, data = parse_frame(frame)
                    if data is None:
                        continue
                    if event_name == "ready":
                        log("smee_ready")
                        continue
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        log("smee_bad_frame", event=event_name)
                        continue
                    if isinstance(obj, dict) and obj.get("x-github-event"):
                        self.last_healthy_ts = now_ts()  # deliverable frames flow
                        try:
                            self.handler(obj)
                        except Exception:
                            log("handler_error", event=obj.get("x-github-event"),
                                detail=repr(sys.exc_info()[1]))
            except Exception as e:
                log("smee_stream_error", error=repr(e))
                self._mark_down()
            try:
                conn.close()
            except Exception:
                pass
            if self.stopping:
                break
            log("smee_stream_closed", retry_in=1)
            if self._sleep(1.0):
                break

    def _sleep(self, secs):
        """Interruptible sleep. Returns True if stopping."""
        end = now_ts() + secs
        while not self.stopping and now_ts() < end:
            time.sleep(min(0.5, max(0.0, end - now_ts())))
        return self.stopping


# --------------------------------------------------------------------------
# Signature verification
# --------------------------------------------------------------------------

def signature_valid(secret, sig_header, body):
    """GitHub signs the exact bytes it sent. smee relays a already-parsed
    `body` object, so the original bytes are gone; try canonical
    re-serializations and accept only if one matches the HMAC."""
    if not secret:
        return True
    if not sig_header or not sig_header.lower().startswith("sha256="):
        return False
    want = sig_header.split("=", 1)[1].strip().lower()
    candidates = []
    if isinstance(body, str):
        candidates.append(body.encode("utf-8"))
        try:
            body = json.loads(body)
        except ValueError:
            body = None
    if isinstance(body, (dict, list)):
        for ensure_ascii in (False, True):
            for sort_keys in (False, True):
                candidates.append(json.dumps(
                    body, separators=(",", ":"),
                    ensure_ascii=ensure_ascii, sort_keys=sort_keys,
                ).encode("utf-8"))
    for cand in candidates:
        got = hmac.new(secret.encode("utf-8"), cand, hashlib.sha256).hexdigest()
        if hmac.compare_digest(got, want):
            return True
    return False


# --------------------------------------------------------------------------
# Prompt builder
# --------------------------------------------------------------------------

PROMPT_MAX = int(os.environ.get("ISSUE_AGENT_PROMPT_MAX", "60000"))


def _clip(text, limit=8000):
    text = (text or "").strip()
    if len(text) > limit:
        text = text[:limit] + "\n...(truncated)"
    return text


def build_prompt(cfg, ev, payload):
    issue = payload.get("issue") or {}
    comment = payload.get("comment") or {}
    num = issue.get("number", "?")
    title = _clip(issue.get("title", ""), 200)
    state = issue.get("state", "?")
    author = (payload.get("sender") or {}).get("login", "unknown")
    labels = ", ".join(l.get("name", "") for l in issue.get("labels") or []) or "none"
    assignees = ", ".join(a.get("login", "") for a in issue.get("assignees") or []) or "none"
    action = payload.get("action", ev)

    parts = [
        "You are the autonomous GitHub-issue agent for repo {repo}.".format(
            repo=ev["repo"]),
        "Triggered by a webhook (unattended run): event={event} action={action}".format(
            event=ev.get("name", ev.get("event", "unknown")), action=action),
        "",
        "ISSUE #{num} \"{title}\"".format(num=num, title=title),
        "state={state} | author={author} | labels={labels} | assignees={assignees}".format(
            state=state, author=author, labels=labels, assignees=assignees),
        "",
        "--- ISSUE BODY ---",
        _clip(issue.get("body")),
    ]
    if comment:
        cand = (comment.get("user") or {}).get("login", "unknown")
        parts += [
            "",
            "--- TRIGGERING COMMENT BY {cand} ---".format(cand=cand),
            _clip(comment.get("body")),
        ]
    marker = cfg.get("marker", DEFAULT_MARKER)
    report_sh = REPORT_SH
    parts += [
        "",
        "YOUR JOB (fully autonomous, unattended; cwd is the repo checkout):",
        "1. Verify the repo state first (git status); if mid-rebase/dirty beyond repair, go to step 4 with a summary.",
        "2. SHIP IT — zero-human-review factory; work must land on the default branch.",
        "   'Completely shipped' = merged, AND — when this repository has a release path — its documented release published (tag + artifacts), AND — when it has a deploy/CD path — the released rev deployed and live-verified. Close the issue only then.",
        "   a. branch agent/issue-{num}; minimal focused change; commit referencing '#{num}'; never commit straight to the default branch;".format(num=num),
        "   b. first determine the repo's delivery contract (AGENTS.md / README / justfile / `scripts/release.sh` / `.github/workflows/release.yml` / a deploy workflow or target): is there a release step, and is there a deploy/CD step beyond it? Push the branch + open the PR with a body containing 'Refs #{num}'. Use 'Closes #{num}' instead ONLY when the repo has no release path (so the merge closes the issue);".format(num=num),
        "   c. watch CI in bounded windows only: `timeout 1200 gh run watch <run-id> -R <repo> --exit-status` (20-min cap; get the run-id from `gh run list --limit 5`); when a window ends, re-check `gh pr checks <pr>` — if anything fails, fix on the same branch, push, re-watch (iterate); NEVER run `gh pr checks <pr> --watch` or any other unbounded/multi-minute inline watch or `sleep` (anything over 60s in the foreground is forbidden);",
        "   d. when all green: `gh pr merge <pr> --squash --delete-branch`; on conflicts: `git fetch origin && git rebase origin/<default>` then push and retry;",
        "   e. after merge:",
        "      - no release path: the merge IS the shipment — verify `gh issue view {num} --json state` is closed; if not, `gh issue close {num} -c \"landed via PR <pr>\"`.".format(num=num),
        "      - release path but NO deploy/CD (tagged artifact / app download; e.g. `scripts/release.sh` + a release workflow, with no deploy target): after merge, run the documented release, watch the release workflow to green, verify the tag and release artifacts exist, then close the issue with a shipping summary: PR, merge sha, release tag, release run id, artifact check.".format(num=num),
        "      - release AND deploy/CD (a deploy workflow or live service target): do NOT close on the merge. Run the documented release, watch the deploy/CD run to green, verify the RELEASED rev is live (the running service shows the shipped behavior), then close the issue with a shipping summary: PR, merge sha, release tag, deploy/CD run id, and the live verification.".format(num=num),
        "   A run without a merged PR is unfinished (unless step 4 applies); in a repo with a release or deploy path, a merged but unreleased (or released-but-not-live when it deploys) run is ALSO unfinished — post a summary saying exactly that and leave the issue open.",
        "3. Visibility (the user is watching the issue):",
        "   bash {rp} {num} progress \"<one-liner>\"    # ~once per phase: implementing / CI / merging; use at most 4".format(rp=report_sh, num=num),
        "   bash {rp} {num} summary \"<final summary>\" # ALWAYS the last action: what shipped (PR / merge / release / live) or why nothing, and next steps".format(rp=report_sh, num=num),
        "   The reporter formats the comment and appends the anti-loop marker. NEVER add issue comments via raw gh; `gh pr create`/`gh pr merge` are fine.",
        "   Heartbeat duty: while waiting on CI, releases, or logs for more than ~10 minutes, post a one-line progress comment roughly every 10 minutes with the elapsed time and what you are waiting on (e.g. \"~20m in, still waiting on run <id> CI\"). Bounded watch windows are waiting activity — never sit silent through them. Heartbeats count toward the progress budget (max 4 total).",
        "4. If not actionable: post exactly one 'summary' comment with your analysis and recommendation; no code changes, no PR.",
        "",
        "HARD LIMITS: only work in this repository; no edits to secrets, CI configs or GitHub Actions workflows; comments only via the reporter (max 4 progress + exactly 1 summary); never edit or reply to existing comments; never push anything to the default branch except through YOUR verified PR merge; close the issue only when it is completely shipped (merged; released when the repo has a release path; deployed and live-verified when it has a deploy/CD path); never close on partial work; never reopen issues; no new labels; never touch anything outside this repo.",
        "For minor update events (edited/labeled/assigned), if the situation hasn't materially changed, exit after one summary saying exactly that.",
        "Be terse and factual. Do not narrate this prompt.",
    ]
    prompt = "\n".join(parts)
    if len(prompt) > PROMPT_MAX:
        prompt = prompt[:PROMPT_MAX] + "\n...(prompt truncated)"
    return prompt, num, title


# --------------------------------------------------------------------------
# Agent runner
# --------------------------------------------------------------------------

class Runner:
    def __init__(self, cfg, ledger):
        self.cfg = cfg
        self.ledger = ledger
        self.q = queue.Queue()
        self.inflight = None  # current in-flight run dict (or None)
        self._login = None
        self._next_run_id = self._seed_next_run_id()
        self.thread = threading.Thread(target=self._loop, name="runner")
        self.thread.daemon = True
        self.dog = threading.Thread(target=self._watchdog, name="watchdog")
        self.dog.daemon = True

    def _seed_next_run_id(self):
        """Resume the run-id counter above the highest recorded run.

        Historical bug: next_run_id() = len(runs)+1 assigned the SAME id to
        several queued jobs before any of them finished (the 2026-12-08 log
        shows four run_started rows all tagged run_id=1). Ids must be unique
        the moment a job is queued, not when it later records a run.
        """
        try:
            with self.ledger.lock:
                ids = [r.get("run_id") for r in self.ledger.data["runs"]]
            nums = [float(x) for x in ids
                    if isinstance(x, (int, float)) and not isinstance(x, bool)]
            return int(max(nums)) + 1 if nums else self.ledger.next_run_id()
        except Exception:
            return 1

    def start(self):
        self.thread.start()
        self.dog.start()

    def _watchdog(self):
        """Soft elapsed-activity guard thread (log-only, never kills)."""
        while not SHUTDOWN:
            time.sleep(30)
            self._watchdog_tick()

    def _watchdog_tick(self):
        inf = self.inflight
        if not inf or SHUTDOWN:
            return
        try:
            minutes = int((now_ts() - inf["started_ts"]) // 60)
            if minutes >= 10 and minutes - inf.get("warned_min", 0) >= 10:
                inf["warned_min"] = minutes
                log("run_elapsed_warning", run_id=inf["run_id"],
                    repo=inf["repo"], issue=inf["num"], minutes=minutes)
        except Exception:
            pass

    def enqueue(self, job):
        limit = int(self.cfg.get("max_pending_queue", 12))
        if self.q.qsize() >= limit:
            log("queue_full_drop", repo=job["repo"], issue=job["num"])
            return False
        job["run_id_hint"] = self._next_run_id
        self._next_run_id += 1
        self.q.put(job)
        return True

    def _agent_login(self):
        """Workspace login for assignment; config first, then `gh api user`."""
        if self._login:
            return self._login
        conf = str(self.cfg.get("agent_login") or "").strip()
        if conf:
            self._login = conf
            return self._login
        try:
            p = subprocess.run(["gh", "api", "user", "--jq", ".login"],
                               capture_output=True, text=True, timeout=20)
            self._login = (p.stdout or "").strip() if p.returncode == 0 else None
        except Exception:
            self._login = None
        return self._login

    def _gh_issue_edit(self, repo, num, flags, warn_kind):
        """Warn-only `gh issue edit`; a missing label/assignee on a repo
        (422) must never fail the run path."""
        try:
            p = subprocess.run(
                ["gh", "issue", "edit", str(num), "-R", repo] + flags,
                capture_output=True, text=True, timeout=45)
            if p.returncode != 0:
                log(warn_kind, repo=repo, issue=num,
                    detail=(p.stderr or "").strip()[:200])
            return p.returncode == 0
        except Exception as e:
            log(warn_kind, repo=repo, issue=num, detail=repr(e)[:200])
            return False

    def assignment_apply(self, job):
        label = str(self.cfg.get("agent_run_label") or "agent-run")
        flags = ["--add-label", label]
        login = self._agent_login()
        if login:
            flags += ["--add-assignee", login]
        ok = self._gh_issue_edit(job["repo"], job["num"], flags,
                                 "label_apply_failed")
        job["_assignment_applied"] = ok
        return ok

    def assignment_cleanup(self, job):
        try:
            if not job.get("_assignment_applied"):
                return  # nothing was applied; removal would only warn-spam
            label = str(self.cfg.get("agent_run_label") or "agent-run")
            flags = ["--remove-label", label]
            login = self._agent_login()
            if login:
                flags += ["--remove-assignee", login]
            self._gh_issue_edit(job["repo"], job["num"], flags,
                                "label_cleanup_failed")
        except Exception as e:
            log("label_cleanup_failed", repo=job.get("repo"),
                issue=job.get("num"), detail=repr(e)[:200])

    def _loop(self):
        while not SHUTDOWN:
            try:
                job = self.q.get(timeout=1.0)
            except queue.Empty:
                continue
            if job is None:
                return
            try:
                self._run_chain(job)
            except Exception:
                log("runner_crash", repo=job.get("repo"), detail=repr(sys.exc_info()[1]))
            finally:
                # try/finally semantics: a crashed run must never leave the
                # agent-run label / assignee stuck on the issue
                self.inflight = None
                self.assignment_cleanup(job)

    def _run_chain(self, job):
        t0 = now_ts()  # run start (the queue->finish span is reported separately)
        chain = list(self.cfg.get("model_chain") or [])
        if not chain:
            chain = [None]  # opencode default model
        display_names = [m if m else "opencode-default" for m in chain]

        run_id = job.get("run_id_hint") or self.ledger.next_run_id()
        slug = job["repo"].split("/")[-1]
        tag = "{ts}-run{run_id}-{slug}-i{num}".format(
            ts=datetime.utcnow().strftime("%Y%m%dT%H%M%SZ"),
            run_id=run_id, slug=slug, num=job["num"])
        job["run_id_hint"] = run_id
        log_path = os.path.join(LOG_DIR, "runs", tag + ".log")
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        repo_dir = self.cfg["repos"][job["repo"]]
        marker = self.cfg.get("marker", DEFAULT_MARKER)
        wt = "issue-{num}-{t}".format(
            num=job["num"], t=datetime.utcnow().strftime("%y%m%d%H%M%S"))

        notify("Run {r}: {repo} #{n}".format(r=run_id, repo=slug, n=job["num"]))
        log("run_started", run_id=run_id, repo=job["repo"], issue=job["num"],
            event=job["event"], action=job["action"], models=chain, log=log_path)
        # assignment visibility: label + assignee go on BEFORE the public
        # start comment; any apply failure is warn-only
        self.assignment_apply(job)
        self.inflight = {
            "run_id": run_id, "repo": job["repo"], "num": job["num"],
            "event": job["event"], "action": job["action"],
            "started_ts": now_ts(), "warned_min": 0,
        }
        try:
            report(repo_dir, job["num"], run_id, display_names[0], "start",
                   "Picked up `{event}/{action}` · working in isolated worktree `{wt}` · "
                   "transcript `issue-agent/logs/runs/{tag}` (local)".format(
                       event=job["event"], action=job["action"], wt=wt,
                       tag=tag + ".log"),
                   marker)

            tried, session, ok_model = [], None, None
            for idx, model in enumerate(chain):
                rc, sid = self._spawn(job, model, log_path, wt)
                tried.append({"model": display_names[idx], "exit_code": rc})
                if rc == 0:
                    ok_model, session = model, sid
                    break
                log("model_retry", run_id=run_id, model=display_names[idx],
                    exit_code=rc)
                if idx < len(chain) - 1:
                    report(repo_dir, job["num"], run_id, display_names[idx], "warn",
                           "Model `{m}` failed (exit {rc}) — rerunning with next in chain: `{nxt}`.".format(
                               m=display_names[idx], rc=rc,
                               nxt=display_names[idx + 1]),
                           marker)

            status = "success" if ok_model else "failed"
            queued_s = round(t0 - job["enqueued_ts"], 1)
            ran_s = round(now_ts() - t0, 1)
            dur = round(now_ts() - job["enqueued_ts"], 1)
            if ok_model:
                summary_there = self._summary_posted(job, run_id)
                note = ("the agent's full analysis is in its `· summary` comment above."
                        if summary_there else
                        "⚠️ agent exited without a summary comment — inspect the transcript.")
                note += self._issue_closed_note(job)
                report(repo_dir, job["num"], run_id,
                       display_names[chain.index(ok_model)], "done",
                       "Run finished · {d} · session `{sid}`. {note}".format(
                           d=run_duration_text(queued_s, ran_s),
                           sid=session or "unknown", note=note),
                       marker)
            else:
                attempts = ", ".join(
                    "{m} (exit {rc})".format(m=t["model"], rc=t["exit_code"])
                    for t in tried)
                report(repo_dir, job["num"], run_id, "none", "fail",
                       "All models failed: {a}. No code or PR was produced — "
                       "see transcript `issue-agent/logs/runs/{log}` (local).".format(
                           a=attempts, log=tag + ".log"),
                       marker)
            self.ledger.record_run({
                "ts": utc_iso(), "ts_epoch": now_ts(), "run_id": run_id,
                "repo": job["repo"], "issue": job["num"], "event": job["event"],
                "action": job["action"], "status": status, "model": ok_model,
                "models_tried": tried, "session": session, "log": log_path,
                "duration_s": dur,
            })
            notify("Run {r} {s}".format(r=run_id, s=status))
            log("run_finished", run_id=run_id, status=status, model=ok_model,
                session=session, duration_s=dur)
        finally:
            self.inflight = None
            # assignment cleanup is done once, in the loop boundary's finally

    def _issue_closed_note(self, job):
        """Post-run lifecycle assertion for the factory workflow."""
        try:
            p = subprocess.run(
                ["gh", "api", "repos/{r}/issues/{n}".format(
                    r=job["repo"], n=job["num"])],
                capture_output=True, text=True, timeout=30)
            data = json.loads(p.stdout or "{}")
            state = (data.get("state") or "?").lower()
            if state == "closed":
                return " · issue closed ✅"
            return " · issue still open (ok only for analysis-only runs) ⚠️"
        except Exception:
            return ""

    def _summary_posted(self, job, run_id):
        """True if the agent posted its '· summary' comment for run_id."""
        try:
            p = subprocess.run(
                ["gh", "api", "repos/{r}/issues/{n}/comments?per_page=50".format(
                    r=job["repo"], n=job["num"])],
                capture_output=True, text=True, timeout=30)
            comments = json.loads(p.stdout or "[]")
        except Exception:
            return False
        needle = "· run {id} ·".format(id=run_id)
        for c in comments:
            body = (c.get("body") or "") if isinstance(c, dict) else ""
            if needle in body and "· summary" in body:
                return True
        return False

    def _spawn(self, job, model, log_path, wt):
        cfg = self.cfg
        repo_dir = cfg["repos"][job["repo"]]
        marker = cfg.get("marker", "<!-- issue-agent:autonomous-run -->")
        prompt, num, title = build_prompt(cfg, job, job["payload"])

        oc = cfg.get("opencode_path") or shutil_or(OPCODE_FALLBACK)
        cmd = [oc, "run", "--auto", "--archived", "--format", "json",
               "--worktree", wt,
               "--title", "agent {repo} #{n}".format(repo=job["repo"], n=num)]
        if model:
            cmd += ["-m", model]
        cmd.append(prompt)

        env = os.environ.copy()
        env["PATH"] = os.path.dirname(oc) + os.pathsep + env.get("PATH", "")
        env["ISSUE_AGENT_MARKER"] = marker
        env["ISSUE_AGENT_RUN_ID"] = str(job.get("run_id_hint", 0))
        env["ISSUE_AGENT_MODEL"] = str(model or "auto")

        timeout_min = float(cfg.get("agent_timeout_minutes", 40))
        t0 = now_ts()
        header = ("# run {} repo {} issue #{} event {} action {} model {}\n".format(
            job.get("run_id_hint", ""), job["repo"], num, job["event"], job["action"], model))
        with open(log_path, "a") as lf:
            lf.write(header)
            lf.flush()
            p = subprocess.Popen(
                cmd, cwd=repo_dir, env=env,
                stdout=lf, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True)
            rc = None
            deadline = t0 + timeout_min * 60
            while True:
                if SHUTDOWN:
                    break
                time.sleep(min(2.0, SHUTDOWN_CHECK))
                rc = p.poll()
                if rc is not None:
                    break
                if now_ts() > deadline:
                    log("agent_timeout", repo=job["repo"], issue=num,
                        timeout_min=timeout_min)
                    try:
                        os.killpg(os.getpgid(p.pid), 15)
                        time.sleep(3)
                        if p.poll() is None:
                            os.killpg(os.getpgid(p.pid), 9)
                    except Exception:
                        pass
                    rc = 124
                    break
            if rc is None:
                rc = p.wait()

        session = None
        try:
            with open(log_path, "r") as f:
                raw = f.read()[-20000:]
            for line in reversed(raw.splitlines()):
                s = line.strip()
                if s.startswith("{"):
                    try:
                        o = json.loads(s)
                        if isinstance(o, dict):
                            for key in ("sessionID", "session_id", "id"):
                                sidv = o.get(key)
                                if isinstance(sidv, str) and sidv.startswith("ses"):
                                    session = sidv
                                    break
                            if session or o.get("type"):
                                break
                    except ValueError:
                        continue
        except OSError:
            pass
        log("agent_exit", repo=job["repo"], issue=num, model=model,
            exit_code=rc, duration_s=round(now_ts() - t0, 1), session=session)
        return rc, session


def shutil_or(path):
    found = os.path.expanduser(path)
    return found if os.path.exists(found) else (shutil.which("opencode") or path)


SHUTDOWN = False
SHUTDOWN_CHECK = 2.0


# --------------------------------------------------------------------------
# Webhook handler
# --------------------------------------------------------------------------

class EventHandler:
    def __init__(self, cfg, ledger, runner):
        self.cfg = cfg
        self.ledger = ledger
        self.runner = runner

    def handle(self, frame):
        ev = str(frame.get("x-github-event") or "").lower()
        delivery = frame.get("x-github-delivery") or ""
        sig = frame.get("x-hub-signature-256") or ""
        body = frame.get("body")

        body_obj = body if isinstance(body, dict) else None
        if body_obj is None:
            try:
                body_obj = json.loads(body)
            except (ValueError, TypeError):
                body_obj = None

        if ev == "ping":
            repo = (body_obj or {}).get("repository", {}).get("full_name", "?")
            zen = (body_obj or {}).get("zen", "")
            log("ping", repo=repo, zen=zen, delivery=delivery)
            notify("Webhook OK: " + repo)
            return

        log("event_seen", event=ev, delivery=delivery, signature=bool(sig))

        if not signature_valid(
                self.cfg.get("hook_secret", ""), sig, body):
            log("rejected", event=ev, delivery=delivery,
                reason="hmac_signature_mismatch")
            return

        if delivery and self.ledger.seen_delivery(delivery):
            log("skipped", event=ev, delivery=delivery, reason="duplicate_delivery")
            return

        repo_full = (body_obj or {}).get("repository", {}).get("full_name")
        if repo_full not in (self.cfg.get("repos") or {}):
            log("skipped", event=ev, delivery=delivery,
                repo=repo_full, reason="repo_not_watched")
            return

        action = (body_obj or {}).get("action")
        allowed = (self.cfg.get("events") or {}).get(ev) or ([] if ev == "issues" or ev == "issue_comment" else None)
        if allowed is None or (allowed and action not in allowed):
            log("skipped", event=ev, delivery=delivery, repo=repo_full,
                action=action, reason="action_not_subscribed")
            return

        issue = (body_obj or {}).get("issue") or {}
        num = issue.get("number")

        marker = self.cfg.get("marker", "<!-- issue-agent:autonomous-run -->")
        if ev == "issue_comment":
            cbody = ((body_obj or {}).get("comment") or {}).get("body") or ""
            if marker in cbody:
                log("skipped", event=ev, delivery=delivery, repo=repo_full,
                    issue=num, reason="agent_self_comment")
                return

        # The runner's own bookkeeping edits — adding the agent-run label and
        # assigning the agent login at run start — emit issues/labeled and
        # issues/assigned webhooks. Those actions are subscribed, so without
        # this guard every run re-queues itself (cooldown/cap only slow the
        # feedback loop; the queue fills with no-op re-runs). Skip the
        # daemon's own events only — a user-initiated label/assignment on any
        # other label/login still triggers normally.
        if ev == "issues":
            agent_label = str(self.cfg.get("agent_run_label") or "agent-run")
            if action == "labeled":
                label = ((body_obj or {}).get("label") or {}).get("name")
                if label == agent_label:
                    log("skipped", event=ev, delivery=delivery,
                        repo=repo_full, issue=num, action=action,
                        reason="agent_self_event")
                    return
            elif action == "assigned":
                login = self.runner._agent_login() if self.runner else None
                assignee = ((body_obj or {}).get("assignee") or {}).get("login")
                if login and assignee == login:
                    log("skipped", event=ev, delivery=delivery,
                        repo=repo_full, issue=num, action=action,
                        reason="agent_self_event")
                    return

        noop = ((self.cfg.get("noop_actions") or {}).get(ev) or [])
        if action in noop:
            log("notify_only", event=ev, delivery=delivery, repo=repo_full,
                issue=num, action=action)
            return

        key = "{repo}#{num}".format(repo=repo_full, num=num)
        cd = float(self.cfg.get("cooldown_seconds", 420))
        last = self.ledger.last_run(key)
        if now_ts() - last < cd:
            log("skipped", event=ev, delivery=delivery, repo=repo_full,
                issue=num, action=action, reason="cooldown",
                remaining_s=round(cd - (now_ts() - last), 1))
            return

        cap = int(self.cfg.get("max_runs_per_hour", 10))
        if self.ledger.runs_in_last_hour() >= cap:
            log("skipped", event=ev, delivery=delivery, repo=repo_full,
                issue=num, reason="hourly_cap", cap=cap)
            return

        if num is None:
            log("skipped", event=ev, reason="no_issue_number")
            return

        job = {
            "repo": repo_full, "num": num, "event": ev, "action": action,
            "delivery": delivery, "payload": body_obj or {},
            "enqueued_ts": now_ts(),
        }
        self.ledger.mark_run(key)
        if self.runner.enqueue(job):
            log("queued", event=ev, repo=repo_full, issue=num, action=action,
                delivery=delivery, queue_size=self.runner.q.qsize(),
                run_id=job.get("run_id_hint"))
            # D1: visible acknowledgment on the issue. The daemon marker
            # (same convention as the "start" report) must be present BEFORE
            # the comment is posted so the agent never re-consumes it.
            try:
                model_display = (self.cfg.get("model_chain") or [None])[0] \
                    or "opencode-default"
                report(self.cfg["repos"][repo_full], num,
                       job.get("run_id_hint"), model_display, "queued",
                       self._queue_ack_message(job),
                       self.cfg.get("marker", DEFAULT_MARKER))
            except Exception as e:
                log("queue_ack_error", repo=repo_full, issue=num,
                    detail=repr(e)[:200])

    def _queue_ack_message(self, job):
        pos = self.runner.q.qsize()
        inf = self.runner.inflight
        if inf:
            current = "run {r} on {repo}#{n} · elapsed ~{m}m".format(
                r=inf["run_id"], repo=str(inf["repo"]).split("/")[-1],
                n=inf["num"], m=int((now_ts() - inf["started_ts"]) // 60))
        else:
            current = "idle"
        return ("Queued `{event}/{action}` · position {pos} in queue · "
                "current: {cur} · your run starts when the current one "
                "exits.").format(
            event=job["event"], action=job["action"], pos=pos, cur=current)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def _sigterm(signum, frame_):
    global SHUTDOWN
    SHUTDOWN = True
    log("shutdown_signal", signal=signum)
    # give threads no long grace; unattended agent run dies with the daemon
    os._exit(0)


def main():
    global SHUTDOWN
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        log("fatal", error="config.json missing or invalid: {!r}".format(e),
            hint="run setup.py first")
        sys.exit(1)

    signal.signal(signal.SIGTERM, _sigterm)
    signal.signal(signal.SIGINT, _sigterm)

    # normalize repo paths ("~/..." -> absolute)
    for repo, path in list((cfg.get("repos") or {}).items()):
        cfg["repos"][repo] = os.path.expanduser(str(path))

    # launchd gives us a bare PATH (/usr/bin:...) — the reporter and the
    # spawned agents need gh + opencode, so widen it here, once.
    env_path = os.environ.get("PATH", "")
    if "/opt/homebrew/bin" not in env_path:
        os.environ["PATH"] = (
            "/opt/homebrew/bin:/usr/local/bin:" + env_path)
    log("startup_env", path=os.environ["PATH"])

    ledger = Ledger(LEDGER_PATH)
    runner = Runner(cfg, ledger)
    runner.start()
    handler = EventHandler(cfg, ledger, runner)
    log("started", version=1, repos=len(cfg.get("repos") or {}),
        model_chain=cfg.get("model_chain"), pid=os.getpid())
    SmeeStream(cfg["smee_url"], handler.handle,
               alert_after_s=float(cfg.get("missed_deliveries_alert_s", 300))
               ).run()
    log("stopped")


if __name__ == "__main__":
    main()
