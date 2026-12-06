import copy
from contextlib import redirect_stdout
import gzip
from io import StringIO
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import import_reference as importer


URL = "https://opengodsword.com/naslag/personen/test.html"
ENTRY = {"id": "urn:ogw:personen:test", "category": "personen", "title": "Test",
         "url": URL, "json_url": "https://opengodsword.com/data/llm/naslag/personen/test.json"}
ARTICLE = {
    "schema_version": 1, "id": ENTRY["id"], "category": "personen", "kind": "reference-article",
    "title": "Test", "language": "nl", "text": "Naslaguitleg.", "url": URL,
    "citation": "Test — Open Gods Word. " + URL, "human_reviewed": False,
    "license": {"url": importer.SOURCES, "notice": "Controleer bron en licentie."},
    "source": {"url": "https://opengodsword.com/data/naslag-personen.json",
               "item_id": "test", "sha256": "a" * 64},
    "references": [
        {"ref": "genesis 1:1", "url": "https://opengodsword.com/index.html#genesis/1/1"},
        {"ref": "1henoch 1:1", "url": "https://opengodsword.com/index.html#1henoch/1/1"},
    ],
    "details": {"geslacht": "m"},
}


class ImportTests(unittest.TestCase):
    def test_preserves_complete_source_article_and_reference_order(self):
        result = importer.article_record(copy.deepcopy(ARTICLE), ENTRY, {})
        self.assertEqual(result, ARTICLE)
        self.assertIs(result["human_reviewed"], False)
        # Non-canonical books remain available as source references, never remapped.
        self.assertEqual(result["references"][1]["ref"], "1henoch 1:1")

    def test_rejects_schema_drift_and_bad_provenance(self):
        cases = [
            {"schema_version": 2}, {"schema_version": True}, {"human_reviewed": "false"},
            {"references": [{"ref": "genesis 1:1", "url": URL, "text": "Verse"}]},
            {"source": {**ARTICLE["source"], "sha256": "invalid"}},
            {"source": {**ARTICLE["source"], "item_id": ""}},
            {"details": {"images": [{"url": "https://example.org/photo.jpg"}]}},
            {"title": "Different"}, {"license": {"url": URL, "notice": "new license"}},
        ]
        for change in cases:
            with self.subTest(change=change), self.assertRaises(importer.ImportFailure):
                importer.article_record({**copy.deepcopy(ARTICLE), **change}, ENTRY, {})

    def test_place_uncertainty_and_alternatives_are_preserved(self):
        details = {
            "zekerheid": "onzeker",
            "kaartPrecisie": {"type": "center", "label": "Zoekgebied",
                              "toelichting": "Geen gemeten foutmarge.", "straalMeters": 15000},
            "bron": {"dataset": "OpenBible.info Bible Geocoding Data",
                     "datasetUrl": "https://github.com/openbibleinfo/Bible-Geocoding-Data",
                     "url": importer.OPENBIBLE + "ancient/a123/test",
                     "alternatieven": [{"modernId": "m123", "score": 12,
                                        "lon": 35.1, "lat": 32.2, "onderbouwing": "Onzeker"}]},
            "aliases": ["Andere naam"],
        }
        self.assertEqual(importer.place_details(details, "place"), details)
        details["bron"]["dataset"] = "Unknown provider"
        with self.assertRaisesRegex(importer.ImportFailure, "license review"):
            importer.place_details(details, "place")

    def test_malformed_json_and_duplicate_keys_fail(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(importer.ImportFailure):
                importer.decode(raw, "fixture")

    def test_missing_offline_cache_never_uses_network(self):
        with patch.object(importer, "urlopen") as network:
            with self.assertRaisesRegex(importer.ImportFailure, "missing offline source"):
                importer.Fetcher(importer.ROOT / ".nonexistent-test-cache", True).get(importer.INDEX)
            network.assert_not_called()

    def test_deterministic_gzip_and_required_top_level(self):
        raw = importer.serialize({"articles": [ARTICLE]})
        first = importer.compress(raw)
        self.assertEqual(first, importer.compress(raw))
        self.assertEqual(json.loads(gzip.decompress(first)), {"articles": [ARTICLE]})
        self.assertEqual(first[4:8], b"\x00" * 4)

    def test_compare_reports_review_changes_and_article_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "articles.json.gz"
            self.assertIsNone(importer.compare_articles(path, [ARTICLE]))
            removed = {**ARTICLE, "id": "removed", "human_reviewed": True}
            path.write_bytes(importer.compress(importer.serialize({"articles": [ARTICLE, removed]})))
            reviewed = {**ARTICLE, "text": "Updated", "human_reviewed": True}
            added = {**ARTICLE, "id": "added", "human_reviewed": True}
            changes = importer.compare_articles(path, [reviewed, added])
            self.assertEqual(changes, {
                "added": 1, "removed": 1, "changed": 1,
                "newly_reviewed": [ARTICLE["id"]], "no_longer_reviewed": [],
                "added_reviewed": ["added"],
            })
            changes = importer.compare_articles(path, [{**removed, "human_reviewed": False}])
            self.assertEqual(changes["no_longer_reviewed"], ["removed"])

    def test_preview_then_apply_and_check(self):
        data = {
            "articles": [{**ARTICLE, "human_reviewed": True}],
            "source_generated_at": "2026-12-05",
            "totals": {"articles": 1, "human_reviewed": 1},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "articles.json.gz"
            original = importer.compress(importer.serialize({"articles": [ARTICLE]}))
            output.write_bytes(original)
            with patch.object(importer, "ROOT", root), \
                 patch.object(importer, "build", side_effect=lambda *args: copy.deepcopy(data)):
                def run(*args):
                    result = StringIO()
                    with patch("sys.argv", ["import_reference.py", *args]), redirect_stdout(result):
                        importer.main()
                    return json.loads(result.getvalue())

                preview = run("--preview")
                self.assertEqual(output.read_bytes(), original)
                self.assertEqual(preview["changes"]["newly_reviewed"], [ARTICLE["id"]])
                applied = run("--offline")
                self.assertEqual(applied["sha256"], preview["sha256"])
                self.assertTrue(json.loads(gzip.decompress(output.read_bytes()))["articles"][0]["human_reviewed"])
                self.assertEqual(run("--offline", "--check")["sha256"], preview["sha256"])

    def test_catalogue_duplicate_and_count_errors_fail(self):
        category = {"id": "personen", "title": "Personen", "article_count": 1,
                    "json_url": "https://opengodsword.com/data/llm/categories/personen.json"}
        index = {"schema_version": 1, "site": "Open Gods Word", "language": "nl",
                 "license_url": importer.SOURCES, "generated_at": "2026-12-05",
                 "article_count": 1, "categories": [category]}
        payload = {"schema_version": 1, "category": "personen", "articles": [ENTRY]}

        class Fixture:
            def json(self, url):
                return (index if url == importer.INDEX else payload), {"url": url, "sha256": "b" * 64}

        with patch.object(importer, "legal_evidence", return_value={}):
            index["article_count"] = 2
            with self.assertRaisesRegex(importer.ImportFailure, "total count mismatch"):
                importer.build(Fixture())
            index["article_count"] = 1
            payload["articles"] = [ENTRY, ENTRY]
            category["article_count"] = 2
            with self.assertRaisesRegex(importer.ImportFailure, "duplicate article"):
                importer.build(Fixture())


if __name__ == "__main__":
    unittest.main()
