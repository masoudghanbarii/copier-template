## Feature records

A pull request that changes product code (`rust/`, `scripts/`, `factory/`,
`design/` here — the exact paths are in `docs/features/config.yml`) must add
`docs/features/<issue>-<slug>.md` and regenerate the capability index:

```bash
scripts/gen_capabilities.py
```

If the change has no user-visible effect, say so in the pull request
description instead:

```
no-feature-record: <reason>
```

Details and the field table: [`docs/features/README.md`](docs/features/README.md).
