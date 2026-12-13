#!/usr/bin/env python3
"""Feature records: config, front-matter parsing, validation, index rendering.

Standard library only. Shared by scripts/check_feature_record.py and
scripts/gen_capabilities.py; portable to any repository that ships
docs/features/config.yml.
"""
import datetime
import fnmatch
import os
import re
import subprocess
import sys

STATUSES = ("shipped", "partial", "reverted")
REQUIRED_FIELDS = ("issue", "pr", "area", "status", "date")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RECORD_RE = re.compile(r"^(?P<issue>\d+)-(?P<slug>[a-z0-9][a-z0-9-]*)\.md$")
MAX_BODY_LINES = 15


def _scalar_list(value):
    """Parse `[a, b]` YAML flow lists (the only shape the config uses)."""
    value = value.strip()
    if not (value.startswith("[") and value.endswith("]")):
        return None
    inner = value[1:-1].strip()
    if not inner:
        return []
    out = []
    for part in inner.split(","):
        item = part.strip().strip('"').strip("'")
        if item:
            out.append(item)
    return out


def load_config(root):
    """Read docs/features/config.yml (list-only subset; no PyYAML)."""
    path = os.path.join(root, "docs", "features", "config.yml")
    data = {"areas": [], "product_paths": [], "exempt_paths": []}
    if not os.path.isfile(path):
        return data
    current = None
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            if not line.startswith((" ", "\t")) and ":" in line:
                key, _, rest = line.partition(":")
                key = key.strip()
                rest = rest.strip()
                if key in data:
                    flow = _scalar_list(rest)
                    data[key] = flow if flow is not None else []
                    current = None if flow is not None else key
                else:
                    current = None
            elif current and line.strip().startswith("-"):
                item = line.strip()[1:].strip().strip('"').strip("'")
                if item:
                    data[current].append(item)
    return data


