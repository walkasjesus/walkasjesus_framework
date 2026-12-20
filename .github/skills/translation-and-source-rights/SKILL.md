---
name: translation-and-source-rights
description: Add user-facing strings or Bible, commentary, media or other third-party data; validate translations, provenance, licenses and required visible attribution.
---

# Translation and source rights workflow

## User-facing text

1. Write source strings in English and use Django's translation mechanisms in
   Python, templates, JavaScript and URL names as appropriate. Do not construct
   sentences from translated fragments; preserve placeholders, plural forms,
   markup and accessible labels. Check `LANGUAGES`, locale paths and
   `walkasjesus_app/translation.py` for database-backed fields.
2. Update the translation catalogs in the separate `walkasjesus_website/translations`
   submodule and any other applicable locale catalogs for every enabled
   non-English language. Preserve existing reviewed translations and flags.
   Translate new strings, validate placeholders/plurals and compile catalogs
   where applicable. Check rendered pages and localized URLs, not just PO files.
3. Inspect translation scripts and their dependencies before use. The current
   `update_translation_files.sh` is NL-specific and references an absent
   `prune_law_commentary_po_entries` command; it fails before changing catalogs
   if that safety command is unavailable.
   `auto_translate` sends text to an external service: use only with permission
   and inspect the diff. It leaves existing fuzzy entries unchanged; newly
   machine-translated entries are not marked fuzzy and can be compiled immediately.
   Incomplete plural entries require manual translation before running the tool.
   Report missing translations, review or tooling instead of claiming success.
4. For a new language, follow the translations submodule README and verify
   configuration, catalogs, model-backed text, Bible availability, routing,
   fallback and language selection without assuming a fixed set of languages.

## Third-party content

1. Identify the exact source, edition, version and license or permission for
   each dataset, translation, commentary, image, font or media item. Check
   rights for the intended display, storage, cache, modification, translation
   and redistribution; a public URL is not permission.
2. Preserve provenance, license text, notices, links and change records as
   required. Put user-visible attribution where the actual terms require it,
   including shared panels and both detail pages where relevant. Check upstream
   documentation and any separate rights in derived datasets.
3. Add appropriate tests for attribution and access restrictions. If terms
   are missing or unclear, ask before incorporating the material; do not invent
   a license or silently omit a notice.

## Law of Messiah book commentary

- Treat Rudolph, Juster and classical-commentator text from the Law of Messiah
  source as a separate content workflow, not ordinary website UI translation or
  the Bible Study commentary panels. Coordinate its translation and publication
  through the separate Law of Messiah projects; see `docs/project-structure.md`.
- The existing Law of Messiah translation catalog explicitly excludes these
  commentary bodies. Do not assume it already provides them, or copy them into
  the website's generic PO catalog. Establish an authoritative, versioned source
  and integration contract before replacing the current runtime translation.
- Permission to republish original material does not by itself establish
  permission to translate, send it to a translation provider, or redistribute
  translations. Check any specific grant separately from the public license and
  verify its scope for the intended websites, languages, provider and reuse.
  Resolve any remaining rights or attribution uncertainty before creating,
  importing, caching or publishing translations.
  Preserve the original and distinguish translated text and review status.
