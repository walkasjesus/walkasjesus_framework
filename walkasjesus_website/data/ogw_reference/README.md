# Lokale Open Gods Word-naslag

Lokale naslagdata voor de Bijbelstudiepagina. De site leest deze bestanden
lokaal en is tijdens het gebruik niet afhankelijk van een externe API.

## Bestanden en reproduceren

- `articles.json.gz`: UTF-8 JSON, gzip met lege bestandsnaam en `mtime=0`.
  Het top-level object bevat **uitsluitend** `{"articles": [...]}`.
- `provenance.json`: catalogusdatum, totalen, licentieverklaringen, wijzigingen,
  SHA-256 van het gecomprimeerde bestand en van alle gedownloade antwoorden.
- `import_reference.py`: Python 3, alleen standaardbibliotheek.
- `test_import_reference.py`: gerichte schema- en reproduceerbaarheidstests.

### Naslag verversen

Voer vanaf de repositoryroot eerst de voorvertoning uit:

```sh
python3 walkasjesus_website/data/ogw_reference/import_reference.py --preview
```

Dit haalt de actuele bronnen op en valideert ze, maar wijzigt de gebundelde
bestanden niet. De JSON-uitvoer toont aantallen toegevoegde, verwijderde en
gewijzigde artikelen en de IDs waarvan de menselijke reviewstatus veranderde
(`newly_reviewed`, `no_longer_reviewed`, `added_reviewed`). `human_reviewed`
is het totale aantal door de bron als menselijk gecontroleerd gemarkeerde
artikelen, niet een controle door deze site. Controleer ook de bron en licenties
bij inhoudelijke wijzigingen.

Om exact de succesvol voorvertoonde gegevens toe te passen:

```sh
python3 walkasjesus_website/data/ogw_reference/import_reference.py --offline
python3 walkasjesus_website/data/ogw_reference/import_reference.py --offline --check
```

Publiceer daarna zowel `articles.json.gz` als `provenance.json` met de
applicatie. De site leest een vervangen bestand automatisch opnieuw; bij meerdere
servers moet het nieuwe bestand op iedere server worden uitgerold. Een geopende
Bijbelstudiepagina haalt de nieuwe gegevens op bij een nieuwe passage of
paginavernieuwing. `--offline` gebruikt de laatst gedownloade `.source_cache/`:
voer het pas uit na een **succesvolle** voorvertoning en zonder tussentijdse
andere import. Een mislukte download kan de cache gedeeltelijk vernieuwd hebben.

Een online import zonder `--preview` past de gegevens direct toe. De genegeerde
lokale cache bewaart de publieke catalogus-, categorie-, artikel- en
licentieantwoorden voor een byte-identieke offline herbouw. Deze cache is geen
GitHub-deliverable. Een nieuwe checkout kan online importeren, maar kan een oude
momentopname niet gegarandeerd opnieuw downloaden als OGW inmiddels is gewijzigd.
Er worden geen afbeeldingen of afzonderlijke Bijbeltekstbestanden opgehaald.
Gzip wordt hier gebruikt als expliciet gekozen leveringsformaat, niet omdat een
bestaande repositoryregel dat vereist.

Importtests:

```sh
python3 -m unittest discover -s walkasjesus_website/data/ogw_reference -p 'test_*.py'
```

## Dataschema

Elk element van `articles` is het oorspronkelijke OGW-bronartikelobject:

- `schema_version` (integer 1), `id` (URN), `kind` (`reference-article`);
- `category`, `title`, `language` (`nl`), `text` (naslagproza, soms leeg);
- `url` (canonieke OGW-pagina), `markdown_url` indien aanwezig, `citation`;
- `human_reviewed` (boolean, geen automatische herinterpretatie);
- `license` (oorspronkelijke waarschuwing en bron-URL);
- `source` (oorspronkelijk object met `url`, `item_id`, `sha256`);
- `references`: volledige geordende lijst van **uitsluitend** `{ref, url}`;
- `details`: oorspronkelijk object, inclusief aanvullende naslagmetadata.

Voor `plaatsen` blijven onder `details` onder meer `zekerheid`, `kaartPrecisie`
(type, label, toelichting en eventuele `straalMeters`), `bron` (OpenBible.info,
per-plaats-URL, bronidentificaties, scores, alternatieven en hun onderbouwing)
en `aliases` ongewijzigd beschikbaar. Alternatieve puntcoördinaten en incidentele
oorspronkelijke puntmetadata in het bronartikel blijven behouden; er is geen
afzonderlijke GeoJSON- of kaartimport.
Een zoekstraal is geen gemeten foutmarge; een score is geen kanspercentage.
De titel van de OGW-categorie `plaatsen` is momenteel “Onderwerpen”; daarom wordt
de stabiele categorie-ID gebruikt en de brontitel niet gecorrigeerd.

Referenties, inclusief apocriefe boeken, worden niet verwijderd, ingekort,
ontdubbeld, omgenummerd of als ondersteunde app-verwijzingen voorgesteld.
`human_reviewed: false` blijft false. Naslagproza wordt niet aangepast: korte
Bijbelcitaten die OGW in zijn eigen toelichting gebruikt blijven onderdeel van
dat proza; dit bestand bevat geen afzonderlijke vers-/Bijbeltekstcollectie.

