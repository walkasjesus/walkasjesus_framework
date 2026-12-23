# Acceptatie, serverdeploy en mobiele bèta

## Status

Dit is een uitvoeringsplan, geen bevestiging dat acceptatie of productie gereed
is. De website en de appbackend zijn afzonderlijke diensten. De bestaande
serverrol is onderzocht op commit `1869974f8066b28f81e9d7701484a130fc93a49e`:
deze beheert de website, niet aantoonbaar de appbackend. Controleer altijd de
actuele rol en eigen inventory opnieuw.

De appbackend blokkeert `DEBUG=False` bewust. Zet die beveiliging niet zomaar
uit: productie-instellingen, beveiliging, opslag, herstel en controles moeten
eerst worden ontworpen en getest. De voorwaarden zijn nog concept, niet
juridisch vastgesteld. De bewaartermijn van maximaal één jaar voor back-ups en
serverlogs is gewenst, maar nog niet ingericht of getest. Gegevens kunnen
bijzondere persoonsgegevens bevatten. Laat een passende privacy- en
juridische beoordeling uitvoeren voordat echte personen de dienst gebruiken.

De huidige wijzigingen staan nog ongecommit in de frameworkwerkboom en de
afzonderlijke mobiele submodule. Een server kan die wijzigingen niet ophalen
door alleen een bestaande commit te deployen. Leg na beoordeling en testen
eerst de gewenste versies vast: de mobiele submodule heeft een eigen commit
nodig en de frameworkcommit moet naar die submodulecommit verwijzen. Publiceer
geen secrets. De onderstaande prompt voert dat niet automatisch uit.

## Prompt voor de serveragent

Start de agent in de serverrepository en geef hem onderstaande opdracht. Geef
geen wachtwoorden, tokens, persoonlijke gegevens of complete configuraties in
de chat; gebruik bestaande secretopslag en vraag alleen naar noodzakelijke
niet-geheime keuzes.

```text
Bereid de acceptatiedeploy van Walk as Jesus voor met deze Ansible-repository.
Inspecteer eerst uitsluitend read-only de actuele rol, inventory, versies,
serverconfiguratie en relevante documentatie. Voer geen playbook, migratie,
import, export, backup, herstel, sync, netwerk- of configuratiewijziging uit
zonder mij eerst een concreet plan te tonen en expliciet toestemming te vragen.
Toon geen secrets, tokens, OAuth-codes, persoonsgegevens of database-inhoud.

1. Onderscheid website, website-database, vertalingen/data-submodules,
   appbackend, appdatabase en mobiele builds. Bepaal wat al bestaat en wat
   ontbreekt. Controleer beschikbare schijfruimte, TLS, domeinen, processen en
   rechten zonder persoonlijke data te tonen. Houd acceptatie en productie
   gescheiden; gebruik voor de eerste acceptatietest uitsluitend fictieve data.
2. Controleer exact welke frameworkcommit en submodulecommits zijn goedgekeurd
   en op de server beschikbaar zijn. Pin die versies. Controleer met name de
   gevolgen van waj_git_force en waj_git_track_submodules. Controleer de hele
   rolevolgorde: deploy.yml bevat databasebewerkingen en rsync met delete, en
   main.yml bevat naast deploy ook database-, configuratie- en importtaken.
   Presenteer per taak de gevolgen en veilige alternatieven; --check is geen
   garantie dat commando's, imports of externe calls veilig zijn.
3. Maak een afzonderlijk plan voor consistente website- en appback-ups, media,
   secrets en privacyjournal, inclusief versleuteling, toegangscontrole, herstel
   op een geïsoleerde omgeving en periodieke hersteltest. Realiseer en bewijs
   dat logs en back-ups uiterlijk na één jaar verlopen, ook bij kopieën en
   offsite opslag. Voer dit pas na mijn toestemming uit.
4. Configureer na akkoord een internetbereikbare acceptatieomgeving alleen met
   DEBUG=False, HTTPS, juiste hosts/origins, veilige cookies en gecontroleerde
   reverse-proxy-instellingen. Gebruik afzonderlijke secrets en accounts.
   Controleer monitoring, toegangsbeperking, rate limits en geautoriseerde
   beheerders. Controleer welke externe diensten data ontvangen en bespreek
   hun instellingen, voorwaarden en toestemming.
5. De huidige appbackend is development-only en weigert DEBUG=False. Bedenk
   een afzonderlijk geteste productieconfiguratie en implementatieplan;
   omzeil de guard niet en noem deze backend niet veilig zonder bewijs.
   Onderzoek databasekeuze, concurrentie, accountverwijdering, versleutelde
   offline opslag, privacyjournal en herstel na verwijderverzoeken. Beveilig
   de registratie- en challenge-endpoints tegen geautomatiseerd misbruik en
   uitputting: de eenvoudige rekensom is geen sterke CAPTCHA.
6. Plan voor nieuwe appregistraties de migraties en het elke minuut uitvoeren
   van manage.py purge_unconfirmed_accounts met monitoring en foutmelding.
   Bevestiging verloopt na een uur; verwijdering kan door planning of uitval
   later plaatsvinden. Behoud bestaande accounts zonder deadline en test
   bevestiging, racecondities en opschoning met fictieve gegevens. Configureer
   uitgaande mail via de bestaande mailserver op localhost poort 25 en test
   dit pas na toestemming. Controleer ook aflevering en verificatielinks.
7. Controleer Spotify-profielen per taal, geregistreerde redirect-URI's,
   geheimbeheer en bestaande versleutelde tokens. Vervang nooit de bestaande
   token-sleutel zonder expliciet migratie- en herstelplan. Autorisatie en
   sync_spotify doen externe verzoeken en mogelijke playlistwijzigingen:
   vraag hiervoor apart toestemming. Controleer andere imports en licenties
   voordat data worden gekopieerd of extern verwerkt.
8. Geef de privacy- en juridische open punten aan, waaronder actuele
   voorwaarden, grondslagen voor mogelijk bijzondere persoonsgegevens,
   internationale verwerkers, contact, verwijderverzoeken en afdwingbare
   bewaartermijnen. Laat conceptvoorwaarden niet als definitief doorgaan.
   Check de bestaande toegankelijkheid en mediamoderatie: de meldfunctie is
   verwijderd, historische meldingen mogen niet worden verwijderd.
9. Toon een gefaseerd plan met concrete bestandswijzigingen, benodigde
   goedkeuringen, test- en herstelstappen, risico's en stopcriteria. Maak
   onderscheid tussen eigen acceptatie met fictieve gegevens en een bèta met
   echte deelnemers. Wacht vervolgens op mijn keuze en expliciete toestemming.
```

