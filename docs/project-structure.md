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
- Media CSV/YAML export excludes non-public mobile submissions whose review
  is pending or rejected; their reviews and IDs remain in the website
  database. Approved submissions and independently curated non-public media
  remain eligible. The CSV/YAML files are not backups of review history.
  Import and legacy-media synchronization likewise exclude those submissions
  when matching records, and refuse to rebind an excluded submission's ID.
  Duplicate eligible records with different IDs still require manual review.
  Website migration `0050` replaces all previous media UUIDs with unique
  10-character lowercase alphanumeric IDs. Run it on one authoritative
  database only: independent migrations generate different IDs. Export the
  reviewed IDs for other environments; existing mobile snapshots and
  interactions need a separately planned migration or reset. The first
  media export necessarily changes every ID; subsequent unchanged CSV/YAML
  exports are stable and use LF line endings.
  The mobile catalog is generated directly from the website database at
  `/api/mobile/v1/catalog/`; `EXPORT.sh` does not update the app database.
  Import a reviewed catalog separately as documented in the mobile project.
- Locales: English is the source; currently English and Dutch are enabled in
  `walkasjesus_website/base_settings.py`. `walkasjesus_app/translation.py`
  registers model-backed fields; catalogs and localized URL aliases are also
  involved. Design for future languages rather than assuming these two.

## Central Spotify song and podcast services

The website owns Spotify authorization, encrypted tokens, conservative matching
and public step playlists. The mobile backend stores only app-account music
preferences and proxies prepared public website results. Do not create a second
Spotify account integration in the app backend.

- Website service: `walkasjesus_app/lib/spotify.py` and `lib/song_services.py`;
  storage: `models/spotify.py`, migrations `0048_spotify_music` and
  `0049_spotify_language_profiles` and `0051_spotify_playlist_content_hash`.
- Public read-only data: `/api/mobile/v1/steps/<step_id>/songs/?language=en`. No application
  credentials or private group data are accepted or returned; no Spotify API
  requests happen on page reads. The mobile `api/v1/steps/<step_id>/songs/`
  proxy is also public; account music preferences remain authenticated.
- Run `venv/bin/python manage.py sync_spotify [--step 1] [--language en]` from the website
  directory only. This command makes external Spotify searches and playlist
  writes. Its full run matches public website songs and podcasts, including Law-specific
  resources; it never includes private submissions. Existing playlists are
  updated incrementally. Missing playlists require `--create-missing`.
  `--limit 10` bounds work items across profiles (a step or standalone match,
  not an API-call count), oldest first within each profile.
  `--changed-only` skips periodic checks; `--recheck` forces selected checks.
  Unchanged playlists make no calls until their 30-day verification is due;
  successful cached matches remain usable while awaiting rechecks.
- Match exact normalized titles and every named source artist; comma, semicolon,
  ampersand and `and` can separate artists. Additional Spotify artist credits are
  allowed; an exact full artist name still supports bands containing separators.
  Prefer the first playable exact-title result in Spotify order. For an
  unqualified source title only, allow a trailing `- Live`, `(Live)` or `[Live]`
  as a fallback after a complete search result with no playable exact match.
  Do not remove remix, acoustic, venue or other version qualifiers. This does
  not guarantee the same recording as YouTube. The internal source key
  includes the matching-policy version so old decisions are not reused after a
  policy change. Profile language, Spotify app ID and market also isolate
  matches across the two developer apps.
- Podcasts use episode searches and verify the full title and podcast/show or
  publisher credit. An exact appended podcast credit and episode number are
  also accepted; arbitrary title prefixes are not. Song and podcast match keys
  are isolated even when their source URL, title and author are identical.
  The existing match table keeps its legacy `track_id` field for both kinds.
  Playlists use typed track/episode URIs.
- `SPOTIFY_PROFILES` configures the brand, client ID, exact media-language
  selection and optional account market/redirect URI per interface language.
  Defaults: `en` selects only `en`; `nl` selects `nl` plus `en`.
  Unknown/neutral language labels are excluded unless explicitly configured.
  Market controls Spotify availability, not playlist language.
  Connections, refresh tokens, leases, quota state and playlist markers are
  isolated by profile. A sync command stops on quota or Retry-After and refuses
  a new multi-profile run while a selected profile is blocked, so a shared owner
  is not repeatedly contacted through the other profile. Other profile failures
  are reported collectively. Omitting `--language` selects all profiles.