## Herkomst, rechten en bronvermelding

Primaire verklaringen gecontroleerd op **6 december 2026**:

1. **Open Gods Word**, [achtergrond](https://opengodsword.com/achtergrond.html):
   “De Open Vertaling, Open Woord en de eigen naslagteksten zijn vrij van rechten.”
   Dit is de grondslag voor herpublicatie van het eigen naslagproza; we kennen
   hieraan niet zelf een niet-vermelde SPDX-/CC0-licentie toe.
2. OGW [Bronnen & licenties](https://opengodsword.com/bronnen.html):
   OpenBible.info Bible Geocoding Data voor puntlocaties en onzekerheidsinformatie
   is **CC BY 4.0**. Kaarttegels en OpenStreetMap zijn afzonderlijke bronnen.
3. **OpenBible.info**, [Bible Geocoding](https://www.openbible.info/geo/):
   de dataset als geheel is CC BY, met verplichte naamsvermelding;
   [oorspronkelijke dataset](https://github.com/openbibleinfo/Bible-Geocoding-Data),
   [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/).
4. **UNESCO World Heritage Centre**: één uitzondering,
   [`geo-extra-persepolis`](https://whc.unesco.org/en/list/114/), gebruikt een
   feitelijke site-identificatie en een coördinatenpaar in OGW's eigen toelichting.
   Dit is **geen OpenBible.info-record** en wordt niet als CC BY 4.0 gelabeld.
   Er is geen UNESCO-beschrijving, afbeelding of database overgenomen.
   De UNESCO-beschrijving heeft afzonderlijk CC BY-SA 3.0 IGO-voorwaarden:
   [gecontroleerde voorwaarden](https://whc.unesco.org/en/disclaimer/).
   Deze voorwaarden worden niet ten onrechte op OGW's eigen proza toegepast.

**Naamsvermelding bij verdere publicatie van plaatsinformatie:**
“OpenBible.info, Bible Geocoding Data, https://www.openbible.info/geo/,
CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/), via Open Gods Word.”
Behoud ook de per-plaats bron-URL in `details.bron.url` en de OGW-`citation`.

**Wijzigingen:** OGW-artikelobjecten zijn samengevoegd, op ID gesorteerd, als
UTF-8 JSON geserialiseerd en gecomprimeerd. Artikeltekst, references, source,
reviewstatus en details zijn inhoudelijk ongewijzigd. Bronvermelding en
licentiecontrole zijn in `provenance.json` toegevoegd, niet in bronartikelen.
Er zijn geen beelden, kaarttegels, afzonderlijke kaartgeometriecollecties, lexicons, grondteksten
of Bijbeldata geïmporteerd. OpenBible waarschuwt dat sommige andere gegevens
uit OpenStreetMap komen en beelden eigen licenties hebben: deze import is geen
toestemming om die afzonderlijke datasets onder CC BY te herpubliceren.

De OGW-artikelwaarschuwing dat tekstlicenties niet automatisch gelden voor
bronmateriaal of afbeeldingen blijft intact. Licenties van brondata staan los
van de projectlicentie; deze map herlicentieert geen materiaal van derden.

## Validatie en hashes

De import stopt met bron-URL en foutmelding bij ontbrekende/verkeerd getypeerde
velden, onbekende schemaversies, dubbele JSON-sleutels of artikel-/categorie-ID's,
verschillende catalogus-/artikelgegevens, onjuiste totalen, ongeldige SHA-256,
ontbrekende reviewstatus, gewijzigde licentieverklaringen, onverwachte hosts/
redirects, onbekende artikelvelden, uitgesloten beeld-/Bijbelvelden of onbekende
geografische bron/precisievelden. Netwerkfouten krijgen maximaal drie pogingen.
Een mislukt downloaden/valideren overschrijft het bestaande artikelbestand niet.

`source.sha256` is **de door OGW verstrekte bronhash**, niet een onafhankelijke
verificatie van de achterliggende brondataset; die dataset wordt niet gedownload.
De onafhankelijk berekende transporthashes in `provenance.json` identificeren
exacte gedownloade bytes, niet een digitale handtekening of kwaliteitsgarantie.
Alle bronartikelen worden volledig behouden, niet alleen een steekproef.

## Gecontroleerde momentopname

Catalogus gegenereerd: `2026-12-05T15:42:36.782830+00:00`.
Import gecontroleerd op 6 december 2026:

- **13 categorieën, 2.656 artikelen, 45.127 references**;
- **1.268 plaatsen**: 1.267 OpenBible.info, 1 feitelijk UNESCO-bronrecord;
- plaatszekerheid: 335 zeker, 377 waarschijnlijk, 556 onzeker;
- **0 artikelen human_reviewed**; interne `agent-reviewed` is geen menselijke review;
- 2.673 publieke bronantwoorden: catalogus, 13 categorieën, 2.656 artikelen,
  3 licentiepagina's. Onderliggende datasets niet gedownload.

Offline `--check`: byte-identieke herbouw inclusief provenance. Een volledige vergelijking met de oorspronkelijke artikelantwoorden
controleert behoud van ieder bronartikelobject, niet alleen reference-aantallen.
De actuele bestandshash en categorietotalen staan machineleesbaar in
`provenance.json`.
