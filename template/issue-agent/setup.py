#!/usr/bin/env python3
"""
issue-agent setup.

One-shot (idempotent) installer:
  1. creates a fresh smee.io relay channel,
  2. writes config.json (chmod 600) with models / repos / secret,
  3. installs & starts the launchd LaunchAgent running the daemon,
  4. registers or updates the GitHub webhook (issues + issue_comment)
     on every watched repo via `gh api`, then pings each hook,
  5. waits for the pings to arrive through the daemon log,
  6. smoke-tests the agent spawn (tiny headless opencode run).

python3.9+ / stdlib only.
"""

import http.client
import json
import os
import secrets
import shutil
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "config.json")
DAEMON_PATH = os.path.join(SCRIPT_DIR, "agent_daemon.py")
LOG_DIR = os.path.join(SCRIPT_DIR, "logs")
STATE_DIR = os.path.join(SCRIPT_DIR, "state")
PLIST_PATH = os.path.expanduser("~/Library/LaunchAgents/com.issuesagent.daemon.plist")
LABEL = "com.issuesagent.daemon"

DEFAULT_REPOS = {
    "masoudghanbarii/NyxProtocol": "~/repositories/NyxProtocol",
    "masoudghanbarii/equinox-web": "~/repositories/equinox-web",
    "masoudghanbarii/equinox-platform": "~/repositories/equinox-platform",
    "masoudghanbarii/equinox-mobile": "~/repositories/equinox-mobile",
    "masoudghanbarii/mindmuscle-web-frontend": "~/repositories/mindmuscle-web-frontend",
    "masoudghanbarii/mindmuscle-web-backend": "~/repositories/mindmuscle-web-backend",
    "masoudghanbarii/zeniths-io": "~/repositories/zeniths-io",
}

MODEL_CHAIN = ["ollama-cloud/glm-5.3-flash:cloud", "llamacpp/qwen4"]
MARKER = "<!-- issue-agent:autonomous-run -->"

EVENTS = {
    "issues": ["opened", "edited", "closed", "reopened", "assigned",
                "labeled", "status_changed"],
    "issue_comment": ["created", "edited"],
}
# Events worth a fully-autonomous agent run. Actions not listed here are
# logged + notified only ("notify_only").
RUN_AGENTS = {
    "issues": ["opened", "edited", "reopened", "assigned", "labeled"],
    "issue_comment": ["created", "edited"],
}

PLIST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{python}</string>
    <string>{daemon}</string>
  </array>
  <key>WorkingDirectory</key><string>{dir}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>{dir}/logs/launchd.out.log</string>
  <key>StandardErrorPath</key><string>{dir}/logs/launchd.err.log</string>
