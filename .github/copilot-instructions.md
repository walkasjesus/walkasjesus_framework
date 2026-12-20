# Walk as Jesus: repository instructions

This repository contains the Django website and the `bible_lib`, `import_tool`
and `translate_tool` packages. Data, translations and the mobile project include
separate Git submodules. Read [the project map](../docs/project-structure.md)
before choosing where to make a change; inspect the current implementation and
the relevant submodule's own documentation too.

## Working agreements

- Make focused changes at the owning layer. Reuse existing code before adding
  another implementation. Preserve public URLs, data formats, access controls,
  licensing notices, migrations, and behavior unless the task calls for change.
- A submodule is a separate repository: inspect its status and ownership before
  editing; preserve unrelated changes. A parent commit only records a submodule
  commit, not uncommitted files inside it. Do not update third-party snapshots
  or generated datasets by hand.
- English is the source language. Mark user-facing text for translation,
  including accessible labels, errors and translated URL slugs. Apply and
  validate translations for every currently enabled non-English language,
  preserving placeholders and reviewed translations. If translation or review
  cannot be completed, report it explicitly; never claim it was applied.
- Keep new features open to additional languages rather than hardcoding Dutch
  and English. Follow the actual locale and model-translation mechanisms.
- Check the rights and provenance of Bible text, commentary, media, fonts and
  other third-party data before copying, translating, caching or redistributing
  it. Preserve all required notices and make attribution visible where the
  license requires. If rights or attribution are uncertain, ask before use.
- Law of Messiah book commentary translations belong to the separate Law of
  Messiah projects, not this website's generic translation workflow. See
  `docs/project-structure.md` for the current integration gap and rights checks.
- Match existing public UI components, colors, typography, hover/focus states
  and accessibility. Ask before an intentional visual departure. Check visual
  changes in the browser at desktop and mobile widths; when changing mobile
  functionality also check the corresponding website experience. If a necessary
  check or fix is infeasible, explain and ask how to proceed.
- Keep pages responsive and fast: avoid unnecessary requests and N+1 queries;
  load expensive, initially hidden content on demand where appropriate. Preserve
  useful loading, empty and error states, keyboard access and caching semantics.
- Add focused tests for changed behavior; run relevant tests and report what
  was and was not checked. Do not silently hide errors. Do not run imports,
  exports, machine translation, migrations or network-dependent data refreshes
  against valuable data without understanding their side effects and permission.

## Paired website features

- Steps and Law of Messiah details should match in behavior, appearance,
  implementation and supported media. Implement new features for both unless
  an explicit request says otherwise; retain legitimate domain-specific data.
- Their listings should likewise match, except for filters and Law-specific
  data. For significant shared changes, ask whether lessons should also change;
  do not assume lessons always need parity.
- Keep Bible Study code cohesive. For commentary, original text and other
  study features on detail pages, reuse the Bible Study shared panels, endpoints
  and services instead of implementing parallel behavior. Check all consumers.
- When a requested exception, product choice, visual deviation, significant
  lesson impact or license is unclear, ask the user rather than inventing policy.

For detailed workflows use the relevant project skills in `.github/skills/`
and the website-specific instructions in `.github/instructions/website.instructions.md`.
