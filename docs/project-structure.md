# Project structure and ownership

This is a guide to where changes belong, not a promise that every current
implementation is already fully shared. Inspect code and the relevant
repository's own README before changing it.

## Framework repository

| Path | Responsibility |
| --- | --- |
| `walkasjesus_website/` | Django website, configuration, scripts, templates, static assets and application tests. |
| `walkasjesus_website/walkasjesus_website/` | Django settings, root URLs and deployment entry points. |
| `walkasjesus_website/walkasjesus_app/` | Steps, Law of Messiah, lessons, Bible Study, media, models, domain views, template tags and management commands. `models/`, `views/`, `templates/`, `lib/` and `migrations/` separate responsibilities; inspect existing integrations before adding another layer. |
| `walkasjesus_website/account_app/` | Website accounts and their forms, views and routes. |
| `walkasjesus_website/commandments_app/` | Compatibility-era model modules: verify callers before changing or removing; active website functionality is in `walkasjesus_app`. |
| `walkasjesus_website/templates/`, `static/` | Site-wide templates, CSS, JS and bundled assets. App-specific templates are under `walkasjesus_app/templates/`. |
| `bible_lib/` | Shared Python Bible abstraction, scripture.api.bible client, queries and cache; see its README. Website-specific local Bible adapters are in `walkasjesus_app/models/bibles.py`. |
| `import_tool/` | CSV/YAML parsing and import helpers, used by website management commands; see its README. Website persistence/orchestration belongs in the relevant command and models. |
| `translate_tool/` | PO-file machine-translation helper, used by the website's `auto_translate` command; see its README. |

`walkasjesus_website/requirements.txt` installs the three root packages in
editable mode. The recommended development environment is the website's
`venv`; scripts generally expect to be run from `walkasjesus_website/`.
Check script effects before running them: import/export and translation scripts
can modify databases or submodule files and some contact external services.

## Separate Git submodules

Each path below is a separate checkout with its own history and working tree.
The framework pins a commit, not the contents of uncommitted submodule changes.
Check permissions, status and upstream instructions; commit in the owning
repository before updating the parent pointer when the task requires both.
Never silently change a third-party snapshot.

| Submodule | Purpose and change boundary |
| --- | --- |
| `walkasjesus_mobile/` | Separate mobile project. Follow those instructions and approved contracts; website changes are not automatically mobile changes. |
| `walkasjesus_website/translations/` | PO catalogs for translations; source strings and locale configuration remain in the framework. See its README. |
| `walkasjesus_website/data/biblereferences/` | Steps/commandments, Bible references, lessons and step-to-Law mapping data; CSV and YAML formats have distinct import/export roles. |
| `walkasjesus_website/data/media/` | Curated media catalog, including language and audience information. Website models and management commands control integration. |
| `walkasjesus_website/data/lawofmessiah/` | Law of Messiah source/processed YAML and processing scripts based on attributed third-party books. The website imports reviewed output. Its own `bible_lib/` is separate from the framework's package. |
| `walkasjesus_website/data/local_bibles/` | Bundled readable Bible texts consumed by website local adapters. Not the word-alignment dataset. Check each edition's terms. |
| `walkasjesus_website/data/tagged_bibles/` | Generated CrossWire-derived word-level Strong's alignments and indexes. Follow its regeneration instructions; do not hand-edit generated files. |
| `walkasjesus_website/data/stepbible/` | Third-party STEPBible original-language, lexicon, tagged and versification data. Check upstream license and attribution for the specific use. |
| `walkasjesus_website/data/strongs/` | Third-party Greek/Hebrew Strong's dictionaries and associated source/build files; examine the relevant source's own terms. |
| `walkasjesus_website/data/ncv_data/` | Third-party versioned Nederlandse Concordante Vertaling data, including SQLite datasets. Consult its documentation and clarify rights before use. |

### Law of Messiah translations

The separate [Law of Messiah framework](https://github.com/walkasjesus/lawofmessiah_framework)
and [Law of Messiah translations](https://github.com/walkasjesus/lawofmessiah_translations)
projects own the Law of Messiah content-translation workflow. The latter is
distinct from this website's UI translation submodule. Its current README
explicitly excludes Rudolph/Juster commentary bodies from its locale catalog;
the other framework also currently translates those bodies dynamically. Neither
project currently supplies a confirmed shared commentary-translation source.

For future integration, check the scope of any specific permission alongside
the public license, including the websites, languages, translation provider,
caching and redistribution involved. Establish a versioned source and interface
in the owning projects. Consume that source here rather than maintain another
translator; retain author attribution, original text and translation/review
status. Permission to republish the original alone does not establish
translation rights, but a separate grant may cover specific translations.
Until the source and applicable rights are established, the existing runtime
behavior in `walkasjesus_app/models/law_of_messiah.py` remains a separate
implementation and should not be mistaken for that integration.

Other sources under `walkasjesus_website/data/` are not necessarily
submodules: `ogw_reference/` is a framework-maintained local reference dataset
with documented provenance and reproducible import; the Git-ignored
`commentaries/` directory can hold local SWORD commentary sources and may not
be present in a fresh checkout. Generated indexes, caches, databases, secrets
and virtual environments are not source-of-truth data.

## Website feature map

- Routes and localized aliases: `walkasjesus_app/urls.py`. English is the
  source language; translated slugs are catalog-backed. Use named routes.
- Steps: `views/listing_view.py`, `views/detail_view.py`, models for
  commandments, and `templates/commandments/`.
- Law of Messiah: `views/law_of_messiah_view.py`, `models/law_of_messiah*.py`
  and `templates/law_of_messiah/`. It shares some helpers with step views but
  also has independent logic and domain-specific content.
- Lessons: `views/listing_lesson_view.py`, `views/detail_view.py`, lesson
  models and `templates/lessons/`. They are not automatically in parity with
  steps and Law of Messiah; ask about significant changes.
- Bible Study: `views/bible_study_view.py`, `templates/bible_study/`,
  `static/css/bible-study.css` and supporting services including
  `lib/strongs_service.py` and `lib/sword_commentary.py`. The detailed
  [Bible Study guide](../walkasjesus_website/walkasjesus_app/BIBLE_STUDY.md)
  documents endpoints, data and shared panels. Steps, Law of Messiah, lessons
  and Maimonides already consume common study infrastructure.
- Shared presentation includes `static/css/public-components.css`,
  `static/css/step-detail.css`, `static/js/step-detail.js`, site-wide
  templates and shared study partials. Check actual handlers before reusing a
  CSS class; do not duplicate behavior just to obtain a visual style.
- Website persistence and operations: `walkasjesus_app/models/`, migrations,
  `management/commands/`, and `IMPORT.sh`/`EXPORT.sh`. Check round-trip
  behavior and source ownership when changing data formats.
- Locales: English is the source; currently English and Dutch are enabled in
  `walkasjesus_website/base_settings.py`. `walkasjesus_app/translation.py`
  registers model-backed fields; catalogs and localized URL aliases are also
  involved. Design for future languages rather than assuming these two.

## Historical context

Repository snapshots from 2022 through 2025 already separated `bible_lib`,
`import_tool`, `translate_tool` and the Django site. The site was then named
`jesus_commandments_website`; it was renamed in 2026. Preserve these useful
boundaries without treating old code as authoritative over current behavior.
Current duplication and large templates are not a mandate for a broad
reorganization: extract shared behavior when a concrete feature warrants it,
with regression tests and without changing unrelated behavior.
