# Docs-as-Code Methodology: Build a Documentation Site for Any Project

A project-independent method for creating and maintaining a documentation site that stays accurate, validated and easy to contribute to. Reference stack: Astro + Starlight, but the method works with any static site generator (MkDocs, Docusaurus, VitePress).

---

## 1. Principles

1. **Docs live next to the code.** One repo, one PR flow, same review rules as code.
2. **Data, not typed facts.** Anything countable, listable or reused (tool lists, exports, owners, glossaries) lives in structured files (YAML or CSV) and is rendered by templates. Prose holds only explanation. A table read by one page only may stay a Markdown table.
3. **Design is decoupled from content.** Pages carry structure and semantic class names only. All visual rules live in one styles folder with design tokens. No inline styles, no external CDNs, fonts or scripts.
4. **Diagrams are code.** Flows are Mermaid (or equivalent), never ASCII art or screenshots. Each has an accessible title.
5. **Navigation is config, and a test guards it.** A test fails if any page file is missing from the navigation, so no page is hidden.
6. **Old addresses keep working.** Moving, renaming or deleting a page requires a redirect entry.
7. **Validate everything.** Schema-check structured data, lint Markdown, type-check, check links, and run tests on commit, on push and in CI.
8. **Generated pages are never edited by hand.** If a page is derived from a source of truth (a skill, an API spec, a dbt manifest), regenerate it and fail CI when it is stale.
9. **Do not invent facts.** Unknown values get a `TODO` marker that surfaces as a warning in validation.
10. **Every PR gets a preview site.** Reviewers read the rendered page, not the diff.
11. **One owner per page.** Content without an owner decays.

---

## 2. Target repo layout

```
docs-site/
├── src/
│   ├── content/docs/<area>/      # Markdown pages; the path is the URL
│   ├── data/
│   │   ├── <collection>/*.yaml   # one file per item; file name = id
│   │   ├── prose/*.md            # long text belonging to a page template
│   │   └── glossary.csv          # reusable glossary, if you have one
│   ├── lib/schemas.*             # schemas (single source of truth for data shape)
│   ├── config/
│   │   ├── sidebar.*             # navigation
│   │   └── redirects.*           # old address -> new address
│   ├── components/               # structure only, semantic classes
│   ├── styles/                   # all design: tokens + component classes
│   └── pages/                    # data-driven pages
├── scripts/                      # validate, publish, local preview
├── tests/                        # navigation, styles, data, diagrams
├── AGENTS.md                     # rules for contributors and AI agents
├── CONTRIBUTING (a docs page)    # human-friendly how-to
└── package.json
```

Adapt folder names to the project. Keep the separation: content, data, schemas, navigation, redirects, design.

---

## 3. Bootstrap a new docs site

1. **Pick the audience and areas.** List who reads the docs (engineers, analysts, customers). Create one top-level area per audience or domain. Keep navigation at most two levels deep where possible.
2. **Scaffold the site** with your chosen generator in a `docs-site/` folder. Pin the runtime version (`.nvmrc`).
3. **Write the rules first.** Create `AGENTS.md` containing the principles above, the commands, and the layout table. This is the file every contributor and AI agent reads first.
4. **Define schemas** for each structured collection. Validate every data file against its schema in one `validate` script.
5. **Add the guard tests:**
    - every page appears in navigation
    - no inline styles or style imports in components
    - every diagram parses
    - every structured file passes its schema
6. **Add the quality gates:**
    - pre-commit: lint and format changed files
    - pre-push: type check, validate, tests
    - CI: lint, type check, validate, tests, build, link check on the built HTML
7. **Set up publishing:** merge to the main branch publishes the site; each pull request publishes a preview under its own path.
8. **Migrate or write content** page by page. For each page record an owner and keep a redirect for any old URL.
9. **Add a contributing page** to the site itself covering: edit a page, add a page, add a diagram, add structured data, preview locally, deploy.

---

## 4. Per-page workflow (any contributor)

