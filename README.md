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

## ChatGPT-Abo statt API-Key für Bewertungen (Vorschau)

Der **Item-Vergleich** und **Upgrade-Planer** können nach deiner Freigabe über
[Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source)
dein verfügbares ChatGPT-Kontingent nutzen, z. B. mit Plus. Die App wechselt für
diese Bewertungen nie automatisch auf den kostenpflichtigen API-Key. Ein
erreichtes Kontingent oder ein abgelaufener Login wird als Fehler angezeigt.
Die separate Webanalyse neuer Build-Links bleibt API-Key-basiert; ohne Key
steht diese Funktion nicht zur Verfügung. Lokale Texterkennung und PoB2-Import
brauchen weder ein Abo noch einen API-Key.

1. Im **bestehenden** Portainer-Git-Stack die Variablen
   `POE2_AI_PROVIDER=chatgpt_plan` und `POE2_BIND_ADDRESS=127.0.0.1` setzen,
   dann **Pull and redeploy**. Das Datenvolume `poe2-data` behalten.
2. Nutze Docker Engine 28 oder neuer (oder eine Host-Firewall, die den Port
   zuverlässig nur lokal erreichbar macht). Ist Docker auf demselben Rechner wie dein Browser, öffne
   **http://127.0.0.1:8080**. Auf einem separaten Docker-Host nutze einen
   SSH-Tunnel von deinem Rechner aus (ersetze Benutzer und Host):
   ```sh
   ssh -N -L 127.0.0.1:8080:127.0.0.1:8080 BENUTZER@DOCKER-HOST
   ```
   Solange der Tunnel läuft, öffne ebenfalls **http://127.0.0.1:8080**.
   Nicht über LAN-IP oder `localhost` öffnen: OpenAI leitet den Browser
   ausschließlich zur exakten Loopback-Adresse zurück.
3. Rechts unter **ChatGPT-Abo** auf **Continue with ChatGPT** klicken, dein
   Konto wählen und die Nutzung deines Abos freigeben. Die Zugangsdaten bleiben
   serverseitig im Datenvolume. Sie erscheinen nicht im Build-/Equipment-Export;
   das vollständige Docker-Volume und Backups müssen privat bleiben.
4. Zum Abmelden **ChatGPT trennen** wählen. Falls der Zugriff nur lokal
   entfernt werden konnte, kannst du ihn auch in den ChatGPT-Nutzungseinstellungen
   entziehen.

Der Abo-Modus ist für einen einzelnen lokalen Nutzer gedacht. Den Docker-Port
nicht freigeben oder über einen Reverse Proxy erreichbar machen. Hänge keine
fremden Container an das Compose-Netzwerk. Bei einem Start ohne Docker den
Server direkt an `127.0.0.1:8080` binden und Uvicorn mit
`--no-access-log --no-proxy-headers` starten.
Mit `POE2_AI_PROVIDER=api_key` stellst du den vorherigen Betrieb wieder her;
dann kannst du bei Bedarf auch die bisherige LAN-Bindung wieder setzen.

### Optional: feste Adresse im Heimnetz mit HTTPS

Der tägliche Zugriff kann über einen separaten, passwortgeschützten Caddy-Stack
laufen. Die App bleibt für **Anmeldung, Erneuerung und Trennen** des ChatGPT-Kontos
zusätzlich per SSH-Tunnel erreichbar. Eine bestehende Freigabe und das Datenvolume
des PoE-Stacks bleiben dabei unverändert. Kein Port 80/443 und keine
Portweiterleitung, kein öffentlicher Tunnel und kein zusätzlicher Zugriff auf die Datenbank.

1. Lass den PoE-Stack unverändert im Abo-Modus mit Loopback-Portbindung laufen.
   Prüfe in Portainer die private Host-IP, das lokale Subnetz, den
   Container-Namen der App und das Netzwerk. Bei einem abweichenden Namen
   des PoE-Stacks müssen Netzwerkname und Upstream entsprechend gesetzt sein.
2. Erzeuge für den Browser-Login ein eigenes starkes Kennwort. Erstelle den
   bcrypt-Hash interaktiv auf einem Rechner mit Docker:
   ```sh
   docker run --rm -it caddy:2.11.9-alpine caddy hash-password
   ```
   Trage nur den Hash in der Stackvariable ein; weder Kennwort noch Hash gehören ins Git-Repo.
3. Lege in Portainer einen **separaten** Git-Stack, z. B. `poe2-checker-lan`,
   auf demselben lokalen Docker-Endpunkt an. Setze den Compose-Pfad auf
   `compose.lan.yaml` und setze folgende Stackvariablen:
   - `POE2_LAN_ADDRESS`: die private IP (oder ein bereits im LAN auflösbarer Name).
   - `POE2_LAN_BIND_IP`: die private IP des Docker-Hosts, **nicht** `0.0.0.0`.
   - `POE2_LAN_CIDR`: nur das eigene Heimnetz, z. B. `192.168.1.0/24`.
   - `POE2_LAN_PASSWORD_HASH`: bcrypt-Hash aus Schritt 2.
   - Optional `POE2_LAN_PORT` (Standard `8443`), `POE2_LAN_USER` (Standard `poe`),
     `POE2_LAN_APP_NETWORK` und `POE2_LAN_UPSTREAM` für abweichende Stacknamen.
4. Über einen bereits verifizierten Zugang zum Docker-Host ausschließlich
   das **öffentliche** Zertifikat exportieren (nie den privaten Schlüssel):
   ```sh
   docker cp poe2-checker-lan-lan-1:/data/caddy/pki/authorities/local/root.crt ./poe-checker-ca.crt
   openssl x509 -in poe-checker-ca.crt -noout -fingerprint -sha256
   ```
   Das Zertifikat über einen vertrauenswürdigen Weg auf den Browser-Rechner
   übertragen, den Fingerabdruck prüfen und es nur im gewünschten Browserprofil
   oder auf dem gewünschten Gerät als vertrauenswürdig importieren. Nicht die
   Zertifikatsprüfung umgehen. Die Caddy-Datenvolume enthält den privaten
   CA-Schlüssel und muss vertraulich bleiben.
5. Die **eigene** HTTPS-Adresse öffnen, z. B. `https://192.168.1.20:8443`, und
   mit dem separaten Browser-Login anmelden. Normale KI-Bewertungen nutzen
   die gespeicherte ChatGPT-Freigabe serverseitig. Wenn diese später neu
   erteilt werden muss, vorübergehend den bekannten SSH-Tunnel für
   `http://127.0.0.1:8080` verwenden.

Der zusätzliche Stack veröffentlicht ausschließlich den gewählten TLS-Port auf
der privaten IP und beschränkt ihn auf das angegebene Subnetz. Hänge keine fremden
Container an das gemeinsame Netzwerk. Für einen Rückbau nur den LAN-Stack
entfernen und den separat importierten CA-Vertrauensanker löschen; der PoE-Stack,
seine Builds und die bisherige SSH-Adresse bleiben bestehen.
