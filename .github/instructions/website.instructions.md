---
applyTo: "walkasjesus_website/**"
---

# Website changes

- Follow `docs/project-structure.md` and `walkasjesus_website/walkasjesus_app/BIBLE_STUDY.md`.
  Website configuration and URL routing live under `walkasjesus_website/`;
  domain models, views, templates and management commands live in
  `walkasjesus_app/`; accounts live in `account_app/`.
- Compare `commandments/` and `law_of_messiah/` templates and their respective
  views for paired detail and listing changes. Reuse shared components where
  practical, without erasing domain-specific differences.
- Shared study panels are in `templates/bible_study/`; the base template
  loads their scripts, styles and preview. Preserve per-passage scoping and
  asynchronous loading when changing their shared behavior.
- Prefer existing styles in `static/css/public-components.css`,
  `step-detail.css` and `bible-study.css`, and existing JS hooks. Do not use
  a behavioral hook as a generic styling class without checking its handlers.
- Django URL patterns are translatable and named: use `reverse`/`{% url %}`
  and keep localized aliases and existing links working.
- Use the website virtual environment. From `walkasjesus_website`, run focused
  tests with `venv/bin/python manage.py test <test-label>` (Windows:
  `venv\Scripts\python.exe`). The broader `manage.py test` suite may need more
  setup. Browser-test affected desktop and narrow layouts, including interactions.
- For database-backed changes, check models, migrations, import/export paths,
  translations, tests and both paired pages as applicable. Avoid importing into
  the user's existing database merely to validate a change.
