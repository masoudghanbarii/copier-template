#!/usr/bin/env python3
"""Generate docs/capabilities.md from docs/features/*.md.

Standard library only. Never edit docs/capabilities.md by hand.

    scripts/gen_capabilities.py          # write the file
    scripts/gen_capabilities.py --check  # fail when the committed copy is stale
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import feature_records as fr  # noqa: E402

TARGET = os.path.join(ROOT, "docs", "capabilities.md")


def main(argv):
    check = "--check" in argv
    config = fr.load_config(ROOT)
    records = fr.iter_records(ROOT)
    invalid = [r for r in records if not r["valid"]]
    if invalid:
        for r in invalid:
            print("ERROR %s: %s" % (
                os.path.relpath(r["path"], ROOT),
                "; ".join(fr.validate_record(
                    r["meta"], r["body"], r["name"], config))), file=sys.stderr)
        return 1
    rendered = fr.render_capabilities(records, fr.repo_slug(ROOT), config)
    if check:
        try:
            with open(TARGET, "r", encoding="utf-8") as fh:
                current = fh.read()
        except OSError:
            current = None
        if current != rendered:
            print("docs/capabilities.md is stale — run scripts/gen_capabilities.py",
                  file=sys.stderr)
            return 1
        print("capabilities index is current (%d records)" % len(records))
        return 0
    with open(TARGET, "w", encoding="utf-8") as fh:
        fh.write(rendered)
    print("wrote %s (%d records)" % (os.path.relpath(TARGET, ROOT), len(records)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