def parse_front_matter(text):
    """Return (meta dict, body lines). Front matter must open and close with ---."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, lines
    meta = {}
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
        key, sep, value = lines[i].partition(":")
        if sep and key.strip():
            meta[key.strip()] = value.strip()
    if end is None:
        return {}, lines
    return meta, lines[end + 1:]


def record_title(body_lines):
    for line in body_lines:
        if line.strip().startswith("# "):
            return line.strip()[2:].strip()
    return ""


def validate_record(meta, body_lines, filename, config):
    """Return a list of human-readable validation errors (empty = valid)."""
    errors = []
    for field in REQUIRED_FIELDS:
        if not str(meta.get(field, "")).strip():
            errors.append("missing front-matter field: %s" % field)
    for field in ("issue", "pr"):
        value = str(meta.get(field, "")).strip()
        if value and not value.isdigit():
            errors.append("%s must be an integer, got %r" % (field, value))
    area = str(meta.get("area", "")).strip()
    if area and area not in config.get("areas", []):
        errors.append("area %r is not one of %s" % (area, config.get("areas", [])))
    status = str(meta.get("status", "")).strip()
    if status and status not in STATUSES:
        errors.append("status %r is not one of %s" % (status, list(STATUSES)))
    date = str(meta.get("date", "")).strip()
    if date:
        if not DATE_RE.match(date):
            errors.append("date must be YYYY-MM-DD, got %r" % date)
        else:
            try:
                datetime.date.fromisoformat(date)
            except ValueError:
                errors.append("date is not a real date: %r" % date)
    match = RECORD_RE.match(filename)
    if not match:
        errors.append("filename must be <issue>-<slug>.md (lowercase slug)")
    elif str(meta.get("issue", "")).strip() != match.group("issue"):
        errors.append("filename issue %s != front-matter issue %r"
                      % (match.group("issue"), meta.get("issue")))
    non_empty = [line for line in body_lines if line.strip()]
    if not non_empty:
        errors.append("empty body")
    if non_empty and not non_empty[0].startswith("# "):
        errors.append("body must start with a '# <title>' heading")
    if len(non_empty) > MAX_BODY_LINES:
        errors.append("body is %d lines (max %d)" % (len(non_empty), MAX_BODY_LINES))
    return errors


def iter_records(root):
    """Yield validated-shape records: {path, meta, body, title, valid}."""
    features = os.path.join(root, "docs", "features")
    if not os.path.isdir(features):
        return []
    config = load_config(root)
    records = []
    for name in sorted(os.listdir(features)):
        if not name.endswith(".md") or name == "README.md":
            continue
        if not RECORD_RE.match(name):
            continue
        path = os.path.join(features, name)
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as fh:
            meta, body = parse_front_matter(fh.read())
        records.append({
            "path": path,
            "name": name,
            "meta": meta,
            "body": body,
            "title": record_title(body),
            "valid": not validate_record(meta, body, name, config),
        })
    return records


def repo_slug(root):
    """owner/repo from GITHUB_REPOSITORY or the git remote (stable in CI + local)."""
    env = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if env:
        return env
    try:
        out = subprocess.run(
            ["git", "-C", root, "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=10)
        url = (out.stdout or "").strip()
    except Exception:
        url = ""
    match = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?$", url)
    return match.group(1) if match else "owner/repo"


def render_capabilities(records, repo, config):
    """Render docs/capabilities.md from records (deterministic)."""
    valid = [r for r in records if r["valid"]]
    base = "https://github.com/%s" % repo

    def sort_key(r):
        m = r["meta"]
        return (m.get("date", ""), int(m.get("issue", 0) or 0))

    valid.sort(key=sort_key, reverse=True)
    counts = {"shipped": 0, "partial": 0, "reverted": 0}
    for r in valid:
        counts[r["meta"].get("status", "")] = counts.get(
            r["meta"].get("status", ""), 0) + 1

    out = [
        "# Capabilities",
        "",
        "_Generated by `scripts/gen_capabilities.py` from `docs/features/` — "
        "never edit by hand._",
        "",
        "**%d features** · shipped %d · partial %d · reverted %d"
        % (len(valid), counts.get("shipped", 0), counts.get("partial", 0),
           counts.get("reverted", 0)),
        "",
    ]
    # Render areas in config order; any record area outside the configured list
    # (validation rejects it) still appears at the end.
    ordered = list(config.get("areas", []))
    for r in valid:
        area = r["meta"].get("area", "")
        if area and area not in ordered:
            ordered.append(area)
    for area in ordered:
        rows = [r for r in valid if r["meta"].get("area", "") == area]
        if not rows:
            continue
        out.append("## %s (%d)" % (area, len(rows)))
        out.append("")
        out.append("| Issue | Title | Status | Date | PR |")
        out.append("| --- | --- | --- | --- | --- |")
        for r in rows:
            m = r["meta"]
            out.append("| [#%s](%s/issues/%s) | %s | %s | %s | [#%s](%s/pull/%s) |"
                       % (m["issue"], base, m["issue"], r["title"] or "-",
                          m["status"], m["date"], m["pr"], base, m["pr"]))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def is_product_path(name, config):
    """True when `name` is product code and not exempt."""
    if any(name == p or name.startswith(p.rstrip("/") + "/")
           for p in config.get("exempt_paths", [])):
        return False
    for pattern in config.get("product_paths", []):
        if pattern.endswith("/**"):
            if name.startswith(pattern[:-2]):
                return True
        elif pattern.endswith("*"):
            if fnmatch.fnmatchcase(name, pattern):
                return True
        elif name == pattern or name.startswith(pattern.rstrip("/") + "/"):
            return True
    return False


def new_feature_records(changed, root):
    """New record files among changed paths (existing docs/features/*.md)."""
    out = []
    for name in changed:
        if not name.startswith("docs/features/"):
            continue
        if "/_template/" in name or name.endswith("/README.md"):
            continue
        if not RECORD_RE.match(os.path.basename(name)):
            continue
        path = os.path.join(root, name)
        if os.path.isfile(path):
            out.append(path)
    return out


def main_cli(argv):
    """Shared CLI: check | index. Kept tiny so each entry script stays a line."""
    if not argv:
        print("usage: feature_records.py <check|index>", file=sys.stderr)
        return 2
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mode = argv[0]
    records = iter_records(root)
    if mode == "index":
        config = load_config(root)
        print(render_capabilities(records, repo_slug(root), config), end="")
        return 0
    if mode == "stats":
        invalid = [r for r in records if not r["valid"]]
        print("records: %d, invalid: %d" % (len(records), len(invalid)))
        return 1 if invalid else 0
    return 2


if __name__ == "__main__":
    sys.exit(main_cli(sys.argv[1:]))
