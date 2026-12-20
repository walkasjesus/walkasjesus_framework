---
name: bible-study-integration
description: Change Bible Study or integrate its shared commentary, original-language, passage, search or reference features into another page.
---

# Bible Study integration workflow

1. Read the relevant sections of `walkasjesus_website/walkasjesus_app/BIBLE_STUDY.md`
   and `docs/project-structure.md`, then trace the affected view, service,
   template, endpoint and tests. Keep study-specific code together.
2. Prefer the existing `templates/bible_study/` shared panels, commentary
   handlers, `WAJBibleStudyPanels`, preview, services and endpoints. The base
   template already loads shared assets. Detail adapters should supply passage,
   translation and destination rather than create a separate study engine.
3. Check all affected consumers: Bible Study, steps, Law of Messiah, lessons
   and Maimonides where applicable. Preserve per-passage DOM scoping, selected
   translations, verse numbering, navigation, caching, access rules, required
   attribution and lazy/progressive requests. Ask when behavior is ambiguous.
4. Add focused server and interaction tests for the changed behavior and
   relevant consumers, including multiple passages if scoping changes. Check
   the visible UI in the browser at desktop and narrow widths. Avoid increasing
   initial requests or retrieving hidden expensive content before it is needed.
5. Apply the `translation-and-source-rights` workflow to new strings and data.
