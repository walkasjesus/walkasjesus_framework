---
name: paired-website-features
description: Implement or review step and Law of Messiah detail, listing, or media features while preserving parity, responsive web styling and existing domain differences.
---

# Paired website feature workflow

1. Read `docs/project-structure.md`, the relevant views and templates in
   `walkasjesus_website/walkasjesus_app/`, and the existing shared styles and
   scripts. Identify the corresponding step and Law of Messiah paths before
   editing either. Listings may differ in filters and Law-only data.
2. Implement equivalent behavior, appearance and media support for both
   details by default. Share existing helpers, templates, CSS and JS when
   appropriate; preserve data, permissions, language and audience filtering.
   Do not assume both pages already have identical implementation or content.
3. Use the `bible-study-integration` workflow for commentary, original text and
   related study controls. For a significant shared change, ask whether the
   lessons page should also change. Ask before an intentional visual or
   functional exception not explicitly requested.
4. Add focused tests for both paths and their relevant exceptions, including
   media types when changed. Exercise both pages in a browser at desktop and
   mobile widths, including loading/error states, keyboard and hover/focus.
   Inspect request/query cost and load expensive hidden sections on demand.
5. Apply the `translation-and-source-rights` workflow to user-facing text and
   third-party data. Report unverified checks and blockers honestly.