## Installeren als bèta op een telefoon

Dit is de route na het oplossen en testen van bovenstaande blokkades, niet een
reeds beschikbare build. Een bèta met echte deelnemers is verwerking van echte
gegevens; beperk toegang daadwerkelijk en gebruik definitieve, beoordeelde
voorwaarden. Alleen een link privé delen maakt open registratie niet besloten.

1. Kies per platform definitieve appnaam en unieke identifiers, distributie- en
   ondertekenaccounts en een via HTTPS bereikbare appbackend. Configureer de
   build met de juiste `EXPO_PUBLIC_API_URL`: die waarde komt in de app terecht
   en is **geen geheim**. Controleer verificatie-/resetlinks op echte apparaten.
   Momenteel ontbreken iOS-bundle-ID, Android-package en `eas.json`; vul die
   niet op de gok in. Acceptatie en productie mogen niet ongemerkt data delen.
2. **iOS:** sluit aan bij het Apple Developer Program, maak de app in App Store
   Connect en laat een ondertekende distributiebuild maken. Upload hem naar
   TestFlight en nodig testers uit; volg de actuele Apple-regels voor interne
   en externe testers en eventuele review. Testers installeren TestFlight en
   accepteren de uitnodiging op hun iPhone.
3. **Android:** maak een ondertekende build met een vaste package-ID. Gebruik
   bij voorkeur de interne testtrack van Google Play en nodig testers daar uit;
   zij installeren via de verstrekte Play-link. Als alternatief kan een
   expliciet voor interne distributie gebouwde ondertekende APK worden gedeeld;
   installeer alleen uit een vertrouwde bron en houd de ondertekeningssleutel
   veilig. Een AAB kan niet rechtstreeks als APK worden geïnstalleerd.
4. Expo EAS is een mogelijke buildroute, maar clouddiensten ontvangen daarbij
   projectbestanden en mogelijk buildconfiguratie. Bepaal welke broncode en
   secrets worden verwerkt en vraag expliciet toestemming vóór upload. Er is
   nog geen EAS-configuratie ingericht en geen cloudbuild gestart.
5. Test op beide echte toestellen onder meer registratie, e-mailbevestiging,
   accountverwijdering, toegangsrechten, offline data, herstel, Spotify en
   updates. Test fouten en slechte verbindingen. Pas daarna testers toelaten.

Bronnen: [Expo EAS Build](https://docs.expo.dev/build/introduction/),
[Expo interne distributie](https://docs.expo.dev/build/internal-distribution/),
[Apple TestFlight](https://developer.apple.com/testflight/) en
[Google Play interne tests](https://support.google.com/googleplay/android-developer/answer/9845334).
