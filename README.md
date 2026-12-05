# PoE 2 Build Item Checker

Die App vergleicht neue Items mit deiner Ausrüstung im aktiven Build. Der
Upgrade-Planer ergänzt die Frage: Welchen Slot solltest du als Nächstes verbessern,
und welches deiner vorliegenden Angebote passt dazu?

Die fachliche Empfehlung kommt ausschließlich vom konfigurierten OpenAI-Provider. Lokal
bleiben Itemtext-Parsing, technische Slotvalidierung sowie Profil-/Equipment-Persistenz. Es
gibt keinen lokalen Score und keinen lokalen Empfehlungs-Fallback. Wenn der Provider oder
API-Key fehlt, zeigt die App deshalb **keine Empfehlung**.

## Screenshot-Import und Datenschutz

Ein Item-Screenshot kann direkt in das Itemtextfeld eingefügt (`Strg+V`) oder als PNG, JPEG
oder WebP ausgewählt werden. Tesseract verarbeitet das Bild ausschließlich lokal im
App-Container (`deu+eng`); das Bild wird weder gespeichert noch an OpenAI übertragen. Der
erkannte Text bleibt editierbar und eine Bewertung startet immer erst nach einem manuellen
Klick.

Der deterministische Parser bleibt kostenlos und lokal. Nur beim ausdrücklich gestarteten
Vergleich dürfen unbekannte, wahrscheinlich deutsche Modifier als eng begrenzter Fallback an
OpenAI gesendet werden. Übertragen werden höchstens acht Modifierzeilen mit je 500 Zeichen
sowie die feste Liste erlaubter Normalisierungsschlüssel; `store=false` ist gesetzt. Nur
Zuordnungen mit hoher Confidence und einem bekannten Schlüssel werden für diesen Vergleich
verwendet. Rohtext und Zahlenwerte werden nie verändert; Fehler führen konservativ zu keiner
Zuordnung.

## Builds

Standard ist `deadrabb1t-chaos-dot-lich-starter-v2`: **ED Contagion Chaos DoT Lich
Starter** von DEADRABB1T, Mobalytics-Variante `default-variant`. Der versionierte Kontext
enthält Essence Drain, Contagion, Dark Effigy und Despair sowie explizite offensive,
defensive und slotbezogene Item-Prioritäten. Die v1-Build-ID bleibt für bestehende Clients
und gespeicherte Vergleiche verfügbar. Weitere Builds können automatisch aus öffentlichen
Build-Links analysiert, als Vorschau geprüft und anschließend versioniert gespeichert werden.

Quelle: https://mobalytics.gg/poe-2/builds/chaos-dot-lich-starter-deadrabbit?ws-ngf5-f7d82102-7e77-4a44-ad24-33b67e8ae7bf=activeVariantId%2Cdefault-variant

## Start

```bash
cp .env.example .env
# OPENAI_API_KEY in .env setzen
docker compose up --build
```

Frontend: `http://localhost:8080`, API-Dokumentation: `http://localhost:8080/docs`.

### Laufenden Portainer-Stack aktualisieren

- **Git-Stack mit lokalem Docker-Endpunkt:** Sobald die Änderung auf dem vom Stack
  verfolgten Branch liegt, denselben Stack in Portainer öffnen und **Pull and redeploy**
  ausführen. Die Compose-Datei verwendet `build: .`: Der Stack wird aus dem
  aktualisierten Repo gebaut, es wird kein Registry-Image gepullt.
- **Manuell gestarteter Compose-Stack:** Im vorhandenen Checkout auf dem Docker-Host
  `git pull --ff-only` und danach `docker compose up -d --build` ausführen.
- Stackname, Datenvolume `poe2-data` und die bestehende Konfiguration beibehalten.
  Vor dem Update das vorhandene Volume sichern und nicht `down -v` ausführen.
  Die SQLite-Datenbank bleibt im Volume; für den Import
  ist keine neue Datenbankmigration nötig. Der bestehende Stack bietet keine eigene
  Anmeldung: nur im vertrauenswürdigen Netz betreiben, nicht direkt im Internet freigeben.
