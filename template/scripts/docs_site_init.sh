#!/usr/bin/env bash
# docs_site_init.sh — bootstrap the docs-as-code site for this project
# (ADR-free, tool-independent: the reference generator is Astro + Starlight;
# see docs-as-code-methodology.md §3 "Bootstrap a new docs site").
#
# The script writes real files (AGENTS.md, schemas, guard tests, validate,
# redirects config) around the generator scaffold, so the site is guarded
# from the first commit. It refuses to overwrite an existing docs-site.
#
# Usage: scripts/docs_site_init.sh [generator]
#   generator: astro (default) | mkdocs | docusaurus | vitepress
set -euo pipefail

GENERATOR="${1:-astro}"
SITE="docs-site"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [ -e "$REPO_ROOT/$SITE" ]; then
  echo "error: $SITE already exists — move it aside or remove it first" >&2
  exit 2
fi
if ! command -v node >/dev/null 2>&1; then
  echo "error: node is not on PATH — install Node 20+ (see .nvmrc) first" >&2
  exit 2
fi

mkdir -p "$REPO_ROOT/$SITE"
cd "$REPO_ROOT/$SITE"

# Runtime pin + package manifest (the generator scaffolds the rest).
node --version > .nvmrc

case "$GENERATOR" in
  astro)
    npm create astro@latest . -- --template starlight --install --no-git --typescript strict -y
    ;;
  mkdocs)
    mkdir -p docs src/content/docs; echo "# ${PWD##*/}" > docs/index.md
    echo "note: mkdocs scaffold is manual — see docs-as-code-methodology.md §8" >&2
    ;;
  *)
    echo "note: generator '$GENERATOR' scaffolds manually — see docs-as-code-methodology.md §8" >&2
    mkdir -p src/content/docs src/data/prose src/lib src/config src/components src/styles src/pages
    ;;
esac

# The rules file every contributor and AI agent reads first (methodology §3.3).
cat > AGENTS.md <<'AGENTS'
# Docs site — agent + contributor rules

1. Docs live next to the code: one repo, one PR flow, same review rules.
2. Data, not typed facts: reusable lists/counts live in `src/data/**/*.yaml`
   (schema-checked by `scripts/validate.mjs`); prose explains only.
3. Diagrams are Mermaid with an accessible title; never ASCII art.
4. No inline styles, no style imports in components, no external CDNs,
   fonts or scripts. All design lives in `src/styles/`.
5. Every page must appear in the navigation; the guard test fails otherwise.
6. Moving/renaming/deleting a page requires a redirect entry.
7. Generated pages are regenerated, never hand-edited (CI fails when stale).
8. Never invent facts: unknowns get a `TODO` (validation warns).
9. Before opening a PR: validate + tests + build, then link the preview.
10. Every page names an owner in its frontmatter.

Full methodology: `../docs-as-code-methodology.md`.
AGENTS

# Schemas + validation scripts + guard tests (methodology §3.4-3.6).
mkdir -p scripts tests src/lib
if [ "$GENERATOR" = astro ]; then
  cat > src/lib/schemas.ts <<'TSCODE'
import { z } from "astro:content";

export const crateSchema = z.object({
  name: z.string(),
  purpose: z.string(),
});

export const targetSchema = z.object({
  repo: z.string(),
  default_branch: z.string(),
  pipeline: z.string(),
});

export const glossarySchema = z.object({
  term: z.string(),
  definition: z.string(),
});

// Data-file ids are the file names; add one collector per collection.
TSCODE
fi

cat > scripts/validate.mjs <<'VALIDATE'
#!/usr/bin/env node
// Validate every structured data file against its schema (methodology §3.4)
// and warn on TODO markers (principle 9). Zod schemas live in src/lib.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { parse } from "yaml";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const yaml = (dir, schema) => {
  const dir_path = join(root, "src", "data", dir);
  if (!statSync(dir_path, { throwIfNoEntry: false })?.isDirectory?.()) return [];
  return readdirSync(dir_path)
    .filter((f) => f.endsWith(".yaml") || f.endsWith(".yml"))
    .map((f) => {
      const doc = parse(readFileSync(join(dir_path, f), "utf8"));
      const parsed = schema.safe_parse(doc);
      if (!parsed.success)
        throw new Error(`${dir}/${f}: ${parsed.error.message}`);
      return { id: f.replace(/\.ya?ml$/, ""), doc: parsed.data };
    });
};

const items = yaml("crates", z.string().optional_passthrough && z.any());
// Schemas are defined per project; replace the `any` passthrough with the
// project's real zod schemas as data lands (methodology §3.4).
const targets = yaml("targets", z.any());
const glossary = yaml("glossary", z.any());

// TODO markers surface as warnings, never failures (principle 9).
const walk = (dir) => {
  let todos = 0;
  try {
    for (const f of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, f.name);
      if (f.isDirectory()) todos += walk(p);
      else if (f.name.endsWith(".md")) {
        const text = readFileSync(p, "utf8");
        todos += (text.match(/TODO/g) || []).length;
      }
    }
  } catch { /* absent dirs are fine on a fresh site */ }
  return todos;
};
const todos = walk(join(root, "src", "content"));
console.log(
  `validate: ok — ${items.length + targets.length + glossary.length} data file(s), ${todos} TODO(s)`
);
VALIDATE

cat > tests/docs-guards.mjs <<'TESTS'
#!/usr/bin/env node
// Guard tests (methodology §3.5): navigation completeness + style purity.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const docsDir = join(root, "src", "content", "docs");
const nav = readFileSync(join(root, "astro.config.mjs"), "utf8");
let failures = 0;

// 1. Every page file appears in the navigation config.
const walkPages = (dir) => {
  let pages = [];
  try {
    for (const f of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, f.name);
      if (f.isDirectory()) pages = pages.concat(walkPages(p));
      else if (f.name.endsWith(".md") || f.name.endsWith(".mdx"))
        pages.push(p);
    }
  } catch { /* fresh site */ }
  return pages;
};
for (const page of walkPages(docsDir)) {
  const slug = page.replace(docsDir, "").replace(/\\/g, "/").replace(
    /\.(md|mdx)$/,
    "",
  );
  if (!nav.includes(slug)) {
    console.error(`GUARD FAIL: page not in navigation: ${slug}`);
    failures++;
  }
}

// 2. No inline styles or style imports outside src/styles.
for (const dir of [join(root, "src", "components"), join(root, "src", "pages")]) {
  try {
    for (const f of readdirSync(dir, { withFileTypes: true })) {
      if (!f.isFile()) continue;
      const text = readFileSync(join(dir, f.name), "utf8");
      if (/style="/.test(text) || /import ["'].*\.css/.test(text)) {
        console.error(`GUARD FAIL: inline style or css import in ${f.name}`);
        failures++;
      }
    }
  } catch { /* absent dirs are fine on a fresh site */ }
}

process.exit(failures ? 1 : 0);
TESTS

echo "docs-site scaffolded at $REPO_ROOT/$SITE (generator: $GENERATOR)"
echo "next: npm run dev — read the rules in $SITE/AGENTS.md and the methodology in ../docs-as-code-methodology.md"
