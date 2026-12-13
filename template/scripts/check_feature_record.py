#!/usr/bin/env python3
"""CI gate: a pull request that changes product code must add a feature record
(docs/features/<issue>-<slug>.md) or say `no-feature-record: <reason>` in its
description. Also fails when docs/capabilities.md is stale.

Standard library only. Portable: every project-specific value (areas, product
paths, exempt paths) lives in docs/features/config.yml.

    scripts/check_feature_record.py                       # in CI (reads the event)
    scripts/check_feature_record.py --changed-files f --body-file b   # local
    scripts/check_feature_record.py --self-test
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import feature_records as fr  # noqa: E402

OPT_OUT = "no-feature-record:"


def _run(cmd, timeout=60):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None


def changed_files_from_event(event, root):
    """Changed files for a pull_request event: API first, git fallback, else None."""
    pr = event.get("pull_request") or {}
    number = pr.get("number") or (event.get("issue") or {}).get("number")
    repo = (event.get("repository") or {}).get("full_name") \
        or os.environ.get("GITHUB_REPOSITORY")
    if number and repo:
        out = _run(["gh", "api", "--paginate",
                    "repos/%s/pulls/%s/files" % (repo, number),
                    "-q", ".[].filename"])
        if out is not None and out.returncode == 0:
            files = [line.strip() for line in out.stdout.splitlines() if line.strip()]
            if files:
                return files
    for base in (os.environ.get("GITHUB_BASE_SHA"),
                 (pr.get("base") or {}).get("sha")):
        if not base:
            continue
        out = _run(["git", "-C", root, "diff", "--name-only", base])
        if out is not None and out.returncode == 0:
            return [line.strip() for line in out.stdout.splitlines() if line.strip()]
    return None


def opt_out_reason(body):
    """A line that STARTS with the marker (never a checklist mention)."""
    for line in (body or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(OPT_OUT) and stripped[len(OPT_OUT):].strip():
            return stripped[len(OPT_OUT):].strip()
    return ""


def fail(*lines):
    for line in lines:
        print(line, file=sys.stderr)
    return 1


def validate_new_records(paths, config):
    errors = []
    for path in paths:
        name = os.path.basename(path)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                meta, body = fr.parse_front_matter(fh.read())
        except OSError as exc:
            errors.append("%s: cannot read (%s)" % (name, exc))
            continue
        for err in fr.validate_record(meta, body, name, config):
            errors.append("%s: %s" % (name, err))
    return errors


def check_index(root, records):
    """docs/capabilities.md must match the generated render."""
    target = os.path.join(root, "docs", "capabilities.md")
    config = fr.load_config(root)
    rendered = fr.render_capabilities(records, fr.repo_slug(root), config)
    try:
        with open(target, "r", encoding="utf-8") as fh:
            current = fh.read()
    except OSError:
        current = None
    if current != rendered:
        return fail("docs/capabilities.md is stale — run scripts/gen_capabilities.py")
    return 0


def self_test():
    """Tiny fixture: parser, validator, gate decisions, index drift."""
    import tempfile
    errors = []

    def expect(cond, msg):
        if not cond:
            errors.append(msg)

    meta, body = fr.parse_front_matter(
        "---\nissue: 1\npr: 2\narea: ui\nstatus: shipped\ndate: 2026-01-02\n"
        "---\n# Thing\nWhat changed.\n")
    expect(meta.get("issue") == "1", "front matter parse")
    expect(fr.record_title(body) == "Thing", "title parse")
    cfg = {"areas": ["ui", "docs"], "product_paths": ["src/"],
           "exempt_paths": ["docs/"]}
    expect(not fr.validate_record(meta, body, "1-thing.md", cfg), "valid record")
    bad = dict(meta, area="nope")
    expect(fr.validate_record(bad, body, "1-thing.md", cfg), "bad area rejected")
    expect(fr.is_product_path("src/app.py", cfg), "product path")
    expect(not fr.is_product_path("docs/features/1-thing.md", cfg), "exempt path")
    expect(opt_out_reason("Fixes stuff.\nno-feature-record: refactor only"),
           "opt-out parses")
    expect(not opt_out_reason("no-feature-record:\n"), "empty opt-out rejected")
    expect(not opt_out_reason("- [ ] no-feature-record: <reason>"),
           "a checklist mention is not an opt-out")

    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "docs", "features", "_template"))
        with open(os.path.join(tmp, "docs", "features", "config.yml"), "w") as fh:
            fh.write("areas: [ui]\nproduct_paths: [src/]\nexempt_paths: [docs/]\n")
        rec = os.path.join(tmp, "docs", "features", "3-thing.md")
        with open(rec, "w") as fh:
            fh.write("---\nissue: 3\npr: 4\narea: ui\nstatus: shipped\n"
                     "date: 2026-01-02\n---\n# Thing\nWhat changed.\n")
        recs = fr.iter_records(tmp)
        expect(len(recs) == 1 and recs[0]["valid"], "iter finds the record")
        rendered = fr.render_capabilities(recs, "o/r", {"areas": ["ui"]})
        expect("| [#3](https://github.com/o/r/issues/3) | Thing |" in rendered,
               "index row renders")
    for err in errors:
        print("SELFTEST FAIL: %s" % err, file=sys.stderr)
    if errors:
        return 1
    print("self-test ok")
    return 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=ROOT)
    parser.add_argument("--changed-files", help="file with one changed path per line")
    parser.add_argument("--body-file", help="PR description text")
    parser.add_argument("--body", help="PR description text (inline)")
    parser.add_argument("--event-path", help="GitHub event JSON path")
    parser.add_argument("--skip-index", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)

    if args.self_test:
        return self_test()

    config = fr.load_config(root)
    if not config.get("product_paths"):
        print("feature records: no product_paths configured — skipping")
        return 0

    if args.changed_files:
        with open(args.changed_files, "r", encoding="utf-8") as fh:
            changed = [line.strip() for line in fh if line.strip()]
        body = args.body or ""
        if args.body_file:
            with open(args.body_file, "r", encoding="utf-8") as fh:
                body = fh.read()
    else:
        event_path = args.event_path or os.environ.get("GITHUB_EVENT_PATH", "")
        if not event_path or not os.path.isfile(event_path):
            print("feature records: not a pull_request event — skipping")
            return 0
        with open(event_path, "r", encoding="utf-8") as fh:
            event = json.load(fh)
        if (event.get("pull_request") is None
                or os.environ.get("GITHUB_EVENT_NAME", "pull_request") != "pull_request"):
            print("feature records: not a pull_request event — skipping")
            return 0
        body = (event.get("pull_request") or {}).get("body") or ""
        changed = changed_files_from_event(event, root)
        if changed is None:
            return fail("feature records: could not determine the PR's changed files "
                        "(gh API and git diff both failed) — failing closed")

    product = [name for name in changed if fr.is_product_path(name, config)]
    if product:
        new_records = fr.new_feature_records(changed, root)
        if not new_records:
            reason = opt_out_reason(body)
            if not reason:
                return fail(
                    "feature records: this PR changes product code but adds no "
                    "docs/features/<issue>-<slug>.md record.",
                    "Add one (see docs/features/README.md) or put "
                    "`no-feature-record: <reason>` in the description.",
                    "Product files changed:",
                    *["  " + name for name in product])
            print("feature records: opted out — %s" % reason)
        else:
            errors = validate_new_records(new_records, config)
            if errors:
                return fail("feature records: invalid record(s):",
                            *["  " + err for err in errors])
            print("feature records: %d record(s) ok" % len(new_records))
    else:
        print("feature records: no product code changed — no record required")

    if not args.skip_index:
        return check_index(root, fr.iter_records(root))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