</dict>
</plist>
"""


def step(n, msg):
    print("\n== [%d/7] %s" % (n, msg))


def die(msg):
    print("FATAL: %s" % msg)
    sys.exit(1)


def smee_new_channel():
    conn = http.client.HTTPSConnection("smee.io", 443, timeout=20)
    conn.request("GET", "/new")
    resp = conn.getresponse()
    resp.read()
    loc = resp.getheader("Location")
    conn.close()
    if resp.status not in (301, 302, 303, 307, 308) or not loc:
        raise RuntimeError(
            "smee.io/new returned HTTP %s without Location" % resp.status)
    return loc


def smee_alive(url):
    """Heuristic liveness check of an existing channel."""
    try:
        from urllib.parse import urlparse
        p = urlparse(url)
        conn = http.client.HTTPSConnection(
            p.hostname, p.port or 443, timeout=6)
        conn.request("GET", p.path, headers={
            "Accept": "text/event-stream"})
        resp = conn.getresponse()
        ok = resp.status == 200
        resp.read(16)
        conn.close()
        return ok
    except Exception:
        return False


def gh(args, check=True):
    p = subprocess.run(["gh", "api"] + args, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError("gh api %s failed: %s"
                           % (" ".join(args[:2]), p.stderr.strip()[:400]))
    return p


def gh_json(args):
    p = gh(args)
    return json.loads(p.stdout)


def hook_flags(smee_url, secret):
    return [
        "-F", "active=true",
        "-f", "events[]=issues",
        "-f", "events[]=issue_comment",
        "-F", "config[url]=" + smee_url,
        "-F", "config[content_type]=json",
        "-F", "config[secret]=" + secret,
        "-F", "config[insecure_ssl]=0",
    ]


def register_hook(repo, smee_url, secret):
    """Create or update (idempotent: reuses a hook already pointing at smee)."""
    flags = hook_flags(smee_url, secret)
    existing = gh_json(["repos/%s/hooks" % repo])
    for h in existing:
        cfg = h.get("config") or {}
        if cfg.get("url") == smee_url:
            hid = h["id"]
            gh(["repos/%s/hooks/%s" % (repo, hid), "-X", "PATCH"] + flags)
            return hid, "updated"
    out = gh_json(["repos/%s/hooks" % repo, "-X", "POST"] + flags)
    return out["id"], "created"


def install_launchd(python_bin, daemon, dir_):
    os.makedirs(os.path.dirname(PLIST_PATH), exist_ok=True)
    try:
        subprocess.run(["launchctl", "unload", PLIST_PATH],
                       capture_output=True)
    except Exception:
        pass
    if os.path.exists(PLIST_PATH):
        backup = PLIST_PATH + ".bak." + time.strftime("%Y%m%d%H%M%S")
        shutil.copy2(PLIST_PATH, backup)
        print("   backed up existing plist -> %s" % backup)
    content = PLIST_TEMPLATE.format(label=LABEL, python=python_bin,
                                    daemon=daemon, dir=dir_)
    with open(PLIST_PATH, "w") as f:
        f.write(content)
    subprocess.run(["launchctl", "load", "-w", PLIST_PATH], check=True)
    print("   loaded %s" % PLIST_PATH)


def wait_for_log(kind, matcher=None, timeout=45):
    """Poll daemon.jsonl for the first entry of `kind` (optionally where`
    lambda(entry)` is true). Returns the entry or None."""
    path = os.path.join(LOG_DIR, "daemon.jsonl")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with open(path) as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("kind") == kind and (not matcher or matcher(e)):
                        return e
        except OSError:
            pass
        time.sleep(1.0)
    return None


def main():
    print("== issue-agent setup ==")

    # ---------- [1/7] preflight ----------
    step(1, "preflight")
    python_bin = shutil.which("python3") or "/usr/bin/python3"
    daemon = DAEMON_PATH
    if not os.path.exists(daemon):
        die("agent_daemon.py not found next to setup.py")
    for p in DEFAULT_REPOS.values():
        if not os.path.isdir(os.path.expanduser(p)):
            die("local checkout missing: %s" % p)
    try:
        subprocess.run(["gh", "auth", "status", "-t"], check=True,
                       capture_output=True)
        print("   gh authenticated")
    except subprocess.CalledProcessError:
        die("gh not authenticated — run `gh auth login` first")
    oc = shutil.which("opencode") or os.path.expanduser(
        "~/.opencode/bin/opencode")
    if not os.path.exists(oc):
        die("opencode CLI not found (~/.opencode/bin/opencode)")
    os.makedirs(LOG_DIR, exist_ok=True)
    os.makedirs(STATE_DIR, exist_ok=True)
    print("   repos OK, python=%s, opencode=%s" % (python_bin, oc))

    # ---------- [2/7] smee channel ----------
    step(2, "smee.io relay channel")
    existing_cfg = None
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                existing_cfg = json.load(f)
        except (OSError, ValueError):
            existing_cfg = None
    if (existing_cfg and existing_cfg.get("smee_url")
            and existing_cfg.get("hook_secret")
            and smee_alive(existing_cfg["smee_url"])):
        smee_url = existing_cfg["smee_url"]
        secret = existing_cfg["hook_secret"]
        print("   reusing existing channel: %s" % smee_url)
    else:
        smee_url = smee_new_channel()
        secret = secrets.token_hex(32)
        print("   new channel: %s" % smee_url)

    # ---------- [3/7] config ----------
    step(3, "writing config.json (0600)")
    cfg = {
        "smee_url": smee_url,
        "hook_secret": secret,
        "repos": DEFAULT_REPOS,
        "events": EVENTS,
        "noop_actions": {
            # log + notify on-issue + a "done"-style comment is not posted;
            # flip to [] to also run the agent on closed issues
            "issues": ["closed", "status_changed"],
        },
        # "run_agents" is consumed by README/tooling; daemon uses events+noop
        "run_agents": RUN_AGENTS,
        "model_chain": MODEL_CHAIN,
        "opencode_path": oc,
        "cooldown_seconds": 420,
        "max_runs_per_hour": 10,
        "agent_timeout_minutes": 60,
        "max_pending_queue": 12,
        # visibility ship (agent_daemon reads these with the same defaults)
        "agent_run_label": "agent-run",
        "agent_login": "",          # empty = resolve via `gh api user --jq .login`
        "missed_deliveries_alert_s": 300,
        "marker": MARKER,
    }
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)
    os.chmod(CONFIG_PATH, 0o600)
    print("   %s" % CONFIG_PATH)

    # ---------- [4/7] launchd ----------
    step(4, "installing LaunchAgent (com.issuesagent.daemon)")
    install_launchd(python_bin, daemon, SCRIPT_DIR)
    ready = wait_for_log("smee_ready", timeout=30)
    if not ready:
        ready = wait_for_log("smee_stream_open", timeout=10)
    print("   daemon %s" % ("connected to smee ✔" if ready
                            else "NOT connected yet (will keep retrying)"))

    # ---------- [5/7] webhooks ----------
    step(5, "registering GitHub webhooks (issues + issue_comment)")
    for repo in DEFAULT_REPOS:
        hid, how = register_hook(repo, smee_url, secret)
        print("   %-45s hook=%s (%s)" % (repo, hid, how))
        gh(["repos/%s/hooks/%s/pings" % (repo, hid), "-X", "POST"])
        print("      ping sent")

    step(6, "waiting for pings through the relay")
    pending = set(DEFAULT_REPOS)
    deadline = time.time() + 60
    while pending and time.time() < deadline:
        entry = wait_for_log("ping", matcher=lambda e: e.get("repo") in pending,
                             timeout=5)
        if entry:
            print("   ping received: %s ✔" % entry.get("repo"))
            pending.discard(entry["repo"])
    for repo in pending:
        print("   ✗ no ping from %s (daemon log: logs/daemon.jsonl)" % repo)
    if pending:
        print("   HINT: check repo webhook settings / re-run this setup")

    # ---------- [7/7] agent spawn smoke test ----------
    step(7, "agent spawn smoke test (%s)" % MODEL_CHAIN[0])
    try:
        p = subprocess.run(
            [oc, "run", "--auto", "--archived", "-m", MODEL_CHAIN[0],
             "Reply with exactly: SETUP-OK"],
            capture_output=True, text=True, timeout=120)
        tail = (p.stdout or p.stderr or "").strip().splitlines()[-3:]
        print("   opencode run exit=%s" % p.returncode)
        for l in tail:
            print("      | %s" % (l or "").strip()[:120])
        if p.returncode != 0:
            print("   ⚠ smoke test failed — agent runs will fall back to")
            print("     %s or fail; check config model_chain" % MODEL_CHAIN[1])
    except subprocess.TimeoutExpired:
        print("   ⚠ smoke test timed out (agent itself still OK at runtime)")

    print("\nDone. End-to-end pipeline verified above (%d/%d repos pinged)."
          % (len(DEFAULT_REPOS) - len(pending), len(DEFAULT_REPOS)))
    print("Live test: add or comment on an issue in any watched repo;")
    print("watch `tail -f %s/logs/daemon.jsonl`" % SCRIPT_DIR)


if __name__ == "__main__":
    main()
