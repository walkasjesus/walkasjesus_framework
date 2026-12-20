# Import tool

Python helpers for reading and interpreting the project's step/commandment,
Bible reference, lesson, media and Law of Messiah CSV/YAML data. The Django
website calls these helpers from `walkasjesus_app/management/commands/`;
website models and commands own database persistence and orchestration. Some
helpers already depend on Django models, so do not assume this is a standalone
generic import library.

- Keep reusable parsing and source-format handling here; keep website-specific
  persistence, permissions and command-line behavior in the website.
- Source content lives in the appropriate data submodule. Check import **and**
  export/round-trip behavior before changing a schema or identifiers.
- Preserve existing data, language, audience and reference semantics. Inspect
  options and back up data before running imports: scripts may modify a database.
- Tests are under `import_tool/tests/` within the Python package. Run relevant
  tests using the website environment and Django setup where required.