1. **Branch** using the project's naming rule (for example `docs/<topic>` or `<ticket>-<topic>`). Start commit subjects and PR titles with the ticket key if your project requires one.
2. **Choose the place.** Pick the area folder. The file path becomes the URL.
3. **Create the page** with frontmatter (`title`, `description`) and no duplicate `#` heading.
4. **Write for the reader:**
    - open with what the reader will get or be able to do
    - one topic per page
    - short sections with clear headings
    - steps as numbered lists, options as bullets
    - commands in fenced code blocks, one command per block
    - callouts (note, tip, caution, danger) for warnings, not bold text
5. **Use data, not typed facts.** Move reusable lists and counts into YAML or CSV and render them.
6. **Add diagrams as code** with an accessible title. Do not set colours; let the theme style them.
7. **Register the page** in navigation.
8. **Add redirects** if you moved, renamed or removed a page.
9. **Verify locally:** run the full check (lint, type check, validate, tests, build) and read the rendered page.
10. **Open a PR.** Review the preview link, get approval, merge. The deploy runs automatically.

---

## 5. Page quality checklist

- [ ]  Title and description set; no duplicate `#` heading
- [ ]  Stated audience and purpose in the first lines
- [ ]  Every claim is verifiable; unknowns marked `TODO`
- [ ]  No typed counts; reusable facts come from data files
- [ ]  Diagrams are code with accessible titles
- [ ]  No inline styles, external scripts, or CDN assets
- [ ]  Links are relative; no broken links or anchors
- [ ]  Page listed in navigation; redirects added for any moves
- [ ]  Owner named
- [ ]  Preview checked in light and dark mode (if supported)
- [ ]  Meets accessibility basics: headings in order, alt text, sufficient contrast

---

## 6. Keeping docs current

- **Owners** review their pages on a fixed cadence (for example quarterly).
- **Staleness checks:** generated pages fail CI when their source changed.
- **Change coupling:** a PR that changes behaviour updates the matching page in the same PR.
- **Retire, don't rot:** remove obsolete pages and add a redirect to the replacement.
- **Measure:** track search terms with no results and the most-visited pages, and fix gaps first.

---

## 7. Reusable prompt for an AI agent

Copy this into an agent session on the new project:

> You are setting up and maintaining a docs-as-code site for this project.
>
> 1. Read `AGENTS.md` first. If it does not exist, create it from the principles in docs-as-code-methodology.md.
> 2. Work in a branch named per the project convention. Start commit subjects and PR titles with the ticket key if required.
> 3. Put reusable facts (lists, counts, tool tables) in schema-validated YAML or CSV; keep prose for explanation only.
> 4. Write diagrams as Mermaid with an accessible title. Do not set colours.
> 5. Put no inline styles, external scripts, fonts or CDN assets in pages or components. All design lives in the styles folder.
> 6. For every new, moved or deleted page, update navigation and add a redirect.
> 7. Never edit generated pages. Change the source and regenerate.
> 8. Never invent facts. Mark unknowns `TODO`.
> 9. Before opening a PR run lint, type check, data validation, tests, and build; fix every failure.
> 10. In the PR, give full URLs for tickets and PRs, and link the preview site.

---

## 8. Adapting to a different stack

| Concern | Reference stack | Alternatives |
| --- | --- | --- |
| Site generator | Astro + Starlight | MkDocs Material, Docusaurus, VitePress |
| Data validation | Zod schemas | JSON Schema, Pydantic |
| Navigation guard | Test comparing pages to the sidebar | Same test in any language |
| Diagrams | Mermaid | PlantUML, D2 |
| Link check | lychee on built HTML | any link checker |
| Hooks | pre-commit framework | husky, lefthook |
| Preview per PR | Publish to `pr/<number>/` | Netlify, Vercel, Cloudflare previews |
| Hosting | GitHub Pages | any static host |

The method matters more than the tools. Keep the separation of content, data, schemas, navigation, redirects and design, and keep the guard tests.
