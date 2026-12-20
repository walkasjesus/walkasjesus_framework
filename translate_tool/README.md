# Translate tool

`translate_tool/po_translator.py` supplies `PoTranslator`, used by the website's
`auto_translate` management command to translate PO catalog entries from
English. It masks common formatting/template tokens before calling an external
Google translation endpoint. Catalogs live primarily in the separate
`walkasjesus_website/translations` submodule.

- Keep PO translation mechanics here; keep language configuration, catalog
  discovery and Django orchestration in the website.
- Inspect automated translations for quality. Preserve placeholders, markup,
  plural forms, reviewed entries and flags; test failure and partial-translation paths.
- Existing fuzzy entries are left untouched. Newly machine-translated entries
  are not marked fuzzy and can be compiled immediately; failures abort the catalog update.
- Translate incomplete plural entries manually before running the tool; it
  stops rather than guessing language-specific plural forms.
- External translation sends text to a third party. Check permission and data
  rights first; inspect resulting catalog changes and report incomplete work.
- Tests are in `translate_tool/tests/` inside the Python package. The website
  translation scripts have their own limitations; see
  [the project map](../docs/project-structure.md) and the translation skill.