- Migration `0049` retains original mixed playlists under reserved `legacy`
  rows, never exposed as EN/NL playlists or touched at Spotify. It retains
  original tokens, but requires fresh authorization to bind their developer
  app ID. New playlists are unique per step/language and exactly mirror their
  current selection: stale and manual entries are removed, including when
  the last selected resource disappears. This is an approved change from the
  previous append-only policy, applying only to the new managed playlists.
  The migration is forward-only because merging multiple variants back into
  one step row would lose data.
- The existing public `/songs/` response retains its song fields and adds a
  `podcasts` array with episode URLs. The mobile proxy validates each array
  against its own Spotify resource kind and accepts older responses without
  the optional podcast array. It requires the returned `language` to match
  the requested variant; old servers without this marker fail explicitly,
  rather than silently exposing a mixed playlist. Both kinds stay outside
  the app offline cache, including language-query URLs.
- Put `SPOTIFY_CLIENT_ID`, a persistent Fernet `SPOTIFY_TOKEN_KEY`,
  `SPOTIFY_MARKET` and `SPOTIFY_REDIRECT_URI` in private website settings.
  The local callback is `http://127.0.0.1:8000/admin_portal/spotify/callback/`;
  register it exactly in Spotify and allow the loopback host locally.
  Sign into that same website host as a superuser and visit
  `/admin_portal/spotify/connect/?language=en` and `?language=nl` to authorize
  each developer app. The OAuth session binds state to language, app ID and
  redirect URI; changing settings during authorization is rejected.
  Reauthorization cannot change the owner of existing managed playlists.
  An explicitly approved account replacement can archive that profile's
  connection and playlist rows together under an unused, unconfigured legacy
  label (for example `legacy-nl-1`), transactionally and with no active sync.
  Preserve every other field and profile; do not delete remote playlists or
  reuse their IDs for the new owner. Reauthorize the original profile and
  synchronize only that language to create its replacement playlists.
  A Spotify Client Secret is not the token-encryption key.
  For Personal API access, the developer-app owner must have Spotify Premium;
  adding a Premium user to a free owner's allowlist does not satisfy this.
- Steps and Law of Messiah share `templates/shared/_song_previews.html`,
  `static/js/song-services.js` and `static/css/song-services.css`.
  Each songs/podcasts heading has a YouTube/Spotify switch with unique control
  IDs; both switches use the same preference and Spotify permission.
  Device preference and first-use permission live in browser local storage;
  withdrawing permission removes Spotify players. Lessons are deliberately
  unchanged. Only the selected provider is mounted and initially hidden
  players are loaded near the viewport. Storage failures remain visible.
- Mobile guests can read the same public playlist links and choose a provider.
  Their preference and separate, revocable Spotify permission are device-local.
  Historical songs without an artist may use a prepared public alternative only
  for a unique exact URL/title match; a known artist must still match exactly.
  Historical group snapshots, discussions and progress are not rewritten.
- Playlist names and descriptions use Django translations for their profile
  language, including the existing catalog-backed step titles. Canonical
  English titles remain the source for revision keys; Spotify language markers
  are never translated. Sync updates existing playlist metadata without
  changing its identity.
- App terms version `2026-12-23-draft-10` describes songs, podcast matching,
  shared device/account choices and automatic language-specific playlist
  management. Earlier accepted texts are preserved;
  existing accounts must explicitly accept the new version.
- The unmodified official Spotify full logo comes from
  [Spotify brand assets](https://developer.spotify.com/images/guidelines/design/2024-spotify-full-logo.zip)
  under [Spotify's design guidelines](https://developer.spotify.com/documentation/design),
  not the repository's software license. Preserve its visible attribution.

Live authorization, endpoint eligibility and real playlist writes must be
checked with the intended administrator account before enabling a schedule.

## Historical context

Repository snapshots from 2022 through 2025 already separated `bible_lib`,
`import_tool`, `translate_tool` and the Django site. The site was then named
`jesus_commandments_website`; it was renamed in 2026. Preserve these useful
boundaries without treating old code as authoritative over current behavior.
Current duplication and large templates are not a mandate for a broad
reorganization: extract shared behavior when a concrete feature warrants it,
with regression tests and without changing unrelated behavior.
