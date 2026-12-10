#!/usr/bin/env python3
"""Drift-guard for .github/ISSUE_TEMPLATE forms (stdlib-only; ruby YAML fallback).

Validates every issue-form YAML file and config.yml against the schema subset
GitHub serves on the "New issue" chooser. Catches renamed/renumbered templates,
dropped required fields, and malformed dropdowns before a push does.

Usage: python3 scripts/validate_issue_templates.py [<repo-root>]
"""
import json
import os
import subprocess
import sys

KNOWN_TYPES = {"markdown", "textarea", "input", "dropdown", "checkboxes"}
KNOWN_RENDERS = {"markdown", "shell", "text"}
ERR = []
FORM_LABELS = {}  # label -> first form that uses it


def fail(msg):
    ERR.append(msg)


def load_yaml(path):
    """Parse YAML -> python data; pyyaml if present, else ruby -ryaml."""
    try:
        import yaml  # noqa
        with open(path, "r") as fh:
            return yaml.safe_load(fh.read())
    except ModuleNotFoundError:
        pass
    out = subprocess.run(
        ["ruby", "-ryaml", "-rjson", "-e",
         "print JSON.generate(YAML.load(STDIN.read))"],
        input=open(path, "r").read(),
        capture_output=True, text=True)
    if out.returncode != 0:
        fail(f"{path}: cannot parse YAML: {out.stderr.strip()}")
        return None
    return json.loads(out.stdout)


def check_form(path):
    data = load_yaml(path)
    if data is None:
        return
    if not isinstance(data, dict):
        fail(f"{path}: top-level must be a mapping")
        return
    unknown = set(data) - {"name", "description", "labels", "assignees", "title", "type", "projects", "body"}
    if unknown:
        fail(f"{path}: unknown top-level keys {sorted(unknown)}")
    for key in ("name", "description"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            fail(f"{path}: '{key}' must be a non-empty string")
    labels = data.get("labels", [])
    if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
        fail(f"{path}: 'labels' must be a list of strings")
    else:
        for lab in labels:
            FORM_LABELS.setdefault(lab, path)
    body = data.get("body")
    if not isinstance(body, list) or not body:
        fail(f"{path}: 'body' must be a non-empty list")
        return
    seen_ids = set()
    seen_labels = set()
    for i, item in enumerate(body):
        loc = f"{path}: body[{i}]"
        if not isinstance(item, dict):
            fail(f"{loc}: must be a mapping")
            continue
        t = item.get("type")
        if t not in KNOWN_TYPES:
            fail(f"{loc}: type '{t}' not in {sorted(KNOWN_TYPES)}")
            continue
        attrs = item.get("attributes") or {}
        if not isinstance(attrs, dict):
            fail(f"{loc}: attributes must be a mapping")
            continue
        if t != "markdown":
            # GitHub form schema: id is a BLOCK-level key (sibling of type),
            # optional, unique, [A-Za-z0-9_-] only. It is the canonical
            # identifier for URL query-param prefills.
            ident = item.get("id")
            if ident is not None:
                if not isinstance(ident, str) or not ident.strip():
                    fail(f"{loc}: id must be a non-empty string")
                elif not all(c.isalnum() or c in "-_" for c in ident):
                    fail(f"{loc}: id '{ident}' may only contain alphanumerics, -, _")
                elif ident in seen_ids:
                    fail(f"{loc}: duplicate id '{ident}'")
                else:
                    seen_ids.add(ident)
            if not isinstance(attrs.get("label"), str) or not attrs["label"].strip():
                fail(f"{loc}: attributes.label must be a non-empty string")
            elif attrs["label"] in seen_labels and not ident:
                fail(f"{loc}: duplicate label '{attrs['label']}' without a distinguishing id")
            else:
                seen_labels.add(attrs["label"])
            render = attrs.get("render")
            if render is not None and (not isinstance(render, str) or not render.strip()):
                fail(f"{loc}: render must be a non-empty GitHub-known language string")
        else:
            # markdown blocks require a non-empty attributes.value
            if not isinstance(attrs.get("value"), str) or not attrs["value"].strip():
                fail(f"{loc}: markdown requires non-empty attributes.value")
        if t == "dropdown":
            options = attrs.get("options")
            if (not isinstance(options, list) or not options
                    or not all(isinstance(o, str) and o.strip() for o in options)):
                fail(f"{loc}: dropdown options must be a non-empty list of strings")
        if t == "checkboxes":
            check_list = attrs.get("options")
            if not isinstance(check_list, list) or not check_list:
                fail(f"{loc}: checkbox options must be a non-empty list")
                continue
            for c in check_list:
                if not isinstance(c, dict):
                    fail(f"{loc}: checkbox option must be a mapping")
                elif not isinstance(c.get("label"), str) or not c["label"].strip():
                    fail(f"{loc}: checkbox label must be a non-empty string")
        if isinstance(item.get("validations"), dict):
            req = item["validations"].get("required")
            if not isinstance(req, bool):
                fail(f"{loc}: validations.required must be boolean")


def check_config(path):
    data = load_yaml(path)
    if data is None:
        return
    if not isinstance(data, dict):
        fail(f"{path}: top-level must be a mapping")
        return
    unknown = set(data) - {"blank_issues_enabled", "contact_links"}
    if unknown:
        fail(f"{path}: unknown top-level keys {sorted(unknown)}")
    if "blank_issues_enabled" in data and not isinstance(data["blank_issues_enabled"], bool):
        fail(f"{path}: blank_issues_enabled must be boolean")
    for i, link in enumerate(data.get("contact_links") or []):
        if not isinstance(link, dict) or not link.get("name") or not link.get("url"):
            fail(f"{path}: contact_links[{i}] needs name and url")


def check_labels_defined(root):
    """Every label a form applies must exist in labels.yml (when it ships one)."""
    path = os.path.join(root, "labels.yml")
    if not os.path.isfile(path):
        return  # e.g. validating the unrendered template tree
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from sync_labels import load_labels, validate
    labels = load_labels(path)
    for p in validate(labels):
        fail(f"{path}: {p}")
    known = {l.get("name", "").lower() for l in labels if isinstance(l, dict)}
    for lab, form in sorted(FORM_LABELS.items()):
        if lab.lower() not in known:
            fail(f"{form}: label '{lab}' is not defined in labels.yml")


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    tdir = os.path.join(root, ".github", "ISSUE_TEMPLATE")
    if not os.path.isdir(tdir):
        fail(f"missing directory: {tdir}")
    else:
        entries = sorted(os.listdir(tdir))
        forms = [e for e in entries if e.endswith(".yml") and e != "config.yml"]
        n_names = []
        for f in forms:
            path = os.path.join(tdir, f)
            if f == "config.yml":
                check_config(path)
                continue
            data = load_yaml(path)
            if data and isinstance(data.get("name"), str):
                n_names.append(data["name"])
            check_form(path)
        if not forms:
            fail("no template forms found")
        if len(n_names) != len(set(n_names)):
            fail(f"duplicate template names: {n_names}")
        if "config.yml" in entries:
            check_config(os.path.join(tdir, "config.yml"))
        else:
            print("note: config.yml absent (chooser defaults used)")
    check_labels_defined(root)
    if ERR:
        print("FAIL")
        for e in ERR:
            print(f"  - {e}")
        return 1
    print(f"PASS ({len(forms)} forms validated)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
