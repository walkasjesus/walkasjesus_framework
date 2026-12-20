# Bible Study tool — how it works

Reference documentation for the `/bible-study/` page (`BibleStudyView` and friends). It explains
where the data comes from, how the original-language word data is built, and how the translated
text is linked word-by-word to the Hebrew/Greek.

---

## 1. Page anatomy

| Piece | File |
| --- | --- |
| Page view + AJAX endpoints | [views/bible_study_view.py](views/bible_study_view.py) |
| Strong's / original-language engine | [lib/strongs_service.py](lib/strongs_service.py) |
| Page template | [templates/bible_study/bible_study.html](templates/bible_study/bible_study.html) |
| Passage selection, translations and word alignment | [templates/bible_study/_bible_study_script.html](templates/bible_study/_bible_study_script.html) |
| Shared original-language renderer, word interactions and occurrence previews | [templates/bible_study/_study_panels_script.html](templates/bible_study/_study_panels_script.html) |
| Shared passage-preview dialog | [templates/bible_study/_study_reference_preview.html](templates/bible_study/_study_reference_preview.html) |
| Shared commentary loading/rendering and detail-page adapters | [../static/js/customjs.js](../static/js/customjs.js) |
| Bible Study and shared panel styling | [templates/bible_study/_bible_study_styles.html](templates/bible_study/_bible_study_styles.html) |
| Bible Study-only visual style trial | [../static/css/bible-study.css](../static/css/bible-study.css) |
| Selected public-page components | [../static/css/public-components.css](../static/css/public-components.css) |

The page renders the first passage server-side, then everything else (changing passage,
translations, toggles, panels) happens through AJAX so the API.Bible quota is only spent on
verses that are actually shown. Without a passage in the URL, Genesis 1 opens by
default, limited by the selected translations' licences. The passage search starts
empty for ordinary visits; passage links with a `book` parameter prefill it with
the localized reference and selected verse range. The current passage also remains
visible above the verses. A licence-limit notice
appears only when a requested range exceeds the selected translations' limit.
On desktop (992px and wider), the study container
uses the available screen width with small side margins; smaller layouts retain
their existing responsive behavior.
In combined mode, a dismissible word-study invitation appears between the text
and verse actions. Its checkbox switches to verse-by-verse mode. The close button
dismisses it until reload; the separate hide action remembers the choice in the
browser's local storage.
Dictionary search can compare two selected words side by side; selecting a third
replaces the oldest selection. Turning comparison off keeps the most recent word.
On step and Law of Messiah details, the shared study-tools invitation offers
temporary or browser-persistent dismissal, stored separately for each page type.
Existing Law dismissal preferences remain valid; the shared study-tools setting
remains available in the site navigation.
The Bible Study page currently trials the cream/gold Site Settings styling for
controls, cards, search dialogs and passage previews. Its stylesheet loads only
on this page. The Law of Messiah listing filter, Scripture action rows and
commentator/verse-entry buttons on Law of Messiah and step details, and
literal-application cards and their explanation
retain the same styling through `public-components.css`, loaded only on those
three page types. Other public components, shared study panels and site navigation
keep their existing appearance. Error/warning states and original-language word
markings retain their meaning. Hover darkens controls without adding a focus
ring; keyboard focus and active selections remain distinct.
Standard buttons, inputs, dropdowns and the current-passage label share a
2.25rem minimum control height, scaling with the reading size. Buttons can
grow taller when their text wraps. The retained Scripture and commentary
buttons on detail pages are 6px shorter, with reduced vertical padding;
Bible Study controls and listing filters keep their existing height.
The retained filter submit button uses `.btn`; `.btnSaveLanguages` is a Site
Settings click hook and must not be reused just for styling another form button.
Per-verse reference labels use the same control height. Settings start expanded;
their heading toggles the entire settings body, including the legend, without
resetting form values. Search dialogs stay outside that collapse. Bible-text and
Strong's dictionary results appear in their own cards directly below Settings
and remain visible when Settings is collapsed. Empty results take up no space.
Sefaria commentator buttons load brief author descriptions from the linked
work's Sefaria index and author topics on hover or keyboard focus. Descriptions
are translated through the existing commentary translation service and cached;
missing information and loading failures are shown explicitly.
Selecting a search result scrolls to the passage beneath the navigation bar.
If a translation reference cannot safely be mapped to Hebrew numbering, its
source verse opens separately in that translation's numbering, without
comparison or original-word study; the previous passage can be restored.
Translation slots are counted by their own display state, not the visibility
of the settings panel, so collapsing it preserves translations and chapter limits
during navigation.
Prefix, suffix and grammatical/service-word markings share a muted red colour in
the original text, glosses, word details and previews, also on selected words.
The original-text card's optional word-meaning explorer combines selected words
and lets users reorder them. Word-part choices come from the current rendering,
grammar and concordances. In Dutch the explorer uses only Dutch choices, with
separate Statenvertaling and OpenVertaling word-link sources; English lexicon
meanings remain available in English. The searchable meaning list combines
identical meanings without adding source labels or counts. Choosing a meaning also selects the word, and arrows cycle
through meanings. In Strong details the first selected Statenvertaling makes
its meanings the first, open section; otherwise OpenVertaling comes first and
starts open. Root-word cards follow the same layout. Each list shows the first
20 meanings, with the remaining meanings collapsed
behind a show-all button. Concordance references in
Strong details open the usual preview in the selected Bible translation. OpenVertaling references
use its Dutch source numbering, including Psalm superscriptions, and are mapped
before previewing on both Bible Study and shared detail pages. The original-text
endpoint supplies the required mapping metadata to detail-page controllers.
The Dutch Strong details place English usage, KJV wording and Strong's definition
in a collapsed section, with the translation button inside it.
Hebrew candidates, roots and Septuagint equivalents also offer a collapsed Sefaria
section. It checks for curated Sefaria notable sources only when opened and caches
successful lookups. Horizontal tabs separate topics from Jastrow dictionary
information, which also remains available when no topic matches. A matched topic
also makes "Search results" and "Related topics" available when its English title
can be used as a search term. These tabs load only when selected and use the same
search, topic grouping, licensing and translation as the Jewish-source search.
The word's exact topic and dictionary remain available; additional curated topics
and the grouped Sefaria links appear after the first search. Pagination stays
inside the word panel. Related-topic clicks continue exploring there, including
on shared detail pages that have no standalone Jewish-source search field.
Selecting a topic loads all its source categories, including Talmud and Midrash. Opening a category
checks its curated references for nonempty, verified Public Domain or CC0 English
editions before showing source disclosures. These checks run with at most four
concurrent requests and cache the excerpts; opening a source uses that cache.
Restricted, unknown-license and empty editions never produce empty source buttons.
English content is translated automatically for other interface languages, with
one italic translation notice and inline original-text link at the top, styled
like the existing Jewish commentary notice. Topic matches require an exact
Hebrew title, except that H7725 links the related topic teshuvah explicitly.
The full topic index (`/api/topics?limit=0&minify=1`) supplies exact-title fallback
matches, cached for a day. Topic links are explorations, not contextual translations.
External source failures remain visible and can be retried by reopening the section.