- Portainer dokumentiert, dass `build:` bei bestimmten Remote-Endpunkten nicht
  funktioniert. Dann das Image außerhalb von Portainer bauen, auf den Docker-Host
  laden oder in eine Registry pushen und im Stack `build:` durch `image:` ersetzen: [Portainer-Hinweis](https://docs.portainer.io/faqs/known-issues/docker-compose-files-including-build-steps-fail).

### Ausrüstung aus poe.ninja / Path of Building 2

1. Build auswählen und im Equipment-Bereich **Ausrüstung aus poe.ninja / PoB2
   übernehmen** aufklappen. Optional den Charakterlink pro Build in diesem Browser
   speichern, um die Quelle zum Aktualisieren schnell wieder zu öffnen.
2. Auf der poe.ninja-Charakterseite **Importcode für Path of Building** kopieren oder
   einen Exportcode aus Path of Building 2 verwenden. Nicht die URL als Code einfügen.
3. **Importvorschau anzeigen**, die betroffenen Slots prüfen und die Ausrüstung
   übernehmen. Nicht unterstützte oder fehlende Slots werden nicht automatisch geleert.
   Bei einem Wechsel von/zu einem Zweihandstab zeigt die Vorschau auch den verdrängten
   Slot an. Wenn betroffene Slots seit der Vorschau geändert wurden, erneut prüfen.

Der Code wird lokal verarbeitet; keine poe.ninja-Charakter-API und kein OpenAI-Aufruf
für den Import. Der Export ist eine Momentaufnahme. Der getrennte Build-Guide-Link,
GeForce-NOW-OCR und der bestehende Vergleich über die OpenAI Responses API bleiben
unverändert.

Ohne Docker:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload
cd frontend && npm install && npm run dev
```

## Upgrade-Planer

1. Einen Build auswählen und die aktuelle Ausrüstung im Equipment-Bereich prüfen.
2. Budget in Exalted oder Divine Orbs eingeben. Wenn bekannt, aktuelle
   Gesamtresistenzen, Spirit und Attributgrenzen als Notiz ergänzen.
3. **Upgrade-Plan erstellen**: Bis zu drei empfohlene Slots erscheinen in
   Prioritätsreihenfolge. Der Plan trennt Werte, die du behalten musst, von
   Suchfiltern und optionalen Verbesserungen. Fehlende Angaben werden benannt;
   Summen werden nicht aus lückenhafter Ausrüstung abgeleitet.
4. Optional einen Zielslot und bis zu drei konkrete Angebote mit Itemtext und
   Einzelpreis in derselben Währung hinzufügen. Die Empfehlung gilt nur für diese
   Angebote. Ist keines geeignet oder erschwinglich, wird kein Kauf empfohlen.

Der Plan wird nur manuell ausgelöst und nutzt den vorhandenen OpenAI-Key. Es
werden der relevante Build-/Ausrüstungskontext, deine Notiz und die eingegebenen
Itemtexte ausgewertet. Es gibt keine automatische Handelssuche, keine geschätzten
Marktpreise und keinen automatischen Kauf. Nach einem Ausrüstungswechsel den Plan
neu berechnen. Es gibt keine neue Datenbankmigration und keine neuen
Docker-Variablen.

## Aktiver API-Vertrag

### Eigene Builds aus Links

Im Build-Bereich kann eine öffentliche `http(s)`-URL analysiert werden. Der Server lädt die
URL nicht selbst, sondern übergibt sie der OpenAI Responses API mit Websuche und einem strikten
Ausgabeschema. Private IP-Adressen, localhost, Zugangsdaten und URL-Fragmente werden abgewiesen.
Ergebnisfelder und die tatsächlich vom Provider gelieferten URL-Zitate erscheinen zuerst als
Vorschau. Erst die Bestätigung speichert exakt diese Vorschau als versionierten Build.
Alle Builds – auch die beiden mitgelieferten – sind datenbankbasiert und löschbar. Wird der
letzte Build gelöscht, bleibt die Auswahl leer, bis wieder eine Vorschau bestätigt wird.

- `POST /api/builds/previews` analysiert `{ "source_url": "…" }`.
- `POST /api/builds/previews/{id}/confirm` bestätigt eine gültige Vorschau idempotent.
- `GET /api/builds` liefert eingebaute und eigene Builds weiterhin als Liste.
- `GET /api/builds/active` und `PUT /api/builds/active` verwalten die aktive Auswahl.
- `DELETE /api/builds/{build_id}` löscht den Build samt zugeordnetem Equipment.

Die Build-Analyse benötigt wie die Itembewertung einen konfigurierten `OPENAI_API_KEY`.
Die OpenAI-Websuche muss mindestens eine überprüfbare URL-Zitation liefern; ohne Zitation
wird keine Vorschau angeboten.

`POST /api/items/evaluate` verlangt `raw_text`, `target_slot` und akzeptiert `build_id`.
Der Provider erhält Candidate, die relevanten ausgerüsteten Vergleichsitems, den Zielslot,
beobachtete Profilwerte und den vollständigen versionierten Build-Kontext.
Ein leerer einzelner Zielslot endet vor dem Provideraufruf mit HTTP 422. Bei Ring- und
Charm-Kandidaten ist ein leerer, durch den Gürtel freigeschalteter Alternativslot dagegen ein
gültiger, verlustfreier Vergleich;
so kann auch das erste Item dieser Gruppe bewertet und ausgerüstet werden.
Das strukturierte Ergebnis enthält die kompatible `recommendation` (`better`,
`not_better`, `uncertain`) plus Urteil (`upgrade`, `sidegrade`, `downgrade`), Itemnamen,
begrenzte Gewinne und Verluste, vier Build-Auswirkungen und eine klare Empfehlung.
Der v2-Build mit expliziten Item-Prioritäten ist Standard; die v1-Build-ID bleibt verfügbar.

Die GUI erkennt aus der Itemklasse automatisch den Zielslot. Ringe werden unabhängig mit
`ring_1` und `ring_2`, Charms unabhängig mit den durch den Gürtel verfügbaren Positionen
verglichen. Die AI
empfiehlt den besseren Ersatzslot; ein leerer Alternativslot wird deterministisch bevorzugt.
Nur dieser eine Ring-/Charm-Slot wird ersetzt. Ein Staff wird dagegen als gemeinsames Paket
mit Wand und Fokus verglichen und ersetzt beide Slots. Der API-Endpunkt verlangt für ältere
Clients weiterhin einen initialen `target_slot`; `comparison_slots` beschreibt Alternativen,
`target_slots` die tatsächlich gemeinsam ersetzten Slots.

Die Charm-Kapazität wird aus dem ausgerüsteten Gürtel (`Has N Charm Slots`, maximal drei)
abgeleitet. Ohne eindeutige Angabe gilt konservativ nur `charm_1`. Bereits belegte ältere
Slots bleiben sichtbar und als Legacy-Kontext erhalten, sind ohne passende Gürtelkapazität
aber kein neues Ausrüstungsziel.

Der Python-Parser kennzeichnet Eingaben mit `auto_format_status` als `unchanged`, `safe`
oder `ambiguous`. Nur konservative, insert-only Vorschläge für einzeilige Normal-/Magic-
Items werden nach erfolgreichem Identitäts-Reparse automatisch angewendet. Einzeilige
Rare-/Unique-Items bleiben immer `ambiguous` und müssen manuell geprüft werden. Die UI zeigt
eine sichere Änderung als Hinweis; mehrdeutige Vorschläge werden nie automatisch an den
Provider gesendet oder als Equipment gespeichert.

`GET /api/builds` liefert die auswählbaren Build-Versionen. Equipment wird strikt je Build
unter `/api/builds/{build_id}/equipment` verwaltet; Import, Export und Ausrüsten verwenden
dieselbe Basis-URL. Alte Exporte bleiben beim Import kompatibel und werden dem ausgewählten
Build zugeordnet. Profilwerte und bestehende History-/Sale-Daten bleiben vorerst global. Die
Legacy-Backupfunktion arbeitet nur mit dem aktiven Build und verweigert Restore bei Equipment
weiterer Builds, damit kein fremdes Loadout überschrieben wird. Alte
History-/Sale-Daten und Datenbankfelder werden aus
Kompatibilitätsgründen nicht destruktiv migriert, gehören aber nicht mehr zum aktiven UI-
oder Bewertungsflow.

Die GUI kann Equipment-Snapshots mit `schema_version: 1`, `2` oder `3` sowie das
strukturierte Slotformat mit `wand`, `focus`, `helmet`, `body_armour`, `gloves`, `boots`,
`belt`, `ring1`, `ring2` und `amulet` atomar importieren. Importantwort und gespeicherter
Serverzustand werden anschließend gegeneinander verifiziert. v3 ergänzt `charm_1` bis
`charm_3`; v1/v2 bleiben importierbar, neue Exporte verwenden v3. Strukturierte Legacy-Charms
enthalten nur Identität (Rarity, Name und Base). Diese wird gespeichert, ohne Stats zu
erfinden; belastbare Mod-Vergleiche benötigen vollständigen Itemtext. Nach einem erfolgreichen
Vergleich ersetzt „Candidate ausrüsten“ den empfohlenen Slot; ein Staff belegt Wand und Fokus
gemeinsam.

## Qualität

```bash
.venv/bin/ruff check app tests
.venv/bin/pytest -q
cd frontend && npm test -- --run && npm run build
```

## Roadmap

Ein separater Crafting- oder Marktwert-Check ist nicht Teil dieses Releases.
