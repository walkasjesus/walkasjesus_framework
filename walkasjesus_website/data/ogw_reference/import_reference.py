#!/usr/bin/env python3
"""Import only public OGW reference articles; never download Bible or image datasets."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
INDEX = "https://opengodsword.com/data/llm/index.json"
BACKGROUND = "https://opengodsword.com/achtergrond.html"
SOURCES = "https://opengodsword.com/bronnen.html"
OPENBIBLE = "https://www.openbible.info/geo/"
BY = "https://creativecommons.org/licenses/by/4.0/"
CHANGES = (
    "Combined and sorted OGW reference article objects into a local compressed JSON "
    "collection. Article prose, references, source and details are unchanged. "
    "No image files, Bible datasets, map tiles or separate map geometry datasets "
    "were downloaded."
)


class ImportFailure(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ImportFailure(message)


def field(obj, key, kind, context):
    require(isinstance(obj, dict), f"{context}: expected object")
    value = obj.get(key)
    require(type(value) is kind, f"{context}.{key}: expected {kind.__name__}")
    return value


def string(obj, key, context, allow_empty=False):
    value = field(obj, key, str, context)
    require(allow_empty or bool(value.strip()), f"{context}.{key}: empty string")
    return value


def ogw_url(value, context, prefix="/"):
    require(isinstance(value, str), f"{context}: expected URL string")
    parsed = urlsplit(value)
    require(
        parsed.scheme == "https" and parsed.netloc == "opengodsword.com"
        and parsed.path.startswith(prefix) and not parsed.query
        and ".." not in parsed.path.split("/"),
        f"{context}: unexpected OGW URL {value!r}",
    )
    return value


def version(obj, context):
    require(field(obj, "schema_version", int, context) == 1,
            f"{context}: unsupported schema_version")


def decode(raw, context):
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"{context}: duplicate JSON key {key}")
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=unique_pairs,
                          parse_constant=lambda x: fail(f"{context}: invalid number {x}"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ImportFailure(f"{context}: invalid JSON: {exc}") from exc


def fail(message):
    raise ImportFailure(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class Fetcher:
    def __init__(self, cache, offline=False):
        self.cache = cache
        self.offline = offline

    def get(self, url):
        require(url in (BACKGROUND, SOURCES, OPENBIBLE)
                or ogw_url(url, "download", "/data/llm/"), "unexpected download")
        path = self.cache / (sha(url.encode()) + ".source")
        if self.offline:
            require(path.is_file(), f"{url}: missing offline source {path}")
            return path.read_bytes()
        for attempt in range(3):
            try:
                request = Request(url, headers={"User-Agent": "OGW-local-reference-import/1.0"})
                with urlopen(request, timeout=45) as response:
                    require(response.geturl() == url, f"{url}: unexpected redirect")
                    raw = response.read(16 * 1024 * 1024 + 1)
                require(len(raw) <= 16 * 1024 * 1024, f"{url}: response too large")
                self.cache.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                return raw
            except (OSError, TimeoutError) as exc:
                if attempt == 2:
                    raise ImportFailure(f"{url}: download failed: {exc}") from exc
                time.sleep(attempt + 1)

    def json(self, url):
        raw = self.get(url)
        return decode(raw, url), {"url": url, "sha256": sha(raw)}


def legal_evidence(fetcher):
    pages = {url: fetcher.get(url) for url in (BACKGROUND, SOURCES, OPENBIBLE)}
    background = re.sub("<[^>]+>", " ", pages[BACKGROUND].decode("utf-8"))
    background = " ".join(background.split())
    require("Open Vertaling, Open Woord en de eigen naslagteksten zijn vrij van rechten"
            in background, "OGW rights statement missing; stop for license review")
    sources = pages[SOURCES].decode("utf-8")
    require("OpenBible.info Bible Geocoding Data" in sources and "CC BY 4.0" in sources,
            "OGW OpenBible attribution missing; stop for license review")
    openbible = pages[OPENBIBLE].decode("utf-8")
    require("dataset as a whole is licensed" in openbible and BY in openbible,
            "OpenBible CC BY statement missing; stop for license review")
    return {
        "ogw_text": {
            "creator": "Open Gods Word",
            "notice": "De eigen naslagteksten zijn vrij van rechten.",
            "url": BACKGROUND,
            "scope": "OGW's own article prose only; not a blanket third-party license.",
        },
        "place_information": {
            "creator": "OpenBible.info",
            "dataset": "Bible Geocoding Data",
            "url": OPENBIBLE,
            "dataset_url": "https://github.com/openbibleinfo/Bible-Geocoding-Data",
            "license": "CC-BY-4.0",
            "license_url": BY,
        },
        "place_exception": {
            "item_id": "geo-extra-persepolis",
            "creator": "UNESCO World Heritage Centre",
            "url": "https://whc.unesco.org/en/list/114/",
            "scope": "Single factual site identification and coordinates, explained in OGW's "
                     "own prose. No UNESCO description, image or database is imported.",
            "notice": "Not OpenBible.info and not relabeled CC BY 4.0. UNESCO descriptive "
                      "text has separate CC BY-SA 3.0 IGO terms and is not copied here.",
        },
        "changes": CHANGES,
        "evidence": [{"url": url, "sha256": sha(raw)} for url, raw in sorted(pages.items())],
    }


def place_details(details, context):
    certainty = string(details, "zekerheid", context)
    precision = field(details, "kaartPrecisie", dict, context)
    require(set(precision) <= {"type", "label", "toelichting", "straalMeters"},
            f"{context}: unknown place precision fields")
    for key in ("type", "label", "toelichting"):
        string(precision, key, context + ".kaartPrecisie")
    if "straalMeters" in precision:
        radius = precision["straalMeters"]
        require(radius is None or (type(radius) in (int, float) and radius >= 0),
                f"{context}: invalid uncertainty radius")
    aliases = field(details, "aliases", list, context)
    require(all(isinstance(item, str) for item in aliases), f"{context}: invalid aliases")
    origin = field(details, "bron", dict, context)
    if origin.get("dataset") == "UNESCO World Heritage List":
        require(context.endswith("/geo-extra-persepolis.json")
                and origin.get("url") == "https://whc.unesco.org/en/list/114/"
                and set(origin) == {"dataset", "url", "onderbouwing", "moderneNaam"},
                f"{context}: unsupported UNESCO content; stop for license review")
        for key in origin:
            string(origin, key, context + ".bron")
        return details
    require(string(origin, "dataset", context + ".bron") == "OpenBible.info Bible Geocoding Data",
            f"{context}: unsupported geographic origin; stop for license review")
    require(string(origin, "datasetUrl", context + ".bron")
            == "https://github.com/openbibleinfo/Bible-Geocoding-Data",
            f"{context}: unexpected OpenBible source")
    require(string(origin, "url", context + ".bron").startswith(OPENBIBLE + "ancient/"),
            f"{context}: missing per-place attribution")
    allowed = {"dataset", "url", "datasetUrl", "ancientId", "identificationId", "modernId",
               "moderneNaam", "onderbouwing", "score", "scoreType", "scores", "puntType",
               "voorkeursInterpretatie", "alternatieven", "kaartVoorkeur",
               "oorspronkelijkeGeometrie"}
    require(set(origin) <= allowed, f"{context}: unknown geographic source fields")
    alternatives = field(origin, "alternatieven", list, context + ".bron")
    for alternative in alternatives:
        require(isinstance(alternative, dict)
                and set(alternative) <= {"modernId", "lon", "lat", "score", "onderbouwing"},
                f"{context}: invalid geographic alternative")
    return details


def check_details(value, context):
    if isinstance(value, dict):
        for key, item in value.items():
            require(key.lower() not in {"images", "image", "afbeelding", "afbeeldingen",
                                        "verses", "bijbeltekst", "bible_text"},
                    f"{context}: excluded image or Bible data field {key}")
            check_details(item, context + "." + key)
    elif isinstance(value, list):
        for item in value:
            check_details(item, context)


def article_record(article, entry, transport):
    context = entry["json_url"]
    version(article, context)
    for key in ("id", "title", "category", "url"):
        require(string(article, key, context) == entry[key],
                f"{context}: catalogue/article {key} mismatch")
    require(string(article, "kind", context) == "reference-article",
            f"{context}: unsupported article kind")
    require(string(article, "language", context) == "nl", f"{context}: unsupported language")
    ogw_url(article["url"], context)
    string(article, "citation", context)
    require(article["url"] in article["citation"], f"{context}: citation lacks canonical URL")
    field(article, "human_reviewed", bool, context)
    string(article, "text", context, allow_empty=True)
    license_info = field(article, "license", dict, context)
    require(set(license_info) == {"notice", "url"},
            f"{context}: changed license fields; stop for license review")
    require(string(license_info, "url", context) == SOURCES,
            f"{context}: changed license URL; stop for license review")
    string(license_info, "notice", context)
    source = field(article, "source", dict, context)
    require(set(source) == {"url", "item_id", "sha256"}, f"{context}: unknown source fields")
    ogw_url(string(source, "url", context), context, "/data/")
    string(source, "item_id", context)
    require(re.fullmatch("[0-9a-f]{64}", string(source, "sha256", context)),
            f"{context}: invalid publisher source SHA-256")
    references = field(article, "references", list, context)
    for ref in references:
        require(isinstance(ref, dict) and set(ref) == {"ref", "url"},
                f"{context}: unsupported reference fields (no verse text allowed)")
        string(ref, "ref", context)
        ogw_url(string(ref, "url", context), context)
    allowed = {"schema_version", "id", "kind", "title", "category", "language", "text",
               "url", "markdown_url", "citation", "human_reviewed", "license", "source",
               "references", "details"}
    require(set(article) <= allowed, f"{context}: unknown article fields")
    details = field(article, "details", dict, context)
    check_details(details, context + ".details")
    if "markdown_url" in article:
        ogw_url(article["markdown_url"], context)
    result = dict(article)
    if result["category"] == "plaatsen":
        place_details(details, context)
    return result


def build(fetcher, workers=6):
    licenses = legal_evidence(fetcher)
    index, index_source = fetcher.json(INDEX)
    version(index, INDEX)
    require(string(index, "site", INDEX) == "Open Gods Word", "unexpected catalogue publisher")
    require(string(index, "language", INDEX) == "nl", "unexpected catalogue language")
    require(string(index, "license_url", INDEX) == SOURCES, "unexpected catalogue license")
    generated = string(index, "generated_at", INDEX)
    expected = field(index, "article_count", int, INDEX)
    require(expected > 0, "empty catalogue")
    categories = field(index, "categories", list, INDEX)
    output_categories, entries, ids, category_ids = [], [], set(), set()
    for category in categories:
        identifier = string(category, "id", INDEX)
        require(identifier not in category_ids, f"duplicate category {identifier}")
        category_ids.add(identifier)
        url = ogw_url(string(category, "json_url", INDEX), INDEX, "/data/llm/categories/")
        payload, transport = fetcher.json(url)
        version(payload, url)
        require(string(payload, "category", url) == identifier, f"{url}: category mismatch")
        items = field(payload, "articles", list, url)
        require(len(items) == field(category, "article_count", int, INDEX),
                f"{url}: category article count mismatch")
        output_categories.append({"id": identifier, "title": string(category, "title", INDEX),
                                  "article_count": len(items), "download": transport})
        for entry in items:
            identity = string(entry, "id", url)
            require(identity not in ids, f"{url}: duplicate article {identity}")
            ids.add(identity)
            require(string(entry, "category", url) == identifier, f"{url}: entry category mismatch")
            string(entry, "title", url)
            ogw_url(string(entry, "url", url), url)
            ogw_url(string(entry, "json_url", url), url, "/data/llm/")
            entries.append(entry)
    require(len(entries) == expected, "catalogue total count mismatch")

    def load(entry):
        payload, transport = fetcher.json(entry["json_url"])
        return payload, entry, transport

    with ThreadPoolExecutor(max_workers=workers) as pool:
        downloaded = list(pool.map(load, entries))
    articles = sorted(
        (article_record(payload, entry, transport) for payload, entry, transport in downloaded),
        key=lambda article: article["id"],
    )
    return {
        "schema_version": 1, "language": "nl", "source_generated_at": generated,
        "catalogue": index_source, "licenses": licenses,
        "categories": sorted(output_categories, key=lambda category: category["id"]),
        "totals": {
            "categories": len(categories), "articles": len(articles),
            "references": sum(len(article["references"]) for article in articles),
            "places": sum(article["category"] == "plaatsen" for article in articles),
            "human_reviewed": sum(article["human_reviewed"] for article in articles),
        },
        "articles": articles,
        "article_downloads": sorted((transport for _, _, transport in downloaded),
                                    key=lambda item: item["url"]),
    }


def serialize(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + "\n").encode("utf-8")


def compress(raw):
    stream = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as output:
        output.write(raw)
    return stream.getvalue()


def compare_articles(output, articles):
    if not output.is_file():
        return None
    try:
        with gzip.open(output, "rb") as source:
            previous = decode(source.read(), str(output))
    except (OSError, EOFError) as exc:
        raise ImportFailure(f"{output}: cannot read existing dataset: {exc}") from exc
    previous_articles = field(previous, "articles", list, str(output))

    def by_id(items):
        result = {}
        for article in items:
            identity = string(article, "id", str(output))
            field(article, "human_reviewed", bool, identity)
            require(identity not in result, f"{output}: duplicate article {identity}")
            result[identity] = article
        return result

    old, new = by_id(previous_articles), by_id(articles)
    common = old.keys() & new.keys()
    newly_reviewed = sorted(identity for identity in common
                            if not old[identity]["human_reviewed"] and new[identity]["human_reviewed"])
    no_longer_reviewed = sorted(identity for identity in common
                                if old[identity]["human_reviewed"] and not new[identity]["human_reviewed"])
    return {
        "added": len(new.keys() - old.keys()),
        "removed": len(old.keys() - new.keys()),
        "changed": sum(old[identity] != new[identity] for identity in common),
        "newly_reviewed": newly_reviewed,
        "no_longer_reviewed": no_longer_reviewed,
        "added_reviewed": sorted(identity for identity in new.keys() - old.keys()
                                 if new[identity]["human_reviewed"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="rebuild from local source cache")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="compare without overwriting output")
    mode.add_argument("--preview", action="store_true", help="show changes without overwriting output")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    require(1 <= args.workers <= 12, "workers must be between 1 and 12")
    output = ROOT / "articles.json.gz"
    data = build(Fetcher(ROOT / ".source_cache", args.offline), args.workers)
    articles = data.pop("articles")
    changes = compare_articles(output, articles)
    raw = compress(serialize({"articles": articles}))
    data["output"] = {"file": output.name, "sha256": sha(raw)}
    provenance = serialize(data)
    provenance_path = ROOT / "provenance.json"
    if args.check:
        require(output.is_file() and output.read_bytes() == raw,
                "output differs from reproduced import")
        require(provenance_path.is_file() and provenance_path.read_bytes() == provenance,
                "provenance differs from reproduced import")
    elif not args.preview:
        staging = ROOT / ".ogw_reference.pending"
        try:
            staging.write_bytes(raw)
            staging.replace(output)
            provenance_path.write_bytes(provenance)
        finally:
            staging.unlink(missing_ok=True)
    print(json.dumps({"path": str(output), "sha256": sha(raw),
                      "source_generated_at": data["source_generated_at"],
                      **data["totals"], "changes": changes}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ImportFailure, OSError) as exc:
        print(f"OGW import aborted: {exc}", file=sys.stderr)
        sys.exit(1)