The fourth Bible Study search field searches Jewish texts, topics and terms on Sefaria.
The four search panels use muted sand (passages), green (translation words),
blue (Strong's Dictionary) and lavender (Jewish sources) accents, repeated only
on the outer result container; nested cards retain their normal styling.
Jewish-source search uses a full-width button and a neutral reading panel.
Search results and matching topics have separate horizontal tabs; the term and its
aliases appear above the tabs, below the translated-query notice.
Topics load only when selected and reuse the word-study
notable-source categories, licensed excerpts and translation/original-text toggle.
Both word-topic and search-topic categories without reusable English excerpts remain visible with
external source links instead of empty excerpt disclosures.
Search checks cached topic metadata concurrently (at most four requests) to
distinguish curated English notable sources before building tabs; it does not
load topic categories or excerpts at that stage. Topics without notable sources
share one "More topics on Sefaria" tab with `tab=sources` links instead of importing
their full collections. Curated topics link to `tab=notable-sources`.
The "Related topics" tab loads relationships only when selected, using
`with_links=1&annotate_links=1&group_related=1` for matching topics. It displays
Sefaria's visible grouped `related-to` links, deduplicated by slug and cached
for a day. Clicking a topic fills the search field with its original title and
starts a new search; English titles are searched directly without Dutch
retranslation, including on subsequent result pages.
Pagination replaces only the search-results panel, preserving the term overview,
topic tabs, loaded topic content, translation state and open result categories.
Its spinner and retryable errors stay inside that panel without scrolling the outer block.
Explicit searches scroll smoothly to the results with an offset
for the changing fixed menu; reduced-motion preferences disable animation.
Asynchronous Strong's details do not reposition the page to keep a verse result
visible: scrolling stays anchored to the outer search-result container.
In the Dutch interface its labels are localized and Dutch queries are automatically
translated to English before searching. The original query and English search term
are shown together; Hebrew queries are left unchanged. Successful query translations
are cached for a day, and translation failures stop the search with a visible error.
The close icon in the top-right corner clears results and aborts an in-flight search,
without clearing the input or changing the Bible passage.
The server calls `/api/search-wrapper` with ten raw hits per page, deduplicates
references and groups reusable English excerpts by source category. Pagination
uses Sefaria's `start` parameter and displays the current result page. It does not
display search highlights, because they can come from restricted editions.
Matching topics and shared title terms (`/api/terms/{name}`) appear separately;
terms are aliases or titles, not word definitions. Pagination is capped at offset
200, successful searches are cached for fifteen minutes, and network failures
remain visible. Search results are not necessarily curated commentary.

Step and Law of Messiah detail pages have a separate **Jewish Sources** card with
the `s_jew.png` icon and a floating-menu anchor. On both detail pages it sits near
the bottom, above related commandments.
Initial HTML rendering does not fetch Sefaria data. A dedicated asynchronous
endpoint reads the raw, canonical English title, bypassing translated model
descriptors. It extracts words directly from the title and public-domain
primary text in the bundled tagged KJV; neither a Sefaria topic nor a Sefaria
request is needed to suggest a word. Steps use their first primary reference;
laws use the first key NT reference, falling back to the first key OT reference.

Up to six deduplicated suggestions prioritize specific title words, reserve a
place for the primary passage where possible and use repeated passage words
first. Common grammatical filler is excluded, related inflections are grouped,
and generic God/Lord matches follow more specific terms. KJV idioms such as
"at hand" are ignored and "conversation" is interpreted as conduct. These are
heuristic suggestions, not a guaranteed semantic analysis of the passage.
Missing primary references are explicitly reported and use the title alone;
missing local text produces a retryable error inside the card. Known interface
translations are supplied locally; other labels keep the existing automatic
translation and original-text toggle. Detail fragment caches vary by the actual
render language.

Detail study actions share the public control styles: keyword buttons, English
usage translation, passage-study links, pagination, related topics and Sefaria
discovery links. The Jewish-source input uses the Bible Study search classes;
keyword, result and Jewish reading panels share the same neutral frame. Keyboard focus uses
the theme accent rather than the browser's blue mouse-focus ring.

Step and Law detail pages also have an independently loaded Strong's Dictionary
card with the Aleph image and a floating-menu anchor. It shares the keyword
request with Jewish Sources, but searches the local dictionary with
`mode=lexicon&study_scope=dictionary`, without fetching occurrence verses.
Dictionary keywords retain the matched English title/passage words instead of
Sefaria topic names: for example, Righteousness rather than Tsaddik.
Hebrew and Greek are initially enabled. Candidate controls reuse the Bible
Study renderer; selecting another word replaces the previous selection and its
dictionary detail panel. Bible Study itself retains its multi-selection behavior.
Pagination, retry and closing results remain local to this card.
The passage-study link appears below the candidate buttons, separated by a line,
and above the lemma-form notice. The parts-and-letters close control is omitted
only in the detail dictionary card.

Step and Law of Messiah detail pages default to a quieter reading view.
The optional "Show study tools"
control stores `read`/`study` under `jc_step_study_mode` in localStorage for all
steps and Law of Messiah commandments in that browser, without changing server-side
fragment caches. The existing storage key, events and `step-*` CSS hooks are shared
by both detail types so existing preferences remain valid.
A head-loaded shared script applies the preference before
painting and reports storage failures. Synchronized switches replace the Kids
shortcut at the top right and appear at the bottom of the compact navigation;
they also update the checkbox on either detail page. Their immediate brown tooltip uses
the same localized explanation as the detail settings card and also appears on
keyboard focus. Changing the preference elsewhere
stores it for the next detail visit without changing the content of other pages.
In the compact desktop menu the switch aligns right and shares menu-link typography;
on mobile it stays at the bottom.
Kids mode remains available in Site Settings.
The preference uses a light-red info panel and a larger checkbox; media language
selection remains in Site Settings rather than a separate card among resources.
The primary passage always retains its study controls. Other passages show their
text and Bible Study reference link, hiding commentary/original-text controls in
reading view. Native disclosures keep direct and indirect references open and
other reference types closed; study view opens all groups. Visitors can still
open or close individual groups.
On Law of Messiah pages the key NT and OT groups start open, and supportive groups
start closed. The first key NT reference (or the first key OT reference if no key
NT reference exists) retains its study controls, matching the keyword-source
selection. Rabbi commentary remains available in either mode.

The Strong dictionary and Jewish-source cards follow the other resources, just
above related Law of Messiah commandments. They are hidden in reading view and
their shared keyword request starts only on enabling study view. Questions follow
sermons, followed by songs. Questions and settings use shared detail partials.
The side menu on both detail types expands rightward on hover or
keyboard focus, retains tappable icon links on touch screens, and follows section order.
Its "On this page" header links back to the display preferences.
Choosing any menu link, including the header, collapses the menu.

Dutch detail searches explicitly send `query_language=nl` for manually entered
terms; generated English keywords, Strong's codes and Hebrew/Greek input skip
translation. The cached Sefaria query translator also supplies the English
dictionary term. Native Dutch matches are retained and merged with English
matches by Strong's code, including their lexical variants. A translation failure
is an explicit error, not an untranslated fallback. Other dictionary callers
keep their existing behavior unless they opt in.

Dutch-only search-translation notices use the same small italic attribution style
below the search labels. The Jewish-source description no longer includes that
notice inline.

Each selected word links to Bible Study with `dictionary_query` (its Strong's
code), `dictionary_language`, `dictionary_search_bible=1` and the selected Bible.
These parameters prefill the dictionary field, enable Bible searching and run
the search on arrival. Ordinary Bible Study visits keep their existing behavior.

The first suggested keyword loads automatically without scrolling or replacing
an already-entered search. Keyword buttons search their original English terms;
manual Dutch queries keep the existing query translation. The card reuses the
Bible Study tabs, related-topic exploration, lazy categories, licensed excerpts,
translation notice, original-text toggle and panel-local pagination. These are
thematic explorations, not assertions about a commandment's Jewish interpretation.
The NCV icon next to Blue Letter Bible identifies the Strong number in its
tooltip and opens a verse containing that number in the NCV app's BHS or CGT
view. Click the word there to open its details; the app's current link parameters
do not select a word.
The icon is hidden when the interface language is English.
It prefers the current verse when the NCV data identifies it unambiguously,
otherwise the first indexed occurrence. Links use exact numeric Strong fields
from the NCV 3.12.0 `HeWoorden`/`bhs` and `GrWoorden`/`CGT` CSV pairs;
ambiguous or differently formatted Strong fields are excluded. NCV's Hebrew
alternate verse numbering is matched to the study page's Hebrew numbering.
Initialize the `data/ncv_data` submodule and restart the website after updating
it; clear the original-text caches as well. Missing or invalid source data is
logged and disables the affected links. The NCV website may use a newer dataset
than the 3.12.0 snapshot used to find the links.
The result is an exploration, not a contextually verified translation: a meaning
found elsewhere may not fit the verse or grammatical form. Choices remain in
memory only while the page is open, including when a panel is closed and reopened.
Word-part choices can be typed as well as selected, and parts can be reordered
within a word. When contextual component order is known it follows the displayed
language; otherwise the original component order is retained. Grammatical plural
and dual endings are fixed descriptions, not translation choices or extra words.
Words with a single component share one row with their selection and meaning.
The apply button shows a snapshot beneath the original words, aligned with their
columns and using the same translation styling and grammatical-part colors. If
the selected word order differs from the original, the chosen phrase is also
shown below the columns. Reset removes the snapshot.
The current full word rendering is retained by default; combining word parts can
omit unlinked words such as articles and does not add words automatically.
OpenVertaling's concordance counts reviewed or high-confidence publisher links
to words or contiguous word groups conservatively matched to the bundled verse text; these are not
independently verified ground-text alignments. Translation counts count linked words
or word groups, not Hebrew or Greek tokens, and may be incomplete. The SV data
currently lacks Hosea word tags.
The separate ground-text total counts primary Strong tags per word from STEPBible
TAHOT (Leningrad/Qere and restored text, excluding LXX additions) or TAGNT NA28,
and shows both word occurrences and distinct verses; joined tags are counted once.
The occurrence button retrieves matching primary-text references on demand, with
repeated occurrences marked on their shared verse. STEPBible primary references
use English versification and are mapped to the study page's reference system.
The underlying edition and manuscript variants can change these totals. The existing
reference index deduplicates verses and is not used as a word-occurrence count.
Occurrence previews add a small Strong number after each reliably linked
translation word or word group in the first selected Bible. OpenVertaling uses
reviewed or high-confidence publisher links; Statenvertaling and KJV use direct
tags only when the displayed and tagged word sequences match. Other Dutch and
English translations use the existing source-derived word alignment, identified
by a tooltip as an estimate rather than a verified source link. Unsupported editions,
missing links and uncertain or multi-verse mappings remain unmarked without a notice.
See the local Bible data README for regeneration. Deploy the updated local Bible,
tagged Bible and translations submodules alongside the app.
Previous/next passage controls appear above and below the verses, including
after AJAX updates and in combined and verse-by-verse modes. Navigating from
the lower controls scrolls to the beginning of the newly selected passage.

The Dutch Bible Study page also shows a reference-information button beside the verse
actions for verses listed in the bundled Dutch Open Gods Word articles. The button
and data requests are omitted in English. Its inline panel
offers topic buttons and displays short source articles,
their review status and passage previews; place articles link to the source map
using its place ID. Article references beyond the first 20 are expandable.
Articles are indexed using Dutch reference numbering, mapped
to the study's Hebrew numbering only where unambiguous. Unsupported references
remain visible but cannot open an incorrect passage. The data import, sources
and licence information are documented in
[`data/ogw_reference/README.md`](../data/ogw_reference/README.md).
The import supports a manual preview and update; workers automatically reload a
replaced local dataset. The source's place-identification certainty is not a
human review of the article.

### Shared panels on other pages

Maimonides, steps, Law of Messiah and lessons use the same commentary handlers and
`WAJBibleStudyPanels` original-language controller as Bible Study. The base template
loads the shared script, preview template and styles once. Detail-page adapters only
provide the passage, selected translation and navigation destination; they do not
render their own word details.

Each original-language controller scopes DOM queries and interactions to its passage
root, so repeated verse numbers in different passages cannot affect one another.
Long original-language ranges are fetched progressively using the server's returned
verse range; cross-chapter references get a separate controller per chapter.
Occurrence buttons open the shared passage preview in the selected translation.
Its study button and Strong's links navigate to Bible Study on detail pages, while
the Bible Study page keeps its existing in-page passage navigation.
On step and Law of Messiah detail pages, each original-text verse header links
to that verse on Bible Study with original text enabled.

### Endpoints

| URL name | Purpose |
| --- | --- |
| `bible_study` | Page render, also honours deep links (`?book=&chapter=&start_verse=…`) |
| `bible_study_verses` | Verse text for one translation and verse range (cached 25 days) |
| `bible_study_chapter_meta` | Last verse number of a chapter, from `data/bible_study_chapter_index.json` |
| `bible_study_original_text` | Original-language words + Strong's candidates for a verse range |
| `bible_study_word_alignment` | Maps the words of a translated verse onto original-language word indexes |
| `bible_study_search` | Full-text search with reverse word study, or local Strong's dictionary/occurrence search |
| `bible_study_reference` | Local Open Gods Word reference articles associated with the selected verse range |

### Section headings in combined text

When "Combine verses into continuous text" and "Show section headings from the
translation" are enabled, API.Bible translations show their own editorial headings
from the book `/sections` metadata endpoint. The heading checkbox defaults to on,
is disabled and visibly unchecked in per-verse mode. Its combined-mode selection
is restored when switching back on the same page.
The `show_sections=0` URL parameter switches it off; AJAX and browser cache keys
also distinguish the setting. This
fetches titles and verse boundaries, not additional verse text. Only sections
overlapping the displayed source verses appear, including the active heading when
the passage starts halfway through a section. Source numbering is mapped to the
displayed Hebrew references; headings are not copied between translations. Book
metadata includes sections that begin in a previous chapter, unlike chapter lists.

Book metadata (including a 404 indicating no sections) is cached for the configured
25-day API TTL. Uncombined mode and local translations do not fetch API section metadata.
Both local OpenVertaling editions use their bundled headings through the same checkbox.
Transport/validation failures are logged and shown beside the translation while
leaving the verses available; failures are not cached. Metadata requests count toward
the normal device API quota.

Study verse requests explicitly exclude inline titles to avoid duplicates and titles
being appended to the preceding verse. Study caches use a new version to avoid
reusing old text with embedded titles. Headings are displayed separately and excluded
from the verse-copy controls.

In side-by-side combined columns, each displayed verse starts at the same height.
Heading slots reserve the same space in translations without that heading, and
headings within the text have a blank line above them. Combined verse ranges span
the height of the corresponding individual verses without duplicating their text.
Alignment is recalculated after loading, font loading and resizing; stacked mobile
columns use their natural heights.

### Cross-reference icons

Translations show one book icon after the verse text when cross-references are
available, in both display modes. It wraps only when the line has no room.
Hover to open the list; clicking or activating the icon opens the first available
reference. Selecting a reference opens the same passage preview used by Strong's
occurrences, showing the selected reference in the first selected translation.
Other references can be selected without navigating away.
The optional study button navigates to the selected passage. Escape closes the
preview and returns focus to the icon. Unavailable references remain visible but
disabled. Both combined and word-study modes use the same preview.

OpenVertaling supplies these references from its local JSON. The local Statenvertaling
also uses this metadata because that export explicitly pairs each verse with its
`sv1888` text. Its CrossWire verse text and Strong's data remain unchanged.
References are attached using the Dutch verse labels, not CrossWire's KJV storage
slots. This sharing is limited to the local Statenvertaling, not HSV or other editions.
Dutch targets are converted to Hebrew navigation, ranges retain their end verse,
and chapter-only references remain readable without a guessed verse link.
API.Bible translations
use passage JSON with `include-notes=true` and `include-titles=true`. The latter
is required because API.Bible otherwise also omits Naardense citation references
(`rq`). This metadata is separate from verse text; enabling titles here does not
enable the section-heading checkbox or insert headings in verses.
Structured `ref` IDs are extracted from cross-reference notes (`x`/`ex`),
citations, inline text and footnotes. Ordinary explanatory footnote text is not
displayed. Source verses come from note/text `verseId`, paragraph `vid` or verse
`sid` markers; references are not attached to a guessed source verse.
Availability depends on the publisher's edition: HSV includes references at
Genesis 1:1 and Naardense has citations at 1 Peter 3:12 and 3:14. The checked KJV
and standard ASV editions supplied none in 1 Peter 3 and John 3, even with titles
and notes enabled. Apart from the explicit OpenVertaling/Statenvertaling pairing,
references are never copied from another translation.
See the official [passage parameters](https://docs.api.bible/guides/passages/)
and [JSON format](https://docs.api.bible/resources/content-output-formats/).

Only the displayed source passage is requested, never an extra whole chapter for
a license-limited translation. An uncached passage adds one metadata API request
per source chapter, counted against the device quota. Raw responses use the
existing persistent API cache; parsed references, including empty results, use
Django cache with the configured API TTL without extending the source expiry.
Localized labels have separate cache keys. Split Dutch `2/3 Joh. vs.` references
with malformed short IDs are resolved from their explicit text and matching verse
number; other unverified targets remain unlinked. Parsed metadata uses a new cache version
so previously empty cross-reference-only results cannot hide citation references.
Existing plain-text prefetch does not
fetch this extra JSON metadata.

Known edition-specific source numbering is converted to Hebrew navigation.
Unverified, unsupported or unstructured targets remain readable without a guessed
link. Errors are logged and visibly reported without removing verse text or caching
the failed metadata. Offline mode reads previously cached metadata only.

### Hebrew verse numbering

Old Testament passage selection, original text and chapter navigation use TAHOT's
Hebrew references. Its paired English/KJV references provide the conversion to
source verses, including chapter changes (Hebrew Hosea 2:3 is KJV 2:1, and
Hebrew Joel 3:1 is KJV 2:28). Differing source references appear beside each
translation. The original-text and alignment caches distinguish reference systems.
Both OpenVertaling editions follow the Dutch Statenvertaling numbering in the
publisher's export: Psalm superscriptions are numbered verses, Hosea 2:3 is
Dutch 1:12, Joel 3:1 is Dutch 2:28, and Malachi 3:19 is Dutch 4:1.
Their verse caches use a new version to discard previously cached empty results
without invalidating other translations' verse caches.

The local Statenvertaling uses KJV storage slots, with embedded Dutch references
such as `[01:12]`. These determine its displayed numbering and the corresponding
HSV lookup outside Psalms; this assumes HSV follows those markers and is not an
independently verified mapping for every passage. In Psalms the local SV's embedded
markers are split to separate the title and body, while HSV uses Hebrew numbering.
Naardense is treated as Hebrew-numbered for Psalms, Hosea and Joel; the local Complete
Jewish Bible is treated as Hebrew-numbered for Hosea. Other profiles are not
verified: their technical status and profile limitations appear only in the
staff-only Bible cache management overview. Unchanged references display without
a verification warning. At known numbering differences with an unverified API.Bible
mapping, the same-numbered passage is shown in its normal translation card, with
one asterisk beside each affected translation's copyright explaining that
correspondence is uncertain. It is not treated as
a Hebrew match, used for word alignment, or included in cross-reference and
section-heading associations. API errors remain visible, and licensed range limits
and merged verse labels still apply. Actual split/merged verse-boundary notices
remain visible.

Psalm 30:1 is a Hebrew title and has no numbered KJV counterpart; a dash marks
the absence. For merged or split verse boundaries the complete source verse is
shown with a warning that it can contain adjacent Hebrew text. Ambiguous source
boundaries do not produce automatic translated-word alignments.

Concordance and KJV/local-SV search references are converted from English storage
numbering; HSV search references outside Psalms use the local SV markers as an
approximation. Unknown profiles cannot be converted reliably at known numbering
differences. Dictionary occurrence results display the Hebrew reference and
translation reference, and fetch translation text using that same mapping.
Detail-page links may explicitly request `reference_system=english`.
If such a range maps across Hebrew chapters, it must be opened as separate verses.

### OpenVertaling word alignment

The local OpenVertaling has a separate, pinned CC0 word-link import covering all
66 canonical books. Source, license, checksums and regeneration instructions are
in [`data/local_bibles/README.md`](../data/local_bibles/README.md). It supplements
the existing local Statenvertaling alignment only for the `openvertaling` edition;
the paraphrase and other translations continue to use their existing alignment.

For identical token sequences, punctuation and the publisher spelling `JAHWEH` →
local `YHWH` do not prevent matching. In changed verses, only tokens unique in
both texts and in a matching sequence of at least three tokens are considered.
A Dutch word must have a supported
review status, one Strong number, an exact word/occurrence anchor, and exactly
one clickable matching original-language token in the current verse. Ambiguous
versification, ambiguous changed text, repeated Strong numbers and multi-number links are
not guessed. Existing Statenvertaling-derived links take precedence if they
conflict; the source's remaining eligible links fill gaps. Thus the imported
record total is not the number of new clickable words.

The links are loaded locally, one compressed book at a time, with an in-memory
LRU and the existing per-verse alignment cache. They do not add API requests.
Restart processes and invalidate alignment caches after updating the data. A
missing or invalid data file is logged by the alignment endpoint.

### Automatic numbering checks and budgeted source acquisition

The staff Bible overview links to read-only automatic reports. There are no manual
checklists or approval controls. Historical checklist entries are archived by the
migration, not discarded. Reports do not automatically activate production mappings.
Console summaries show the translation ID and readable name from the already
loaded catalogue, without extra API requests. Missing catalogue names are explicitly
labelled as unavailable.

The script inventories provider book, chapter and verse IDs for every selected
book, and acquires missing risk passages directly. It does **not** use the study
display mapping, so an unverified mapping cannot prevent acquiring source
evidence. Only missing risk passages are fetched, not whole Bibles. Metadata alone
cannot establish that different translations' verses have the same meaning.

```bash
cd walkasjesus_website
./check_bible_numbering.sh
./check_bible_numbering.sh --translations=enabled
./check_bible_numbering.sh --translations=dutch
./check_bible_numbering.sh --books numbers
./check_bible_numbering.sh --bible-ids 89f6d2447cc48fbd-01 --books Joel
./check_bible_numbering.sh --max-requests 10
./check_bible_numbering.sh --cache-only --no-save --output /tmp/bible-numbering-report.json
./check_bible_numbering.sh --bible-ids 89f6d2447cc48fbd-01 --refresh
```

The default and maximum budget is **100 HTTP requests per run**, including
catalogues and failed attempts. There are no automatic retries or redirects.
Requests are spaced by 0.5 seconds (`--sleep` overrides). When the budget runs out,
the script stores progress and resumes on the next run, including after cache
expiry. The default is all books and translations present in the passage cache or
previously saved evidence, including disabled cached translations.
`--translations=enabled` selects all enabled API.Bible translations, and
`--translations=dutch` only enabled Dutch API.Bible translations. Explicit
`--bible-ids` select IDs outside the cache; combined with a non-default
`--translations` selection they are restricted to that selection.
Licence-limited translations such as NBV21/BGT are **not automatically
prefetched**; fresh cache entries can still add evidence.
`--language=nl` filters both reports and acquisition to Dutch translations from the
already loaded catalogue, without a network lookup. It intersects with `--bible-ids`
when both are given; absent catalogue languages cause an explicit error.
Book names are case-insensitive canonical names (`numbers`, `ChroniclesFirstBook`,
etc.); multiple names can follow `--books`. The local reference mappings supply risk
cases for OT books including Numbers, Chronicles and Malachi. Books without a local
mapping, including the NT, report `no_reference_mapping`, not successful verification;
their provider chapter/verse catalogues are still inventoried.

The database stores only provider IDs, verse-boundary observations and text-free
findings, not scripture text. Back up the database and keep it across deployments:
the separate API.Bible text cache retains its normal expiry and is not permanent.
`--refresh` restarts evidence collection for the selected books and unrestricted
translations; it ignores older cache entries and can span multiple runs. Run it
**once**, then continue without `--refresh` so progress is not reset each day.
Other books' saved evidence is retained. Restricted translations cannot be
automatically refreshed. Back up before refreshing, since the selected evidence
is reset before acquisition. `--refresh` requires saving and a positive budget.

For example, after deploying, run migrations using the application's virtual
environment:

```bash
cd /var/www/walkasjesus/current/walkasjesus_website/walkasjesus_website
BIBLE_API_OFFLINE=1 ./venv/bin/python manage.py migrate
```

A daily cron job using the production paths from the deployment can then be
configured as:

```cron
0 3 * * * /bin/bash /var/www/walkasjesus/current/walkasjesus_website/walkasjesus_website/check_bible_numbering.sh --cache-path /var/www/walkasjesus/current/walkasjesus_website/bible_api_cache.json --max-requests 100 >> /var/www/walkasjesus/current/walkasjesus_website/bible-numbering.log 2>&1
```

Ensure the cron user can read the application, use the virtual environment and
write the database, cache directory and log. Adjust paths to the deployment.
All numbering jobs using the same database must use the same cache path: the
cache-specific lock rejects overlapping checks for that path. The budget is per run, not a
shared daily quota: account separately for website requests and other cron jobs.
The default SQLite database is `BASE_DIR/db.sqlite3`; if `BASE_DIR` changes per
release, configure or link the database to persistent shared storage before
running migrations and cron.

The equivalent command is `python manage.py check_bible_numbering`. Both entry
points keep ordinary API.Bible access disabled **before Django starts**, including
catalogue loading by model imports. Only the dedicated, counted acquisition client
can make requests after startup. `--cache-only` or `--max-requests 0` guarantees zero
requests. `--no-save` skips database report writes, not source acquisition.

The command defaults to the API.Bible client's cache path; `--cache-path` selects
another existing file. Acquired text responses retain the configured 25-day TTL.
If the file is empty or contains invalid JSON, the check stops without modifying it.
Inspect the reported path and its size, stop any old cache-writing processes before
rechecking, and restore a valid backup if the file is damaged. Do not clear the cache
unless losing its contents is acceptable. All cache-writing processes must run the
current version so they use the same locking and atomic-write mechanism.
Only fresh, expiry-bearing text-passage entries are examined; expired
entries, legacy entries without a usable expiry, unsupported content formats and
entries whose remaining TTL exceeds the configured 25-day lifetime are excluded.
`untrusted_ttl` counts cache entries whose remaining lifetime exceeds that TTL;
it does not itself mean a numbering error. Missing data remains incomplete when
the budget or licence prevents acquisition. The
command does not inspect Django's derived text cache because it often lacks the
original provider verse markers.

Reports identify missing requested verses, malformed/overlapping verse markers,
empty verse text, conflicting boundaries and merged ranges. Provider chapter/verse
catalogues supply chapter inventory counts; a missing cached chapter is not treated
as missing from the translation. For selected OT books the
local STEPBible mapping supplies expected risk cases; cached Hebrew or English
references are only **available source evidence**, not proof of correct
translation boundaries. Book catalogues can mark OT checks inapplicable to
NT-only editions. Equal counts do not prove equal verse boundaries.

By default the latest text-free report is stored in the read-only admin overview.
`--no-save` avoids database writes;
`--output` also writes JSON without scripture text. `--fail-on-findings` exits
nonzero when structural findings need attention. No finding, missing cache data,
or successful scan automatically confirms a translation.

Naardense Joel was explicitly checked against provider metadata and passages:
four numbered chapters, Joel 3:1–5 containing the Spirit-outpouring passage, and
Joel 4:1–21 containing the nations/judgement passage. Its study mapping uses Hebrew
chapter numbering, rather than KJV Joel 2:28–32 / 3:1–21. Regression tests cover
both chapter transitions and final verses.

### Text search and dictionary word study

Three matching search boxes are shown in Settings:
**Search Bible passage**, **Search words in Bible translation**, and
**Search words in Strong's Dictionary**.
The three boxes sit side by side on desktop and stack on smaller screens. Each has
its own input and Search button. **Search words in Bible translation** has Options
beside its search button; dictionary results have separate Bible occurrence Options.
Passage search retains
autocomplete and Enter-to-open behavior. The other boxes retain independent query
text and route directly to their respective search methods on Search or Enter.
The second box always uses `mode=text`: it searches the first selected translation
without original-word analysis, candidate filtering, or an alignment warning. The
word-study checkbox and Search method selector have been removed. The
selected translation and query appear while searching; the current page of verses
is shown as soon as it arrives, without waiting for the reference ranges of other
pages. Those ranges are filled in progressively; failures leave results usable and
show a warning. A newer search or page selection supersedes pending range updates.
Options and Apply
apply only to this text search (scope, page size, sorting, fuzziness, exact phrase).
Dictionary occurrence options reuse the same template and scope controls, with
independent Bible section/book range, page size and canonical/reverse-canonical
order settings. Spelling, exact-phrase and relevance controls appear only in text
search, since occurrence search matches Strong's codes rather than translation text.
Defaults remain the whole Bible in canonical order, 50 results per page. The Original
language checkboxes are directly in the third box: Hebrew (initially checked) and
Greek. Check either or both; searching with neither selected shows an explicit
validation message. There is no dropdown or extra dictionary description below Search.
Word study is shown only by the third box's dictionary search.
**Also search Strong in Bible** is unchecked by default. Enabling it fetches
occurrences automatically. Otherwise the existing local dictionary endpoint is used
without `study_scope=all`: dictionary matches are paged locally, and selected
lemma details use only local Strong's data. Selection changes in this mode do
not fetch Bible verses. **Search selected words in Bible** explicitly fetches
occurrences of selected codes in the first selected translation, without
changing the checkbox preference. Clicking it scrolls immediately to the verse
results (or their loading message), below the dictionary details. In comparison
mode it scrolls to the uppermost result panel, including when the columns stack. The
occurrence results show the selected translation and words immediately, then load
the current page in small batches as verses become available. An error leaves any
already loaded verses visible. The loading message distinguishes local dictionary
searches from Bible occurrence searches. The button is disabled when nothing is selected.
Only this explicit button activates result scrolling and late-detail scroll
correction. Selecting or deselecting word buttons resets that behavior and restores
keyboard focus without scrolling. Applying occurrence options searches the same
selected codes without activating result scrolling. Scope filters apply to verses,
not to the validity of selected dictionary entries: selections with no occurrences
in the chosen scope produce an empty result rather than a selection error.
In comparison mode, each selected word has its own occurrence results and pagination
below its details; on narrow screens the two columns stack.
Dictionary result summaries show the query followed by each selected Strong's code
and its dictionary lemma. The pagination line shows the reference range without
repeating those codes. Multiple selections keep each code paired with its own lemma.
The introductory paragraph is omitted to keep Settings compact. A compact Legend
button sits at the right of the Settings heading, moving onto a separate line on
phones. Its accessible label and tooltip retain the longer explanation. The full-width,
initially collapsed legend explains the three searches, text options, dictionary
selection and paging, translations, passage navigation, combined/per-verse display,
original-word details, word-link limitations, commentary and data sources.

#### Legacy reverse-word endpoint

The API still supports `mode=verses` for existing clients, but the page no longer
uses it. In this legacy mode, **Original-word study** appears above verse results.
The candidates come from the words matched across the complete search, not from a
generic dictionary guess. KJV and compatible Dutch editions use the existing local
Strong's tagging and word alignment; other Dutch/English editions use conservative source-derived
estimates. Other editions, or Dutch text that differs too much from the tagged
Statenvertaling, may remain unaligned. The UI says so rather than inventing a root.
The panel reports how many search results could not be aligned reliably, including when
some candidates were found. No candidates is not proof that no Hebrew/Greek equivalent
exists. API.Bible's default `AUTO` fuzziness can return many verses without the literal
query word; reverse study only links literal query words (and English inflections).
Thus a search for Dutch `leef` does not automatically analyse every occurrence of `leven`.
Combined-verse results (such as BGT's `GEN.6.3-GEN.6.4`) are aligned as one passage,
while candidate details retain the individual verse and original token index.
Hebrew service prefixes are not presented as root candidates. NT results retain
their actual Greek originals. Multiple Strong's words can match the same search term.
Candidate buttons are multi-select filters and load the same full Strong's renderer
used by the original-text panels. Their Hebrew lemmas reuse the shared root/service
classification and colors: dark brown (`#3d2f08`) for roots and gray (`#757575`) for
service words, matching the Strong's details. Analysis uses local STEPBible/tagged data and does
not fetch an original Bible translation or auto-translate definitions.

Only the first candidate starts selected, filtering verses immediately.
Selecting additional words includes their related verses. Deselecting one removes verses linked
only to that word, across every result page; verses linked to another selected
word remain. Only verses linked to selected candidates remain. Deselecting all
shows no verses. Selection is retained during pagination and resets on a new search.
Every page button shows the range of verses actually present on that page, including
after filtering and in dictionary mode.

Verse-backed candidates retain matched token indexes. Their details use the exact
STEPBible form from a displayed verse (or the first matching occurrence if none is on
the page), components,
grammar and letter total, just like clicking the original text. The candidate button
uses that same occurrence form, without transliteration; dictionary-only buttons
show the lemma. On the Dutch site, candidate labels and dictionary word components
prefer the local Statenvertaling rendering over the English lexicon gloss.
Complete-search snapshots are cached separately by interface language.
English lexicon definitions remain source text unless explicitly translated.
Dictionary-only
details explicitly show a lemma, with its tagged lexical component but no invented
verse-specific morphology. Lexicon searches preserve the matched extended Strong's
variant instead of always loading the first variant of the base number.
For example, H2416A has the lemma `חַי` (18), but Genesis 1:20 uses the feminine
singular adjective `חַיָּ֑ה` (23). Neither form is an error; lemma and inflected form
must not be presented as interchangeable. H2416 also groups other lexical variants.
All Hebrew Strong's details open **parts and letters** by default. Component Strong's
numbers jump to their explanation within the same detail panel, opening a collapsed
explanation when necessary and leaving room below the fixed navigation menu.
Extended codes such as H3867A link to the base H3867 explanation when there is no
exact variant card. The word and section title form a clickable header with a
plus/minus indicator to collapse or reopen the analysis. **Grammar explained** and
**Letter values** are separate disclosures, collapsed by default.
Hebrew/Aramaic **Grammar explained** breaks STEPBible morphology into source-based
attributes; supported verb, common noun and personal suffix codes also show the
corresponding code characters. Hebrew verb stems use the shared stem tooltips.
Where the STEPBible surface segments and morphology codes align one-to-one,
each code shows its source word segment; otherwise it is identified with the
complete word form without guessing a segment. Strong numbers and contextual
glosses accompany a segment only when all source segments and displayed
components align. Strong numbers in grammar link to their available explanation
in the same panel, using the same matching as the component list.
For Hebrew verb forms with confidently separated inflectional parts, selected simple
verb forms without an ending, and noun forms with a confidently separated ending
replacing a final He, grammar compares the unpointed STEPBible lemma with the
displayed stem. A red underlined letter
marks a lemma consonant absent from the form; this is a spelling comparison, not a
claim that every marked letter is a missing root radical. The verse text and its
gematria remain unchanged. Only a single, unambiguously positioned missing consonant
is marked; other or ambiguous forms are not reconstructed. These rules do not provide
a complete linguistic analysis of every Hebrew word.
A possessive suffix explanation already covered by its aligned
structured analysis is not repeated in the component list; other suffix
explanations remain. Difficult terms,
including construct and absolute forms, have accessible explanations on hover
and focus. Word segments use the original-text Hebrew font at 1.5rem.
Hover or focus explanations cover the seven common Hebrew stems and distinguish
Pulal from Pual; short examples are illustrative, not automatic translations.
The lower lemma/candidate letter-values
disclosures share the layout of the English usage overview.
Aramaic stems do not receive Hebrew-specific explanations. Unknown codes retain
the existing source description rather than a guessed breakdown. These analyses
describe the selected occurrence, not every occurrence of its Strong number.
STEPBible attachment separators (`/` and `\`) are removed
from Hebrew display lemmas; they are source notation, not Hebrew letters.
Search details also have a top-right close button
inside a shared border enclosing both the large Hebrew word and its analysis;
click its summary to reopen. An outer border groups the word analysis and its Strong's
cards. Hebrew details omit the duplicate standalone direct gloss and grammar lines,
as does search word study; Greek original-text details retain them.
Hover synchronization preserves token index zero, including the first word in a verse.
Each Strong's card is a keyboard-accessible collapsible
disclosure with a plus/minus indicator. Duplicate verse buttons, the occurrence-form
caption, and the "Show verses with this Strong's number" button have been removed.

The third box's **Hebrew** and **Greek** checkboxes filter
dictionary matches before pagination, without removing translated full-text
verse results. Select Greek or both to include NT original-word candidates.
The endpoint parameter is `original_language=hebrew|greek|both`, defaulting to
`hebrew`; occurrence searches must match the selected language.

Use the third box, **Search words in Strong's Dictionary**, to search
local lemmas (also without vowel marks), transliterations, English short glosses,
Strong's numbers, and available Dutch tagged renderings. Only the first match is
selected automatically. Selected words show their details and the union of their occurrence
verses in the first
selected translation. These are occurrences of the original Strong's number, so the
displayed translation need not contain the originally typed search word. The API still
supports book scopes, page size and reverse-canonical sorting, exposed by the
dictionary results' Options button. Verse retrieval uses the existing cache and quota
accounting; unavailable verses and quota failures are reported explicitly.
Concordance references are sorted canonically and deduplicated. STEPBible's KJV
alternate numbering is used for KJV/SVV editions (for example 2 Corinthians 13:14);
other NT editions use its NRSV numbering. Unnumbered Psalm headings (verse 0) are
excluded from the numbered-verse results.

The search endpoint accepts `mode=verses` (default), `text` (text only), `lexicon`, `detail`, or `strongs`.
`detail` and `strongs` require a valid H/G number in `query`. Full details are loaded
for selected candidates. The page sends `study_scope=all` for dictionary selection;
text-only search uses ordinary result pages and performs no alignment. Legacy
`mode=verses&study_scope=all` retrieves all API result pages in batches of 100 and
caches the complete result/alignment snapshot. Dictionary mode
accepts `selected_strongs` (comma-separated base codes, empty for none), keeps all
candidate buttons visible, and fetches only the requested page of occurrence texts.
Omitting `selected_strongs` selects the first dictionary candidate.
The union uses the extended lexical variants matched by the dictionary rather than
unrelated senses sharing a base number. Legacy calls without `study_scope=all`
retain their page-based behavior. Quota exhaustion during collection returns an
explicit error, never a partial result claimed to cover the complete search.

Local Statenvertaling and CJB full-text searches read their bundled verse data and never
call API.Bible or consume API quota. They support case-insensitive whole words (all
query words must occur), quoted contiguous phrases, ranges, sorting and pagination.
For local translations `AUTO` and `0` both use literal matching; numeric fuzziness above
zero is explicitly unsupported. Local result snapshots are cached before pagination.

The two search modes deliberately need not return the same original words. Full-text
search analyses the selected translation (and API spelling/fuzziness options);
dictionary search matches lexical labels and original forms. Previously, reverse
word study only analysed the first/current page, which hid candidates found later
in the Bible. For "tree", dictionary examples include H5158B (palm-tree, Numbers
24:6, rendered "valleys" in KJV) and H363 (Aramaic tree, Daniel 4); different lexical
meanings and translation choices still explain differences after whole-search analysis.

The shipped primary KJV chapter index covers all 1,189 chapters, including Psalm 77
and three-digit Psalm numbers. Rebuild it without spending API quota using the bundled
tagged KJV data:

```sh
python manage.py build_bible_study_chapter_index --local-kjv
```

Translation-specific chapter metadata takes precedence over this primary fallback.
Explicit passage ranges can also be submitted before autocomplete metadata has loaded.
API.Bible text markers such as `[1-4]` (for example BGT Titus 1:1-4) are treated as a
single combined text block, not discarded or artificially split into separate verses.
When requesting an individual member of such a group, the API's combined text is shown.

### Query/state parameters

`book`, `chapter`, `start_verse`, `end_verse`, `bible_id` (repeatable, up to 4 columns),
`show_original`, `combine_verses`. `combine_verses=1` shows one block per translation;
`combine_verses=0` shows one card per verse — **word linking only runs in this mode**.
The info icon next to the "Combine verses" checkbox (`.bs-combine-help`, CSS-only tooltip with
`white-space: pre-line`) explains this on/off difference to users; keep it in sync when the modes change.

---

## 2. Data sources

Everything below is local; no third-party call is made for word data.

| Folder | Content | Licence |
| --- | --- | --- |
| `data/stepbible/Translators Amalgamated OT+NT/` | **TAHOT** (Hebrew OT) and **TAGNT** (Greek NT): every original word with its Strong's tag, morphology and a *contextual* English gloss | CC BY 4.0 |
| `data/stepbible/Lexicons/` | **TBESH** / **TBESG** brief lexicons, **TFLSJ** full LSJ | CC BY 4.0 |
| `data/strongs/` | OpenScriptures Strong's dictionaries (`strongs_def`, `kjv_def`, `derivation`, `pron`) | Public domain |
| `data/lxx_greek_to_hebrew.json` | Greek→Hebrew equivalents derived from Septuagint usage (built by `build_lxx_greek_to_hebrew_index`) | derived |
| `data/tagged_bibles/kjv/` | **Word-level Strong's tags for the KJV**, one gzipped JSON per book, plus `_usage.json.gz` | GPL (CrossWire `KJV` module) |
| `data/tagged_bibles/svv/` | **Word-level Strong's tags for the Dutch Statenvertaling**, same format | Public domain (CrossWire `DutSVVA` module) |
| `data/local_bibles/statenvertaling/` | The plain Statenvertaling verse text, served as a selectable translation | Public domain |

Verse text itself comes from API.Bible, from the local Complete Jewish Bible JSON, from the bundled
Statenvertaling, or from the Scriptura/Sefaria integrations, depending on the selected translation.
Bibles that carry `is_local_source = True` never consume API.Bible quota. `data/tagged_bibles`
is a separate Git submodule; its own [README](../data/tagged_bibles/README.md) documents the
sources and regeneration. Run `./update_tagged_bibles.sh` from `walkasjesus_website` to initialise
the pinned revision and print the data version currently in use.

---

## 3. The original-language panel

`original_text_payload(book, chapter, verse)` in `lib/strongs_service.py` builds one payload per
verse, cached 30 days under `bible_study:original:v57:…`:

TAHOT references use the primary English/NRSV verse numbering, with differing Hebrew
numbers in parentheses (for example `Psa.51.7(51.9)`). Word lookup and occurrence links
use the primary reference; the parenthetical annotation must not prevent a match.

1. Scan the TAHOT/TAGNT file for the book and pull every row whose reference matches the verse.
2. `_parse_stepbible_row` extracts per original word:
   - `surface_text` — the pointed Hebrew / accented Greek form,
   - `transliteration`,
   - `context_translation` — **the contextual English rendering of this exact occurrence**
     (TAHOT column 3, TAGNT column 2, e.g. `[the] sons of`, `loved`),
   - `translation_label` — the lexical gloss (TAGNT column 9),
   - `grammar` — the morphology code,
   - `strongs_numbers` — every Strong's tag on the word, prefixes and suffixes included.
3. For each Strong's number `_candidate_payload` merges:
   - the STEPBible brief lexicon entry (lemma, gloss, structured `__1. __2.` senses with refs),
   - the OpenScriptures entry (`strongs_def`, `kjv_def`, `derivation`, pronunciation),
   - a usage outline with reference counts, root words, and (Greek only) likely Hebrew
     equivalents from the LXX index.
4. The token also gets `context_gloss` — the deduplicated contextual rendering. This is what the
   "Direct gloss" line shows and what the fallback alignment scores against.

If a verse has no STEPBible rows (rare versification differences) the payload falls back to plain,
non-clickable tokens so the UI degrades gracefully.

### Glosses in the interface language

`localized_original_text_payload(book, chapter, verse, language_code)` wraps the payload above and,
for languages listed in `GLOSS_SOURCE_BY_LANGUAGE` (currently `nl` → `svv`), adds two things the
word-level tagging makes possible:

- `word['local_gloss']` — how that tagged edition renders **this exact occurrence**, resolved with
  the same run→token logic as the word links (§4a). Words the edition left untagged fall back to
  the most frequent rendering of their Strong's number, so the panel is never half English.
- `candidate['local_usage']` — the concordance `[{label, count, references}, …]` of every rendering of that
  Strong's number in the tagged edition, most frequent first (`_usage.json.gz`, top 15 per code,
  ~14 000 codes per source). For H1121 the Dutch list reads *zoon 1774, kinderen 1773, zonen 810,
  oud 133, mensenkind 98, …* — the Dutch equivalent of the KJV usage line.

The word cloud prefers occurrence-specific `display_gloss_parts`: verified OpenVertaling word links
in Dutch and KJV tagged words in English. Ambiguous or missing links fall back to `local_gloss` and
the existing direct gloss; Dutch concordance usage remains based on SVV. OpenVertaling references
follow the same conservative versification rules as the study text.
Brown marks a linked lexical rendering and gray a grammatical component. Nearby unlinked
OpenVertaling prepositions, articles, possessives and subjects are included only when supported by
the Hebrew component or verb morphology; their tooltips distinguish them from word links. Where a
possessive is not adjacent, an unambiguous KJV occurrence and its Hebrew suffix can support an
inferred Dutch possessive. Inferred words are marked in their tooltip, not presented as OpenVertaling
links. KJV grammatical particles, prepositions, suffixes and auxiliaries are distinguished from
lexical words using the Hebrew analysis and component glosses; unresolved words remain uncolored.
KJV tagging can assign several translation words to one original token. The conservative Hebrew
context refinement described below can split such groups; a tooltip identifies reassigned words.
Remaining group colors do not necessarily correspond to separate Hebrew letters. Where a directly
adjacent Dutch subject conflicts with a masculine singular Hebrew verb, the panel notes the difference
in the Strong details, not the word cloud, without asserting the identity of the subject. The details
show the same complete contextual gloss as the word cloud, and associate its parts with Hebrew
components only when the component can be identified unambiguously. Thus a translation's subject
is not falsely attributed to a masculine verb form. These analyses are not a complete translation or
a substitute for context.

The client renders `local_usage` as an ordered list headed with `payload['local_source_name']`. Each item in
`local_usage` and each node in the *Outline of Biblical Usage* with Bible references carries a count
button (e.g. `(203x)`); entries without references remain plain list items.
Verse occurrences and dictionary details share the same concordance data and renderer. A dictionary
lemma has no verse-specific gloss or inflection; an occurrence uses the actual verse payload.
Clicking it opens the integrated **Occurrence Viewer** dialog:
- The upper area displays the text for the currently selected verse in the active translation.
- The lower area displays range buttons chunked in blocks of 25 (e.g. `1. Gen.1:11–Gen.24:60 (25x)`),
  along with all 25 verse buttons for that chunk.
- Clicking any verse button immediately retrieves and displays its text in the upper preview area
  without leaving or duplicating the popup.
- The summary accurately states total occurrences and verse count (e.g. `203x (in 185 verzen)`).
- The existing **Translate** button still machine-translates lexicon definitions. Translation requests
  are versioned and queued sequentially to avoid provider rate-limit bursts.

Cached 30 days under `bible_study:original-local:v55:<reference-system>:<source>:<book>:<ch>:<v>`.

### Hebrew composition and letter information

Hebrew word surfaces use the dark original-text brown (`#3d2f08`) for the lexical root/stem component and gray
for tagged or confidently inferred prefixes, suffixes and grammatical components. This applies to the verse
sentence, word buttons and selected-word details; a legend explains the colors.
Coloring follows STEPBible component boundaries, supplemented by the morphology and
lemma checks described below. If the components do not cover the displayed word exactly, it stays
unsegmented. Vowel points, accents, punctuation and copyable text are preserved.
The lexical component is not necessarily a reconstructed three-consonant root.
For unambiguous hollow Piel forms such as Psalm 23:3, the person prefix is
separated; a repeated final radical remains part of the verb stem rather than
being presented as an independent service word.
Hebrew lemmas beside Strong's numbers use the same colors in Bible Study and inline
details: lexical lemmas are brown, tagged service/grammatical lemmas are gray.

Strong's usage outlines explain the Hebrew verb stems Qal, Niphal, Piel, Pual,
Hiphil, Hophal and Hithpael/Hitpael in hover/focus tooltips. Explanations are Dutch
for the Dutch interface and English otherwise, and describe typical functions
rather than a fixed translation. The same helper is used in inline Strong's
details and retains tooltips when definitions are translated or restored.

For Hebrew TAHOT rows, column 11 encodes the tagged pieces of a word, for example
`H9003=ב=in/{H9036=Op2m=you}`. The parser aligns those pieces with the slash-separated Hebrew
surface in column 1 and labels the STEPBible grammatical codes as prefixes, roots or suffixes.
TEHMC supplies explanations for morphology codes such as `HRd` (definite preposition) and `Op2m`
(object suffix, second-person masculine plural). For Dutch, each piece uses its exact Statenvertaling
rendering when available; otherwise its short gloss is localized. A word can consist only of
attached grammatical parts, with no separate lexical root tagged.
For common service prefixes and directional/emphatic suffixes, the component also shows
possible meanings separately from the occurrence gloss. These are contextual possibilities,
not interchangeable translations of the current verse. A final waw is interpreted using
its tagged morphology or a confidently inferred verb ending: possessive, object, subject
and plural verb endings do not have the same meaning.
When the morphology aligns one-to-one with the tagged components, standalone prepositions,
relative and subordinating particles, and negation are also classified as grammatical.
STEPBible's internal component-origin/analysis-boundary note and repeated lexicon
lemma attribution are not shown in word details; dataset attribution remains
available in the legend.

Hebrew punctuation, including the verse-ending `׃`, is gray rather than part of the lexical word.
Tagged section markers `ס` and `פ` are also gray and excluded from letter tooltips and gematria.
The component details show the actual STEPBible-tagged punctuation and explain its function,
including maqqef, paseq, sof pasuq, section markers and inverted nun.
The dictionary
lemma is retained separately while the component shows the actual pointed form in the verse.
For Hitpael verbs, morphology plus an exact consonantal lemma match identifies the regular
two-letter stem prefix (for example `הִתְ`, `מִתְ`, or `יִתְ`). This prefix has no separate
Strong's number: it is verb-stem formation, not an independent service word or a fixed translation.
Imperfect and consecutive verb forms are split at their person prefix (Aleph, Nun, Tav or
Yod) when morphology and the consonants support the tagged lemma, including selected
Qal forms whose initial Yod is absent and whose person prefix carries Tsere, as well as matching
weak final-he lemmas. Recognizable second-person feminine singular `י`, feminine-plural
`נה`/`ןָ` and masculine-plural `וּ` endings are separated when the remaining stem still matches.
Feminine singular construct
nouns ending in `ת` are split when their lemma ends in `ה` and the other consonants match.
The same lemma and morphology checks recognize selected Qal, Piel and Hiphil perfect endings,
Niphal perfect prefixes and endings where the stem matches the lemma, including selected
initial-nun, initial-yod, final-he and doubled-root weak forms. The checks also recognize regular
Niphal participle prefixes and plural endings, selected masculine Hiphil participle
prefixes and plural endings, selected Qal participle and imperative endings, and matching noun
plural endings, including some lemmas already recorded in the plural. For example, Exodus 6:7
separates the Hiphil participle prefix in `הַמּוֹצִ֣יא`, and Job 12:6 separates the Hiphil
perfect prefix in `הֵבִ֖יא`. Matching Piel masculine singular participle prefixes, selected
feminine perfect and imperative endings, selected Niphal infinitive prefixes, regular dual noun
endings, and matching adjective gender and number endings are also separated. The irregular
plural stems of `בַּת` (H1323), `אָחוֹת` (H0269), and
`חַטָּאת` (H2403) are recognized, including construct and possessive forms such as
`בְּנוֹת` and `אַחְיוֹתֵיהֶם`. In Ezekiel 16:52 the distinctive `אַחְיוֹתֵךְ` is
treated as plural despite the singular STEPBible tag, consistent with the plural form
in BDB and the Bible Hub interlinear; other ambiguous singular forms retain their source tag.
Some Qal weak-verb forms are recognized when assimilation is supported by the pointed
spelling, and regular feminine construct-plural endings can precede a tagged possessive.
For example, Genesis 26:35 separates the person prefix and ending of `וַתִּהְיֶ֖יןָ`
and the construct ending of `מֹ֣רַת`. Uncertain forms remain unsplit: a brown lexical
component may therefore still include an inflection that the data cannot reliably isolate.

The original-text data retains heuristic flags for potentially incomplete analyses and selected
possible overlaps between a stem and an ending. These flags are not displayed as question marks
or underlines. They are editorial inferences, not confidence scores or explicit STEPBible letter
boundaries, and do not detect every uncertain form.

Each component's details identify whether it comes from a STEPBible tag, was inferred from the
word form and morphology, or is a STEPBible lexicon lemma. A source tag does not certify the
displayed boundaries or role: the analysis can adapt them.

The manually assessed test cases in
[`testdata/hebrew_segmentation_reference.json`](testdata/hebrew_segmentation_reference.json)
record expected letter roles for 16 words and cite interlinear or lexicon sources. The Django
test compares each pointed Hebrew letter and role with this fixed fixture. The sources support
the forms and morphology, but the letter boundaries are editorial judgments, not independently
certified annotations or proof of Old Testament-wide accuracy. Run the test from
`walkasjesus_website`:

```shell
./venv/bin/python manage.py test walkasjesus_app.tests.DutchOriginalTextTestCase.test_reference_set_preserves_reviewed_letter_roles --noinput
```

The large Hebrew word distinguishes lexical roots from attached grammatical parts by color.
Clicking the word or its question-mark icon expands the parts-and-letters panel.
Hovering or focusing a Hebrew letter uses the shared brown tooltip to show its name, approximate
pointed sound, standard numerical value, and a traditional pictorial association. Vowels are
included (for example, shin with qamats is `shā`); macrons describe vowels, not word stress.
Sheva is shown as `ə / ∅` because its pronunciation depends on context. This is a letter-level
reading aid, not a complete phonological transcription. The association is explicitly labeled as interpretive background, not the
meaning or translation of that letter. The word total uses standard Hebrew gematria (mispar
hechrechi): consonants count, vowel points and cantillation marks do not, and final forms use the
same values as their regular forms (for example, final mem ם = 40). Gematria is a letter-value sum,
not a method for deriving the word's translation.

---

## 4. Linking the translated text to the original words

Goal: hovering *children* in the KJV highlights בְּנֵי, and clicking it opens H1121 — expanding the
original-text panel first if it is collapsed.

`english_alignment_payload(book, chapter, verse, verse_text, tagged_source, allow_scoring)` returns

```json
{"tokens": [{"text": "children", "word_index": 2}, {"text": " ", "word_index": -1}],
 "aligned_count": 19, "method": "tagged"}
```

`word_index` is the index into `original_text_payload(...)["words"]`; `-1` means unlinked. The
token list re-creates the verse verbatim (punctuation and spacing included), so the client can
replace the paragraph HTML without changing the visible text.

The verse endpoint passes `anchor_language` (`nl` or `en`) to distinguish direct source
links from estimates for other editions. There are three strategies.

### 4a. `method: "tagged"` — direct Strong's lookup

Used when the selected translation can be matched against a word-level tagged edition.
`TAGGED_BIBLE_SOURCES` in `lib/strongs_service.py` lists them and
`_tagged_source_for_bible()` decides which one applies:

| Key | Tagged edition | Applied to |
| --- | --- | --- |
| `kjv` | CrossWire `KJV` — King James Version (1769) with Strong's Numbers and Morphology | abbreviation `KJV`/`KJVCPB`/`AKJV`/`AV`, or a name containing "King James" |
| `svv` | CrossWire `DutSVVA` — Statenvertaling met Strong-nummers | every `nl` translation |

`data/tagged_bibles/<source>/<Book>.json.gz` stores each verse as runs of words with the Strong's
number that edition's tagging assigned to them:

```json
"1": [["H7225", ["In","the","beginning"]],
      ["H430",  ["God"]],
      ["H853 H1254", ["created"]],
      ["H8064", ["the","heaven"]], …]
```

Mapping a run to an original word:

1. Build `code → [original token indexes]` from the verse payload, in reading order.
2. Inside a run, prefer a **content** code over a grammatical one
   (`H853`/`H854` object marker, `G3588` article) — that is why `H853 H1254` resolves to בָּרָא
   and not to אֵת. Old Online-Bible parsing codes (`H8804`, `G5656`, …) are already dropped at
   build time because they are above the highest real dictionary entry (H8674 / G5624).
3. When a code occurs several times in the verse, take the **nearest still unused** occurrence to
   the previously assigned token, preferring forward on a tie. This keeps repeated verbs
   (`came … came` in Exodus 1:1) in order while still allowing the translator's re-ordering
   (`he gave his only begotten Son` vs. `υἱὸν αὐτοῦ τὸν μονογενῆ ἔδωκεν`).
4. For KJV Hebrew, split a group when an adjacent, otherwise unassigned Hebrew word has an exact,
   unambiguous contextual gloss in the group. A conjunction grouped with a different word can be
   assigned to an adjacent tagged waw when the candidate is unique and does not already have an
   English conjunction; otherwise the unsupported conjunction is left unlinked. These are editorial
   inferences, not independent KJV tags. The same refinement is used for original-word glosses,
   translation links and reverse search. For example, Genesis 29:32 separates “And” from “Leah”
   and “now” from “therefore”.
5. The shown edition is never byte-identical to the tagged module — the API.Bible KJV differs in
   pilcrows and punctuation, and the HSV is a whole revision of the Statenvertaling. An LCS pass
   transfers the mapping from the tagged word sequence onto the displayed word sequence, matching
   words after stripping diacritics and allowing a short suffix difference (`beginne` ↔ `begin`).
   The legacy transfer discards results below 60 % word coverage. The verse endpoint and reverse
   search additionally reconcile the result with the source anchors below: only an identical
   source word sequence retains direct status; other editions use conservative per-word estimates.
   Punctuation, case, diacritics and OpenVertaling's supported JAHWEH/YHWH substitution do not
   change that identity.
6. For SVV, a Strong tag attached only to Dutch function words or separable particles may be a
   phrase-boundary misalignment. The runtime and index builder use reviewed/high-confidence
   OpenVertaling links from the corresponding verse after the existing versification crosswalk,
   then move it to a uniquely aligned content word. Dutch `terug-`/`weder-` word forms are treated
   as alignment equivalents. Separable particles can also be merged into a same-code content-word
   tag already present in that verse, including when separated from the verb by intervening words.
   Ambiguous ties and unsupported function-word tags remain unchanged.

### 4b. `method: "anchored"` — source-derived links for other editions

Dutch editions such as Naardense and NBV21 use both the local Statenvertaling tagging and
OpenVertaling's reviewed/high-confidence links for the **same verse**. Other English editions
use the refined KJV tagging. The existing safe reference-numbering helpers are reused; ambiguous
verse mappings and ambiguous OpenVertaling Strong occurrences do not supply anchors.

- Exact content words may move within the verse; they must occur only once in the target and
  have one unambiguous original-word target in a supporting source.
- An exact, unique phrase of two to six words may carry a pronoun or article along with a
  content word, but only when the entire phrase belongs to one original token in the source.
- Conflicting proposals, repeated ambiguous words, unsupported synonyms, and mere spelling
  similarities remain unlinked. Low overall overlap does not discard individually supported links.
- Existing direct-source links take precedence. Projection does not change original-word glosses.

Projected tokens carry `inferred: true`, `confidence: "high"` when both Dutch sources agree
or `"medium"` for one source, and `sources`. These are evidence categories, **not calibrated
probabilities**. The UI uses a dashed underline and a tooltip naming the supporting sources.
Reverse word search uses the same source/projection helpers and labels derived matches as estimates,
including combined-verse results.

### 4c. `method: "lexicon"` — legacy scored alignment (English only, no source anchors)

Available to callers without `anchor_language`, or when no local source anchors exist
(`allow_scoring`), because the scoring data is English. The link is inferred:

1. For every original token collect the English surface forms it may appear as:
   - `gloss_words` from `context_gloss` (highest confidence),
   - `lexicon_words` from the Strong's `kjv_def` and the lexicon glosses, minus function words
     (`the`, `of`, `and`, …) because those appear in nearly every definition and would be noise.
2. Score an English word against a token: exact gloss 6.0, stemmed gloss 4.0, exact lexicon 3.0,
   stemmed lexicon 2.0, otherwise 0. Stemming strips KJV-era suffixes (`-eth`, `-est`, `-ies`, …)
   and knows a short irregular table (`children→child`, `went→go`, `spake→speak`, …).
3. Run an **order-preserving** (Needleman-Wunsch style) alignment that maximises the total score.
   Order preservation is what prevents a word like "the" matching a random token elsewhere.
4. A rescue pass then links any still-unmapped word that has exactly one unused *exact gloss*
   match anywhere in the verse — this catches words the translator moved, such as the trailing
   "Jacob" in Exodus 1:1.

A translation that is neither Dutch nor English gets no alignment at all; the endpoint answers
`supported: false` and the verse renders as plain text.

Results are cached 30 days under
`bible_study:alignment:v14:<reference-system>:<source>:<openvertaling-reference>:<anchor-language>:<scoring>:<book>:<ch>:<v>:<sha>`.

---

## 5. Client behaviour

In `_bible_study_script.html`:

- Opening an original-text panel requests only that verse. Results are cached in the browser
  per verse and reference system; already-open panels keep their selected word when another
  verse is opened. Concurrent requests for the same range share one request.
- After verse text is rendered (`applyBibleStudyPayloadToDom`, or on first page load),
  `loadBibleStudyWordAlignment()` requests each verse separately, with at most three concurrent
  requests across translations, and renders each result as soon as it arrives. Results are
  cached per translation, verse and displayed text; navigating cancels obsolete requests.
  It only runs when `combine_verses` is off and
  the translation label starts with `EN -` or `NL -` (`bibleStudySupportsAlignment`).
  One progress bar above the translation badges shows the proportion of verse translations
  processed, including cached, unavailable and failed verses, while word links are loading.
  Failures show a shared warning for ten seconds, advising a page reload without hiding the text.
- Aligned words get `<span class="bs-aligned-word" data-verse data-word-index>`.
- `syncOriginalSentenceHover` / `syncOriginalSentenceSelection` now cover three surfaces at once:
  the original sentence tokens, the word-cloud buttons *and* the aligned translated words, so
  hovering or selecting any of them highlights the others.
- Clicking an aligned word calls `openBibleStudyOriginalWordFromEnglish()`. If the verse's
  "Original text" panel is collapsed it is opened, the payload is fetched, and
  `bsPendingAlignedSelection` makes the panel select that exact word (and scroll to it) once
  loaded.

The collapsible **"Legend — how does this page work?"** block in `bible_study.html` explains the
same behaviour in plain language for readers, including where all data comes from.

---

## 6. Tagged data submodule and regeneration

The parent project tracks only a pinned gitlink for `data/tagged_bibles`; generated data belongs in
the `walkasjesus_tagged_bibles` repository. After cloning the parent project, initialise it with:

```bash
./walkasjesus_website/update_tagged_bibles.sh
```

The script runs `git submodule update --init --recursive` and prints the exact revision. See the
submodule README for publishing and regeneration details.

```bash
pip install pysword                             # optional, only for this command
python manage.py build_tagged_strongs_index     # all sources
python manage.py build_tagged_strongs_index kjv # one source
python manage.py build_tagged_strongs_index svv --module-path /path/to/extracted/module
```

Without `--module-path` the command downloads the SWORD module listed in `TAGGED_BIBLE_SOURCES`.
Notes and psalm headings are stripped, parsing codes are filtered out, and the result is committed
to the tagged-data submodule — so there is no runtime dependency on pysword. Per source it writes:

- `data/tagged_bibles/<source>/<Book>.json.gz` — the tagged word runs,
- `data/tagged_bibles/<source>/_usage.json.gz` — the Strong's → renderings concordance,
- `data/local_bibles/<key>/<Book>.json.gz` — the plain verse text, only when the source definition
  has a `local_bible` key (the Statenvertaling does; the KJV does not, since API.Bible serves it).

Licences: the CrossWire `KJV` module is `DistributionLicense=GPL` (compatible with this project's
GPL-3.0); `DutSVVA` is `DistributionLicense=Public Domain`.

### Adding another tagged translation

1. Find a SWORD module with `Feature=StrongsNumbers` and an acceptable `DistributionLicense` in
   <https://www.crosswire.org/ftpmirror/pub/sword/packages/rawzip/>.
2. Add an entry to `TAGGED_BIBLE_SOURCES` (key, label, module name, URL, optional `local_bible`)
   and run the build command.
3. Teach `_tagged_source_for_bible()` which translations map to the new key, add the language
   prefix to `bibleStudySupportsAlignment` in the client script, and — if the glosses should drive
   the interface language — add the language to `GLOSS_SOURCE_BY_LANGUAGE`.
4. To expose the edition itself as a selectable Bible, mirror `LocalStatenvertalingBible` in
   `models/bibles.py` and register it in `BibleTranslation._build_all_bibles`.

Known remaining options: STEPBible publishes `TTESV` (ESV, **CC BY-NC** — not usable here) and
`TTAraSVD` (Arabic Smith–Van Dyck, CC BY-SA, already in `data/stepbible/Tagged-Bibles/`).
CrossWire also ships tagged German/French/Spanish/Russian editions if those languages are added.

---

## 7. Caching and quota

| Key prefix | TTL | Contents |
| --- | --- | --- |
| `bible_study:v1:…` | `BIBLE_API_CACHE_TIMEOUT_SECONDS` (6 months) | verse text per translation |
| `bible_study:original:v57:…` | 30 days | original-language payload per verse |
| `bible_study:original-local:v55:…` | 30 days | same payload enriched with interface-language glosses |
| `bible_study:alignment:v14:…` | 30 days | translated↔original token mapping with source evidence |
| `bible_study:complete-search:v5:…` | 7 days | complete search results with source-derived reverse word study |
| `bible_study:search:…` | 7 days | API.Bible search results |

Bump the `vNN` in the cache key whenever the shape of a payload changes, otherwise stale entries
are served. `BibleTranslationUsageDaily` records every API.Bible hit; `consume_bible_api_quota`
raises `BibleApiRateLimitExceeded` (HTTP 429) when the daily allowance is spent. The alignment
and original-text endpoints never touch the API, so they are free.

## 8. Attribution requirements

- STEPBible data: credit "STEP Bible" linked to <https://www.stepbible.org> (CC BY 4.0).
- CrossWire tagging: CrossWire Bible Society — `KJV` under GPL, `DutSVVA` public domain.
- Per-translation copyright strings from API.Bible are rendered under each verse card.
