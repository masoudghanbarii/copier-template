#!/usr/bin/env python3
"""Sync GitHub labels from labels.yml (stdlib-only; ruby YAML fallback).

Idempotent: creates missing labels, updates color/description where they differ,
never deletes. Needs an authenticated `gh` for anything but --validate.

Usage:
  python3 scripts/sync_labels.py                 # sync the current repo
  python3 scripts/sync_labels.py -R owner/name   # sync another repo
  python3 scripts/sync_labels.py --dry-run       # print the plan, change nothing
  python3 scripts/sync_labels.py --validate      # check labels.yml only (no gh)
  python3 scripts/sync_labels.py --file path.yml # use a different label file
"""
import argparse
import json
import os
import re
import subprocess
import sys

HEX = re.compile(r"^[0-9a-fA-F]{6}$")


def load_labels(path):
    """Parse labels.yml -> list of dicts; pyyaml if present, else ruby -ryaml."""
    text = open(path, "r").read()
    try:
        import yaml  # noqa
        return yaml.safe_load(text) or []
    except ModuleNotFoundError:
        pass
    out = subprocess.run(
        ["ruby", "-ryaml", "-rjson", "-e",
         "print JSON.generate(YAML.load(STDIN.read) || [])"],
        input=text, capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"{path}: cannot parse YAML: {out.stderr.strip()}")
    return json.loads(out.stdout)


def validate(labels):
    """Return a list of problems (empty = valid)."""
    err = []
    if not isinstance(labels, list) or not labels:
        return ["labels.yml must be a non-empty list"]
    seen = set()
    for i, lab in enumerate(labels):
        loc = f"labels[{i}]"
        if not isinstance(lab, dict):
            err.append(f"{loc}: must be a mapping")
            continue
        extra = set(lab) - {"name", "color", "description"}
        if extra:
            err.append(f"{loc}: unknown keys {sorted(extra)}")
        name, color, desc = lab.get("name"), lab.get("color"), lab.get("description", "")
        if not isinstance(name, str) or not name.strip() or len(name) > 50:
            err.append(f"{loc}: name must be a non-empty string of at most 50 chars")
            continue
        loc = f"label '{name}'"
        if name.lower() in seen:
            err.append(f"{loc}: duplicate name (GitHub names are case-insensitive)")
        seen.add(name.lower())
        if not isinstance(color, str) or not HEX.match(color):
            err.append(f"{loc}: color must be a 6-digit hex string without '#' (quote it in YAML)")
        if not isinstance(desc, str) or len(desc) > 100:
            err.append(f"{loc}: description must be a string of at most 100 chars")
    return err


def gh(*args, check=True):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check)


def sync(labels, repo, dry_run):
    repo_args = ["-R", repo] if repo else []
    out = gh("label", "list", *repo_args, "--limit", "1000",
             "--json", "name,color,description").stdout
    existing = {l["name"].lower(): l for l in json.loads(out)}
    created = updated = same = 0
    for lab in labels:
        name, color = lab["name"], str(lab["color"]).lower()
        desc = lab.get("description", "")
        cur = existing.get(name.lower())
        if cur is None:
            print(f"create  {name}  #{color}")
            if not dry_run:
                gh("label", "create", name, *repo_args, "--color", color, "--description", desc)
            created += 1
        elif cur["color"].lower() != color or (cur.get("description") or "") != desc:
            print(f"update  {name}  #{cur['color'].lower()} -> #{color}")
            if not dry_run:
                gh("label", "edit", cur["name"], *repo_args, "--name", name,
                   "--color", color, "--description", desc)
            updated += 1
        else:
            same += 1
    print(f"{'DRY RUN: ' if dry_run else ''}{created} created, {updated} updated, "
          f"{same} unchanged ({len(labels)} defined)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-R", "--repo", help="owner/name (default: current repo)")
    ap.add_argument("--file", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "labels.yml"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--validate", action="store_true", help="validate labels.yml only")
    a = ap.parse_args()
    labels = load_labels(a.file)
    problems = validate(labels)
    if problems:
        print("FAIL")
        for p in problems:
            print(f"  - {p}")
        return 1
    if a.validate:
        print(f"PASS ({len(labels)} labels)")
        return 0
    sync(labels, a.repo, a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
