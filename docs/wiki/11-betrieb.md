# 11 · Betrieb, Backup und Updates

## Dienste

| Container | Aufgabe | Status |
|---|---|---|
| `ota-traefik` | Ingress, TLS, Routing zu den Sessions | ✅ |
| `ota-web` | Oberfläche (statisch ausgeliefert) | ✅ |
| `ota-api` | REST-API, Anmeldung, Rechte, Geschäftslogik | ✅ |
| `ota-agent` | **Einziger** Dienst mit Docker-Zugriff; startet Container und Displays | ✅ |
| `ota-db` | PostgreSQL 16 | ✅ |
| `ota-firewall` | **Der Router aller Arbeitsplätze**: nftables, NAT, Namensdienst, Portfreigaben. Ohne ihn hat kein Arbeitsplatz Netz | ✅ |
| `ota-ki` | Der KI-Durchgang, optional: führt mehrere KI-Server unter `ki.ota` zusammen und zählt die Nutzung; optional mit einem Eingang für externe Dienste wie Open WebUI (`OTA_KI_EXTERN_PORT`). Läuft im Namensraum von `ota-firewall` ([Kapitel 28](28-ide-ai.md#mehrere-ki-server-ki-durchgang-und-nutzungsstatistik)) | ✅ |
| `ota-turn` | Vermittelt den Medienstrom für Golden Images mit Selkies 1.6.2 (WebRTC). Selkies 2.0 braucht ihn nicht | ✅ |
| `ota-repo`, `ota-repo-web` | Die eigene Paketquelle, mit `ota-selkies`; der Spiegel darin nur mit `OTA_REPO_SPIEGEL=1` ([Kapitel 26](26-paketquellen.md)) | ✅ |
| `ota-registry` | Eigene Registry für die gebauten Images | ✅ |
| `ota-keycloak` | Identitätsanbieter, mitgeliefert oder abgeschaltet | ✅ |
| `ota-worker` | Leerlauf- und Waisen-Aufräumer laufen derzeit in `ota-api` mit | ✅ teilweise |

**Was ein Neustart kostet**, nach Dienst getrennt:

| Neustart von | Wirkung auf laufende Arbeitsplätze |
|---|---|
| `ota-api`, `ota-web`, `ota-agent` | **keine.** Der Bildstrom geht direkt über Traefik zum Container |
| `ota-traefik` | Der Bildstrom hängt für ein paar Sekunden, dann verbindet sich der Betrachter neu |
| `ota-firewall` | Die Arbeitsplätze sind **kurz ohne Netz**. Der Abgleich zieht die Anbindung selbst nach (alle 30 s); wer währenddessen lädt, sieht einen Abbruch |
| `ota-db` | Die Oberfläche meldet Fehler; laufende Ströme merken nichts |
| `ota-ki` | Mit KI-Durchgang: Anfragen über `ki.ota` scheitern ein paar Sekunden. Abgefangener Verkehr geht solange direkt zum KI-Server |

### Warum der Agent getrennt ist

Der Docker-Socket ist gleichbedeutend mit Root auf dem Host. Die API verarbeitet Nutzereingaben und
bekommt ihn deshalb **nicht**. Nur der Agent spricht mit Docker, über eine schmale interne
Schnittstelle. Traefik erhält den Socket nur lesend.

## Netze

| Netz | Wer | Zweck |
|---|---|---|
| `ota_public` | Traefik, Web, API, Keycloak, TURN | von aussen erreichbar |
| `ota_internal` | API, DB, Agent, Registry | `internal` — kein Weg nach draussen |
| `ota_uplink` | Der Router | sein **einziger** Weg nach draussen |
| `ota-n-<sitzung>` | je ein Arbeitsplatz + der Router | eines je Sitzung, `internal`, ohne Standardroute |

**Ein Sammelnetz für alle Sitzungen gibt es seit dem 2026-09-04 nicht mehr.** Es war der Grund,
aus dem sich Arbeitsplätze gegenseitig und den Agent erreichen konnten: Auf **derselben** Brücke
greift `iptables` gar nicht, solange `br_netfilter` nicht geladen ist — eine Regel dagegen hätte
also nichts genützt. Jede Sitzung bekommt jetzt ihr eigenes Netz, angelegt vom Agent, und alle
enden im Router. Aufbau und Bedienung: [Kapitel 23](23-netz.md), Begründung:
[`firewall.md`](../../firewall.md).

Die Sitzungsnetze sind `internal` und die Brücke des Wirts hat dort **keine Adresse**. Vom Host aus
ist ein Arbeitsplatz deshalb nicht anzupingen — das ist kein Fehler, sondern der Punkt. Wer
hineinsehen will:

```bash
docker exec -it ota-s-<id> bash
docker exec ota-firewall nft list table inet ota | less    # das ganze Regelwerk
```

## Alltag

```bash
cd /opt/openterminalapps/deploy

docker compose ps                  # Zustand
docker compose logs -f ota-api     # Logs
docker compose restart ota-api     # Neustart eines Dienstes
docker compose down                # Alles stoppen (Sessions laufen weiter!)
```

> Ein Neustart von API oder Oberfläche **unterbricht laufende Sessions nicht**. Traefik leitet direkt
> zu den Session-Containern; die Anwendung ist am Datenstrom nicht beteiligt. Das ist ein bewusster
> Vorteil des Aufbaus und macht Updates im laufenden Betrieb unkritisch.

## Protokolle ✅

Jeder Container behält **10 MB in drei Dateien**, dann wirft Docker die älteste weg. Einstellbar
über `OTA_LOG_MAX_SIZE` und `OTA_LOG_MAX_FILE` in `deploy/.env` — für die Dienste **und** für jeden
Arbeitsplatz.

```bash
docker compose logs -f ota-api          # mitlesen
docker inspect ota-traefik --format '{{.HostConfig.LogConfig.Config}}'
du -sh $(docker inspect ota-traefik --format '{{.LogPath}}')
```

**Ohne diese Grenze schreibt Docker, bis die Platte voll ist**, und das ist keine graue Theorie:
Auf dieser Anlage stand Traefiks Protokoll nach vier Tagen bei 23 MB, weil dort jede abgelehnte
Anfrage mit Absenderadresse landet — rund zwei Gigabyte im Jahr, für einen einzigen Dienst. Läuft
die Platte voll, steht alles gleichzeitig, und die Datenbank zuerst.

Ein Arbeitsplatz ist dabei der gesprächigste Container überhaupt: X-Server, Fenstermanager und
jede Anwendung schreiben nach stdout. Eine Anwendung in einer Absturzschleife füllte damit die
Platte des **Wirts** — und träfe alle Arbeitsplätze, nicht nur den eigenen.

> **Die Einstellung wirkt erst, wenn ein Container neu erzeugt wird** (`make update`), nicht beim
> blossen Neustart. Laufende Arbeitsplätze behalten ihre bis zum nächsten Start.

**Das ist zugleich die Aufbewahrungsfrist.** In den Protokollen stehen IP-Adressen; ohne Grenze
bewahrt eine Anlage sie ewig auf. Sie verschwinden jetzt, wenn die Datei überschrieben wird, und
nicht erst, wenn jemand aufräumt ([`dsgvo.md`](../../dsgvo.md), Abschnitt 4). Wer länger
zurückschauen will, schickt die Protokolle an einen Sammler — dafür ist dieser Treiber nicht
gedacht.

### Wo es steht: Betrieb → Protokoll ✅

**Betrieb** hat vier Reiter: *Sessions* (wer arbeitet gerade), *Protokoll*, *Sicherung* und
*KI-Nutzung* ([Kapitel 28](28-ide-ai.md#nutzungsstatistik)). Das
Protokoll zeigt die letzten 120 Vorgänge, neueste zuerst, in fünf Spalten:

| Spalte | Was darin steht |
|---|---|
| **Zeit** | Tag und Uhrzeit auf die Sekunde |
| **Wer** | Der Anmeldename des Handelnden — bei Vorgängen ohne Konto ein Strich |
| **Was** | Der Vorgang **im Klartext**, nicht als technischer Name |
| **Betrifft** | Woran, sofern sich das benennen lässt (Kennung des Objekts) |
| **Von wo** | Die Absenderadresse |

Fehlschläge stehen in der Warnfarbe — *Anmeldung fehlgeschlagen*, *Zweiter Faktor falsch*,
*Rückfallcode falsch*. Wer eine Häufung an einer Adresse sieht, sieht einen Versuch.

> **Der Klartext ist kein Beiwerk.** Bis zum 2026-09-05 hatten 23 von 78 vorkommenden Vorgängen
> eine lesbare Beschriftung; der Rest stand als roher Bezeichner da — darunter ausgerechnet
> `session.attached`, der Eintrag, den ein Betroffener oder ein Betriebsrat lesen können muss. Er
> heisst jetzt **„Auf fremden Bildschirm geschaltet"**. Wer einen neuen Vorgang protokolliert,
> trägt seinen Klartext in `web/src/screens/Monitor.tsx` ein — sonst steht er dort wieder als
> Endpunktname.

### Und das Protokoll in der Datenbank ✅

Das `audit_log` hat eine eigene Frist, und zwar zwei — weil darin zwei verschiedene Dinge stehen:

| Klasse | Frist | Einstellbar |
|---|---|---|
| **Verhalten** — Anmeldungen und Sitzungen. Welche Anwendung jemand öffnet, wird seit 2026-11-19 nicht protokolliert | 90 Tage | `OTA_PROTOKOLL_VERHALTEN_TAGE` |
| **Verwaltung** — wer was geändert hat, und wer sich aufgeschaltet hat | 365 Tage | `OTA_PROTOKOLL_VERWALTUNG_TAGE` |

**Die IP-Adresse** steht seit 2026-11-19 nur noch dort, wo sie einen Zweck hat: bei gescheiterten
und auffälligen Anmeldungen (von wo probiert jemand Passwörter?), bei Vorgängen von Konten mit
Verwaltungsrechten (von wo aus wurde ein solches Konto benutzt?) und bei Vorgängen ohne Konto. Bei
erfolgreichen Anmeldungen, Sitzungen und allem, was normale Nutzer tun, bleibt das Feld leer;
`arbeitsplatz.root` zählt dabei nicht als Verwaltungsrecht. Die Sperre nach Fehlversuchen braucht
das Protokoll nicht. Die Regel steht in `audit.mit_ip`, ältere Einträge hat die Migration
`b7c3e9f1a425` bereinigt.

`0` heisst „nie löschen". Aufgeräumt wird einmal täglich, in Häppchen von 5.000 Zeilen — ein
`DELETE` über Hunderttausende hielte die Tabelle fest, und in die schreibt jede Anmeldung. Der
Vorgang steht selbst im Protokoll (`protokoll.aufgeraeumt`), sonst sähe eine Lücke in den Daten
später aus wie ein Ausfall.

Von Hand anstossen, ohne bis Mitternacht zu warten:

```bash
docker compose exec api python -c "
from ota.db import SessionLocal
from ota import audit
with SessionLocal() as db: print(audit.aufraeumen(db))"
```

> **`session.attached` gehört in die lange Klasse**, obwohl der Name mit `session.` anfängt. Die
> kurze Klasse ist deshalb eine ausdrückliche Liste in `api/ota/audit.py` und keine Regel über
> Präfixe. Wer eine neue, häufige Aktion einführt, trägt sie dort ein — was nicht in der Liste
> steht, wird im Zweifel behalten.

### Eine Kopie an einen Syslog-Server ✅

*Seit dem 2026-11-25.* Unter **Einstellungen → Protokoll und Löschen → Protokoll an Syslog**. Jeder Eintrag im Protokoll
geht dann **zusätzlich** an einen Syslog-Server. Wozu: Wer Zugriff auf die Datenbank hat, kann
Einträge ändern oder löschen, auch über sich selbst. Eine Kopie an einem Ort, den die
Administratoren von OTA nicht verwalten, macht das sichtbar (Rechenschaft, Art. 5 Abs. 2 DSGVO).

| Einstellung | Werte |
|---|---|
| Server, Port | Name oder Adresse ohne Schema; Port meist 514 (UDP, TCP) oder 6514 (TLS) |
| Übertragung | **TCP** *(Vorgabe)*, **TLS** (RFC 5425, ab TLS 1.2, Zertifikat und Name werden geprüft) oder **UDP** (ohne Bestätigung) |
| Rahmung (TCP) | **mit Länge** *(Vorgabe, RFC 6587 Octet Counting, rsyslog und syslog-ng)* oder Zeilenumbruch. TLS immer mit Länge |
| CA-Zertifikat (TLS) | die CA des Syslog-Servers im PEM-Format; leer: die öffentlichen CAs |
| Umfang | **ohne Alltag** *(Vorgabe)*: erfolgreiche Anmeldungen und Sitzungsbeginn und -ende bleiben in OTA, gescheiterte Anmeldungen und alles andere gehen mit; oder **alles** |
| Facility, Absender | Vorgabe `authpriv` und `ota` |

**Testnachricht senden** prüft die Werte im Formular, auch ungespeichert, und sagt, was fehlt:
Name nicht auflösbar, Verbindung abgelehnt, keine Antwort, Zertifikat abgelehnt. Bei UDP heißt
„gesendet“ nur, dass das Paket hinausging.

**Das Format** ist RFC 5424, die Nachricht der Eintrag als JSON:

```text
<85>1 2026-11-25T17:58:03.120Z ota ota - user.deleted - {"id":"…","ts":"…","action":"user.deleted","actor":"anna","object_type":"user","object_id":"…","ip":"10.0.0.5","detail":{…}}
```

Schwere 4 (Warnung) für Gescheitertes und Abgewiesenes (`login.failed`, `…refused`, `…rejected`),
sonst 5 (Notiz). Die Aktion steht als MSGID im Kopf; danach filtern geht ohne JSON.

**Nichts geht verloren.** Gesendet wird alle fünf Sekunden aus der Tabelle, nicht im Augenblick
des Schreibens. Ist der Server weg, bleibt der Stand stehen; was in der Zeit ins Protokoll kam,
folgt, sobald er wieder antwortet, auch nach einem Neustart der API. Ein Eintrag, dessen
Transaktion länger lief und deshalb eine ältere Zeit trägt als ein schon gesendeter, kommt auch
an: OTA schaut zwei Minuten zurück und merkt sich, was es dort schon gesendet hat. Doppelt
ankommen kann ein Eintrag nur, wenn die Verbindung mitten im Senden abbricht. Eingeschaltet wird
ab dem Zeitpunkt des Schaltens, nicht mit dem bisherigen Protokoll.

Den Zustand zeigt der Abschnitt selbst: gesendet seit dem Start der API, zuletzt, noch nicht
gesendet, und ein Fehler, solange der Server nicht erreichbar ist. Im Log der API steht ein
Fehler einmal, nicht alle fünf Sekunden.

**Datenschutz:** Der Syslog-Server bekommt dieselben Einträge wie das Protokoll, mit Namen und,
wo OTA sie speichert, Adressen. Damit gilt dort eine eigene Frist; sie gehört ins Löschkonzept
(`dsgvo.md`, Abschnitt 4). „Ohne Alltag“ hält das Arbeitszeitprofil in OTA.

**Im Protokoll:** `syslog.eingestellt`, mit allen Werten; vom CA-Zertifikat nur, ob es eines gibt.

## Was unter „Einstellungen" steht ✅

Was dort steht, gilt für die ganze Anlage und nicht für eine Sitzung. Es braucht das Recht
`settings.manage`. Seit dem 2026-12-18 ist die Seite in Reiter aufgeteilt; der zuletzt gewählte
bleibt, bis der Browser-Tab geschlossen wird.

| Reiter | Was darin steht |
|---|---|
| **Allgemein** | Standardsprache, Marke ([Kapitel 22](22-marke.md)) |
| **Anmeldung** | Abmelden nach Untätigkeit (unten), Verzeichnis, Notfallkonto, Übernahme ([Kapitel 8](08-nutzer-und-gruppen.md), [Kapitel 18](18-zentrale-anmeldung.md)) |
| **Dateien und Platz** | Gruppenlaufwerke an oder aus, Größe je geteiltem Ordner ([Kapitel 17](17-ablage-und-startskript.md)), Kontingent je Zuhause und Untergrenze für den Plattenplatz (unten) |
| **Anwendungen** | erlaubte Ziele für Web-Anwendungen ([Kapitel 18](18-zentrale-anmeldung.md)), Erweiterungen ([Kapitel 39](39-erweiterungen.md)) |
| **Git** | OTA-Git ([Kapitel 27](27-git.md)) |
| **KI** | IDE-AI ([Kapitel 28](28-ide-ai.md)), opencode ([Kapitel 38](38-opencode.md)), KI-Sicherheit ([Kapitel 41](41-ki-sicherheit.md)) |
| **Protokoll und Löschen** | Protokoll an Syslog (oben), Löschen von Konten ([Kapitel 8](08-nutzer-und-gruppen.md)) |

## News ✅

Meldungen an alle Nutzer: Wartungsfenster, neue Workspaces, Änderungen. Der Eintrag **News** steht
für alle in der Seitenleiste, gleich unter Start.

**Schreiben** darf, wer `settings.manage` hat. Auf der News-Seite:

1. **Neuer Beitrag**, Titel und Text in **Markdown** eingeben. **Vorschau** zeigt, wie es aussieht.
   Es gilt dieselbe Schreibweise wie im Handbuch: `**fett**`, `*kursiv*`, Code in Backticks,
   `## Überschrift`, Listen mit `-` und Links `[Text](https://…)`. Dazu zweierlei, was das Handbuch
   nicht kennt:
   - **Zeilenumbrüche** bleiben, wie in einer Mail. Eine Leerzeile beginnt einen neuen Absatz.
   - **HTML** gilt: `<center>`, `<font color="red">`, `<span style="color:#c00">`, `<u>`,
     `<br>`, Tabellen, `<details>` und Ähnliches. Markdown darin geht weiter, wenn die Tags auf
     eigenen Zeilen stehen. Bilder nur von OTA selbst oder als `data:`-Adresse, fremde blockiert
     der Browser.
2. **Wichtig** für Meldungen, die jeder lesen muss (siehe unten).
3. **Oben anheften** hält einen Beitrag über allen anderen, etwa eine laufende Wartung.
4. **Entwurf** speichert, ohne dass Nutzer etwas sehen.
5. **Veröffentlichen.**

**Der Punkt in der Seitenleiste** zeigt jedem, wie viele Beiträge seit seinem letzten Besuch der
News-Seite veröffentlicht wurden. Wer die Seite öffnet, hat alles gelesen. Wer sie nie geöffnet
hat, sieht die Beiträge der letzten 30 Tage als neu. Der Stand liegt in der Datenbank, nicht im
Browser, und gilt deshalb an jedem Rechner. Die Seitenleiste fragt alle fünf Minuten nach.

**Wichtige Beiträge** stehen immer ganz oben, noch über den angehefteten, und sind rot umrandet.
Unter dem Text steht ein Kästchen **Gelesen**. Solange jemand es nicht gesetzt hat, zeigt die
Seitenleiste neben **News** zusätzlich zum Punkt eine rote Fahne **WICHTIG!!!**, deren Spitze auf
den Eintrag zeigt. Ein Klick auf die Fahne öffnet die News. Wichtig dabei:

- **Das Öffnen der Seite reicht nicht.** Erst das Kästchen nimmt die Fahne weg. Wer es wieder
  abwählt, bekommt die Fahne zurück.
- **Auf der News-Seite selbst** steht keine Fahne, dort ist der rot umrandete Beitrag mit dem
  Kästchen zu sehen.
- **Auch neue Konten** sehen alle wichtigen Beiträge als unbestätigt. Was nicht mehr wichtig ist,
  schaltet die Verwaltung beim Bearbeiten wieder auf nicht wichtig; dann verschwindet die Fahne bei
  allen.
- **Wer bestätigt hat, sieht nur der Mensch selbst.** Die Verwaltung bekommt keine Liste, und die
  Bestätigung steht nicht im Protokoll: Eine Übersicht, wer wann was gelesen hat, wäre eine
  Verhaltenskontrolle. Gespeichert werden Beitrag, Konto und Zeitpunkt, nur für die Fahne. Das fällt
  weg, wenn der Beitrag oder das Konto gelöscht wird. Die Auskunft nach Art. 15 enthält es.

**Korrigieren zählt nicht erneut:** Das Veröffentlichungsdatum setzt das erste Veröffentlichen. Wer
einen Tippfehler behebt, schickt niemandem den Punkt noch einmal. Die Änderung steht unter dem Datum
(„geändert am …").

**Sicher:** Der Text wird im Browser gerendert, das HTML darin geht durch eine Positivliste.
Gestalten darf es, ausführen nicht: Skripte, `on…`-Attribute, `javascript:`-Verweise, Formulare,
Frames und `position` in `style` fallen weg. Anlegen, Ändern und Löschen stehen im Protokoll (Betrieb → Protokoll).

### Umfragen ✅

*Seit dem 2026-12-18.* Ein Beitrag kann eine Umfrage enthalten. Im Editor **Umfrage** einschalten:

- **Umfragen-Tag**, zum Beispiel „Umfrage Dezember 2026“. Unter diesem Namen stehen die Ergebnisse.
  Mehrere Beiträge mit demselben Tag, etwa eine Erinnerung, werden zusammen ausgewertet; das Feld
  schlägt vorhandene Tags vor.
- **Fragen**, beliebig viele (bis 50). Jede ist entweder **Antwortmöglichkeiten**, selbst
  formuliert, wahlweise mit **Mehrere wählbar**, oder **Freitext**. Ja/Nein ist eine Frage mit den
  Möglichkeiten „ja“ und „nein“, eine Schulnote eine mit „1“ bis „6“.
- **Offen bis einschließlich** (optional) und **Geschlossen**: Danach nimmt die Umfrage keine
  Antworten mehr an.

Beantworten lässt sich eine Umfrage, sobald der Beitrag veröffentlicht ist. Jeder kann seine
Antwort später **ändern** oder **zurückziehen**, solange die Umfrage offen ist. Gibt es schon
Antworten, lassen sich Texte noch korrigieren, aber keine Fragen oder Möglichkeiten mehr
hinzufügen, entfernen oder umstellen; sonst passten die Antworten nicht mehr zu den Fragen.

**Ergebnisse** stehen im Reiter **Umfrageergebnisse**, den nur sieht, wer News schreiben darf:
Tag wählen, dann je Umfrage und Frage der Anteil jeder Antwortmöglichkeit in Prozent der Antworten
auf diese Frage, bei Freitexten alle Antworten. **Als CSV herunterladen** liefert alle Antworten
eines Tags, eine Zeile je Teilnahme, ohne Namen und ohne Zeitpunkt. Wird der Beitrag gelöscht,
bleiben die Ergebnisse; weg sind sie erst mit **Löschen** im Reiter Umfrageergebnisse. Export und
Löschen stehen im Protokoll (`umfrage.exportiert`, `umfrage.geloescht`).

**Anonym.** Bei den Antworten steht kein Konto, sondern nur ein Kennwert, den OTA aus Umfrage und
Konto mit einem geheimen Schlüssel berechnet (`OTA_JWT_SECRET`, liegt nicht in der Datenbank). So
findet OTA die eigene Antwort zum Ändern wieder, aber weder die Oberfläche noch die Datenbank allein
verraten, wer was geantwortet hat. Ohne Zeitstempel und ohne Eintrag im Protokoll. Wer den Server
samt Schlüssel in der Hand hat, könnte die Zuordnung nachrechnen; das ist der Preis dafür, dass sich
Antworten ändern lassen. **Wird `OTA_JWT_SECRET` geändert**, findet niemand seine alte Antwort mehr,
und eine neue Antwort zählt als weitere Teilnahme.

API: `GET /api/news`, `GET /api/news/ungelesen` (Punkt und Fahne), `POST /api/news/gelesen`,
`POST` und `DELETE /api/news/{id}/bestaetigt` (Kästchen „Gelesen“) für alle;
`PUT` und `DELETE /api/news/{id}/umfrage` (eigene Antwort) für alle;
`POST /api/news`, `PUT` und `DELETE /api/news/{id}`, `GET /api/news/umfragen`,
`GET /api/news/umfragen/ergebnisse?tag=…` (auch `.csv`) und `DELETE /api/news/umfragen/{id}` mit
`settings.manage`.

## Sprache ✅

**Verwaltung → Einstellungen → Allgemein → Sprache → Standardsprache.**

OTA spricht Deutsch und Englisch. Jeder schaltet mit dem kleinen Umschalter **DE | EN** oben rechts
um; die Wahl gilt in diesem Browser und wird am Konto gemerkt, damit sie an einem anderen Rechner
wieder gilt. Die **Standardsprache** gilt für alle, die nie gewählt haben:

- die Oberfläche, auch die Anmeldeseite von OTA selbst,
- die Anmeldeseite von Keycloak — OTA gibt die Sprache bei jeder Anmeldung mit (`ui_locales`) und
  setzt die Vorgabe des Realms für den Fall, dass Keycloak ohne OTA aufgerufen wird,
- das Handbuch: Kapitel kommen auf Englisch aus `docs/wiki/en/`, sonst aus `docs/wiki/`.

Meldungen des Servers stehen im Quelltext auf Deutsch und werden im Browser übersetzt, genau wie die
Oberfläche (`web/src/lib/i18n.en.ts`). Wer einen Text hinzufügt, prüft mit
`python3 scripts/i18n-pruefen.py`, dass er einen englischen Eintrag hat; `make test` läuft diese
Prüfung als Erstes.

## Anmeldefrist ✅

**Verwaltung → Einstellungen → Anmeldung → Abmelden nach Untätigkeit.**

Wie lange jemand angemeldet bleibt, ohne etwas zu tun. Der Regler kennt acht Stufen zwischen
30 Minuten und 48 Stunden; ab Werk sind es acht Stunden — ein Arbeitstag, also einmal anmelden am
Morgen.

Die Frist misst **Untätigkeit**. Jede Anfrage der Oberfläche schiebt sie nach vorn, und die
Oberfläche fragt im 15-Sekunden-Takt nach dem Zustand der Sessions. Wer einen Tab offen hat und
darin arbeitet, wird also nicht abgemeldet.

Die Änderung wirkt ab der nächsten Anmeldung und für jede Sitzung, die danach verlängert wird.
Bereits ausgestellte Zugänge behalten ihre alte Frist bis zur nächsten Verlängerung — wer die
Frist drastisch kürzt und sofortige Wirkung braucht, setzt zusätzlich die Sitzungen zurück
(Nutzer → Konto → Passwort ändern macht alle bestehenden Zugänge ungültig).

> Nicht zu verwechseln mit dem **automatischen Beenden von Sessions**. Das steht je Workspace unter
> *Ressourcen → Sitzung endet nach Inaktivität* und betrifft den Container, nicht die Anmeldung.

## Schema und Migrationen ✅

Beim Start der API laufen drei Schritte, und jeder deckt ab, was der vorige nicht kann:

1. **Migrationen** (`alembic upgrade head`). Auf einer leeren Datenbank baut das alles auf.
   Steht schon ein Schema da, ohne dass Alembic es kennt — etwa eine Anlage aus der Zeit davor —,
   wird es auf den Ausgangsstand **gestempelt** statt migriert; ein `CREATE TABLE` auf bestehende
   Tabellen würde nur scheitern.
2. **`create_all`** für Tabellen, zu denen es noch keine Migration gibt.
3. **Fehlende Spalten ergänzen** (`schema_sync.py`). `create_all` tut das nämlich nicht — und
   genau daran ist am 2026-08-27 eine laufende Anlage gescheitert.

Schritt 2 und 3 sind das Netz fürs Weiterbauen, **nicht der Ersatz für eine Migration**. Was sie
ergänzt haben, steht im Protokoll und gehört nachgetragen:

```bash
docker compose -f deploy/docker-compose.yml logs api | grep "Spalte ergänzt"
```

**Scheitert die Migration, startet der Dienst trotzdem.** Ein Dienst, der wegen eines
Migrationsproblems gar nicht erst hochkommt, lässt sich auch nicht mehr reparieren.

Eine neue Migration schreiben:

```bash
docker compose -f deploy/docker-compose.yml exec -w /app api \
  alembic revision --autogenerate -m "was sich ändert"
docker cp ota-api:/app/migrations/versions/. api/migrations/versions/
```

Der zweite Befehl ist nötig, weil das Verzeichnis im Abbild liegt und nicht eingehängt ist.

## Speicher: wer zuerst stirbt ✅

Alle Anwendungen eines Nutzers teilen sich **ein** Speicherlimit. Reisst eine davon es, sucht der
Kernel ein Opfer — und ohne Zutun trifft es gern den grössten Prozess. Das kann Xvnc sein; dann
stirbt der ganze Arbeitsplatz an einer einzigen Anwendung.

OTA setzt deshalb beim Start jeder Anwendung `oom_score_adj=500` auf sie und alle ihre
Kindprozesse. Die Infrastruktur im Container bleibt bei 0. Bei Speichernot trifft es damit eine
Anwendung, nicht den Arbeitsplatz.

Nachsehen lässt sich das so:

```bash
docker exec <container> bash -lc \
  'for p in $(pgrep -f code/code | head -3); do echo "$p $(cat /proc/$p/oom_score_adj)"; done'
```

> **Eine Ausnahme, die man kennen sollte:** Anwendungen, die ihre Arbeit an einen bereits laufenden
> Dienst übergeben statt selbst zu arbeiten — `xfce4-terminal` etwa reicht an seinen eigenen
> Hintergrunddienst weiter —, entkommen dem Wert. Bei den Speicherfressern (allem auf
> Electron- oder Chromium-Basis) greift er, und darauf kommt es an.

## Update

```bash
sudo make backup     # erst sichern
git pull
sudo make update     # .env ergänzen, bauen, starten
```

Migrationen laufen beim Start der API von selbst und nie destruktiv. Was `make update` im Einzelnen
tut und was es nicht anfasst, steht in der README unter *Aktualisieren*.

### Sicherheitslücken (CVEs) ✅

*Seit dem 2026-10-26.* `make update` bringt Sicherheitsupdates mit:

* **Fremde Dienste** (Postgres, Keycloak, Traefik, Registry …) zieht es neu — innerhalb
  der Versionsreihe, die `deploy/docker-compose.yml` nennt (`postgres:16-alpine` bleibt 16).
* **Eigene Images** (api, agent, web, firewall, repo, turn) baut es auf frischer Basis
  (`--pull`) und mit `apt-get upgrade` bzw. `apk upgrade`. Damit der Build-Cache diese Schicht
  nicht einfriert, hängt sie an der Kalenderwoche (`OTA_PAKETSTAND`): Sie wird spätestens
  wöchentlich neu gebaut.
* **Das Basisimage der Arbeitsplätze** baut `scripts/build-desktop-image.sh --pruefen` ebenso, das
  Root-Basisimage `make root-image`. Danach die Arbeitsplatz-Images unter **Software** neu bauen.

Was übrig bleibt, zeigt

```bash
make cve                              # Übersicht je Image
scripts/cve-pruefen.sh --liste        # jedes betroffene Paket mit behebender Fassung
```

Gescannt wird mit [grype](https://github.com/anchore/grype) als Wegwerf-Container, gezählt nur,
was sich beheben lässt. Seine Datenbank liegt unter `/srv/ota/runtime/grype`. Was nach einem
Update bleibt, steckt in fremden Programmen — etwa Go-Bibliotheken in `registry` oder in Dockers
`buildx` — und kommt mit deren nächster Fassung.

Die Python-Abhängigkeiten stehen fest in `api/requirements.txt`, `agent/requirements.txt`,
`firewall/requirements.txt` und — mit Prüfsumme — `third_party/selkies/ota-abhaengigkeiten.txt`.
Prüfen lassen sie sich ohne Stack:

```bash
docker run --rm -v "$PWD/api/requirements.txt:/r.txt:ro" python:3.13-slim \
  sh -c 'pip install -q pip-audit && pip-audit -r /r.txt'
```

### Das Banner während des Updates ✅

*Seit dem 2026-10-12.* Ab dem ersten Schritt von `make update` zeigt **jede OTA-Seite** oben ein
Banner — Dashboard, Anmeldung und jede Sitzung, auch im eigenen Tab:

> **Achtung!** OTA Update im Gange, bitte laden Sie alle OTA-Seiten neu, sobald diese Meldung
> verschwunden ist.

Es verschwindet erst, wenn die neue API gesund ist; wer dann neu lädt, bekommt die neue Fassung und
keine Fehlerseite. Während API und Weboberfläche neu starten, bleibt es stehen — keine Antwort ist
kein Grund, es auszublenden. Klicks gehen hindurch: Wer gerade arbeitet, kann weiterarbeiten.

* **So funktioniert es:** `scripts/wartung.sh an` setzt eine Marke in der Datenbank (`settings`,
  Schlüssel `wartung.update`) — die Datenbank läuft während des Updates durch, die API nicht.
  Jede Seite fragt alle 15 Sekunden `GET /api/wartung` (ohne Anmeldung, `no-store`).
  `scripts/wartung.sh aus` wartet, bis `ota-api` gesund ist, und nimmt die Marke weg.
* **Scheitert ein Update, bleibt das Banner stehen** — dann ist die Meldung wahr. Nach der Behebung
  nimmt es der nächste erfolgreiche `make update` weg, oder von Hand: `scripts/wartung.sh aus`
  (wartet auf die API) bzw. `scripts/wartung.sh aus --sofort`.
* Für eine Wartung ohne Update lässt es sich genauso von Hand setzen: `scripts/wartung.sh an`.

## Backup ✅

Sicherung und Wiederherstellung haben ein eigenes Kapitel:
**[Kapitel 14](14-sicherung.md)** — dort steht auch, wie die Ablage auf ein
NFS umzieht.

### Von Hand, ohne Oberfläche

Zwei Dinge sind zu sichern:

**Datenbank** — Nutzer, Gruppen, Workspaces, Zuweisungen, Audit-Log.

```bash
docker compose exec -T ota-db pg_dump -U ota ota | zstd > backup-$(date +%F).sql.zst
```

**Profile** — die eigentliche Arbeit der Nutzer, unter `/srv/ota/profiles/`.

```bash
tar --zstd -cf profiles-$(date +%F).tar.zst \
    --exclude='.cache' --exclude='core.*' --exclude='*.sock' \
    --exclude='*/Cache*' /srv/ota/profiles/
```

Caches auszuschließen spart erheblich Platz und Zeit — sie sind jederzeit neu erzeugbar.

Vorgesehene Aufbewahrung: sieben tägliche, vier wöchentliche Stände.

> **Ein Backup, dessen Wiederherstellung nie getestet wurde, ist kein Backup.**
> Die Wiederherstellung gehört mindestens einmal vollständig durchgespielt und dokumentiert. Sie ist
> Abnahmekriterium für M7.

Nicht gesichert werden müssen die Golden Images — sie sind aus dem Blueprint reproduzierbar. Ihre
**Definitionen** stecken in der Datenbank und sind damit vom DB-Backup erfasst.

## Speicherplatz

Profile wachsen. Vorgesehen ist eine Quote je Nutzer (Vorgabe 20 GB) mit Warnung ab 80 % und
Ablehnung neuer Sessions bei 100 % — mit einer verständlichen Meldung, nicht mit einem Fehler.

Alte Golden-Image-Versionen werden automatisch aufgeräumt (Vorgabe: die letzten drei behalten).

## Was einen Session-Container einsperrt ✅

Jeder Container, der nicht einem Administrator gehört, läuft mit:

| | |
|---|---|
| `no-new-privileges:true` | verhindert **jede** Rechteerhöhung, auch die über setuid. `sudo` läuft damit gar nicht erst an |
| `cap_drop: ALL` | keine einzige Linux-Fähigkeit. Insbesondere kein `SYS_ADMIN` |
| seccomp | der Standardfilter von Docker; er sperrt rund 40 Systemaufrufe, die ein Anwendungscontainer nicht braucht |
| `pids_limit: 4096` | eine Fork-Bombe legt den eigenen Container lahm, nicht den Host |
| `mem_limit`, `nano_cpus` | je Nutzer und Workspace einstellbar ([Kapitel 6](06-ressourcen-und-zuteilung.md)) |
| eigenes Netz | Ein `internal`-Netz **je Sitzung**, dessen einziger Ausgang der Router ist. Weder die Datenbank noch der Agent noch die Nachbarsitzung liegen darin ([Kapitel 23](23-netz.md)) |
| `shm_size: 1g` | grosszügig, weil Browser und Electron-Anwendungen sonst unvermittelt abstürzen |

Für Administratoren fallen die ersten beiden Zeilen weg — sonst liefe `sudo` nicht
([Kapitel 8](08-nutzer-und-gruppen.md)).

### Kein `SYS_ADMIN`, und was das kostet

Diese Fähigkeit stand bis zum 2026-08-27 für jeden Arbeitsplatz im Code, ohne Begründung. Sie
erlaubt Einhängungen und eigene Namespaces und ist damit praktisch gleichbedeutend mit Root auf dem
Host. Sie neben `no-new-privileges` zu setzen und gleichzeitig zu behaupten, ein
Nicht-Administrator komme nicht an Root, war ein Widerspruch. Sie ist weg.

Zwei Dinge verhalten sich seitdem anders — beide sind geprüft und beide sind der bessere Tausch:

**Firefox schreibt „CanCreateUserNamespace() clone() failure: EPERM" ins Protokoll** und startet
normal. Der Standard-seccomp-Filter von Docker lässt eigene User-Namespaces nur mit `SYS_ADMIN` zu,
und ohne sie fällt Firefox auf eine schwächere interne Sandbox zurück. Das ist zu verkraften: Diese
Sandbox schützt vor einer bösartigen Webseite, und die landet im schlimmsten Fall in genau dem
Container, in dem der Nutzer ohnehin ein Terminal hat. `SYS_ADMIN` dagegen ist ein Weg **aus** dem
Container heraus.

**AppImages hängen sich nicht mehr selbst per FUSE ein.** Deshalb legt das AppImage-Rezept jetzt
einen Starter mit `APPIMAGE_EXTRACT_AND_RUN=1` an: Das AppImage entpackt sich und startet daraus.
Kostet einen Moment beim Start und sonst nichts — und spart `libfuse2` im Image.

## Überwachung ✅

### Live-Auslastung: Betrieb → Arbeitsplätze ✅

Oben stehen zwei Balken für den **Host**: belegte Kerne mit Last und belegter Arbeitsspeicher. In
der Tabelle zeigt die Spalte **Live** je laufendem Arbeitsplatz:

| | |
|---|---|
| **CPU** | genutzte Kerne. Der Balken reicht bis zur Obergrenze, der Strich darin sind die zugeteilten Kerne, also das Gewicht ([Kapitel 5](05-workspaces-verwalten.md#ressourcen)) |
| **RAM** | belegter Speicher ohne Seitencache, gegen die Grenze des Containers |
| **Gebremst in X % der Zeit** | erscheint rot, wenn die CPU-Grenze den Container anhält. Das sieht man als Ruckeln, auch wenn der Host frei ist. Abhilfe: mehr Kerne zuteilen |
| **↓ ↑** und **Prozesse** | Netz in Byte pro Sekunde und Zahl der Prozesse |

Die Werte kommen alle 3 Sekunden, solange der Reiter offen und das Browserfenster sichtbar ist.
Gespeichert wird nichts. Unter 1050 Pixel Breite rollt die Tabelle seitwärts, die Seite selbst
nicht. Die Werte liefert `GET /api/admin/arbeitsplaetze/auslastung` (Recht `sessions.view_all`).

### Im Arbeitsplatz: LXCFS und `ota-top` ✅

`free`, `htop` und `uptime` lesen ihre Summen aus `/proc`, und das gehört dem Kernel des Hosts.
Ohne Weiteres zeigten sie in jedem Arbeitsplatz den Speicher und die Kerne des Servers.
**LXCFS** stellt diese Dateien je Container passend zu seiner cgroup bereit, OTA legt sie über die
echten: `/proc/meminfo`, `cpuinfo`, `stat`, `loadavg`, `uptime`, `diskstats`, `swaps` und
`/sys/devices/system/cpu/online`.

- **Einrichtung:** `make up` / `make update` installieren das Paket `lxcfs` und starten es mit
  `--enable-cfs --enable-loadavg --enable-pidfd` (`scripts/lxcfs-einrichten.sh`, Prüfung mit
  `--pruefen`). Ohne apt oder ohne Netz läuft alles weiter wie bisher, nur ohne LXCFS.
- **Neue Arbeitsplätze** bekommen die Dateien als Einhängepunkte von Docker.
- **Bestehende Root-Arbeitsplätze** bekommen sie beim nächsten Fortsetzen, auch beim Starten
  durch die Verwaltung. Einem bestehenden Container kann Docker keinen Einhängepunkt geben;
  der Agent hängt sie deshalb nach jedem Start in den laufenden Container (`open_tree` und
  `move_mount` über einen kurzlebigen privilegierten Helfer, `agent/otaagent/lxcfs.py`).
  Laufende Arbeitsplätze bleiben unberührt, bis sie neu starten.
- **Was stimmt:** Speicher, Swap, Load, Uptime, Zahl der Kerne (die Obergrenze, also Kerne ×
  `OTA_CPU_BURST`, höchstens die des Hosts). **Was nicht:** die CPU-Auslastung in `/proc/stat`,
  also die Balken in `top` und `htop`. LXCFS kann sie unter cgroup v2 nicht berechnen (gemessen
  mit LXCFS 6.0.4). Dafür liegt **`ota-top`** in jedem Arbeitsplatz unter `/usr/local/bin`
  (bei jedem Start frisch): CPU gegen Obergrenze und Zuteilung, Speicher, Drosselung, OOM,
  Wartezeiten (PSI) und die größten Prozesse, alles aus der cgroup des Arbeitsplatzes. `nproc`
  zeigt weiter die Kerne des Hosts; es fragt den Kernel direkt.
- **LXCFS nicht neu starten**, solange Arbeitsplätze laufen: Ein neues LXCFS ist ein neues
  Dateisystem, die eingehängten Dateien in laufenden Containern liefern dann nur Fehler, bis der
  Arbeitsplatz neu startet. Das Skript startet es deshalb nie neu, wenn es benutzt wird; geänderte
  Optionen gelten dann ab dem nächsten Neustart des Hosts. Debians Paket-Updates laden es ohne
  Aushängen neu (SIGUSR1).
- **Abschalten:** `OTA_LXCFS=aus` in `deploy/.env` (dann auch keine Einrichtung), oder ohne
  Neustart die Datei `/srv/ota/runtime/lxcfs-aus`. Beides gilt für neu angelegte und
  fortgesetzte Arbeitsplätze.
- **Test:** `scripts/test-lxcfs.sh` (auch in `make test`): normaler Arbeitsplatz, ein
  Root-Arbeitsplatz ohne LXCFS angelegt und dann fortgesetzt, ein neuer Root-Arbeitsplatz.

### `GET /healthz`

Beantwortet **eine** Frage: Kann die Anwendung gerade arbeiten? Ohne Anmeldung, damit ein
Lastverteiler oder ein Docker-Healthcheck sie stellen kann.

```json
{"status": "ok", "db": "ok", "agent": "ok"}
```

Fehlt die **Datenbank**, kommt `503` — ohne sie geht nichts. Fehlt der **Agent**, bleibt es bei
`200`: Anmelden und Nachsehen funktioniert weiter, nur starten lässt sich nichts. Das im Ergebnis zu
zeigen und trotzdem nicht als tot zu melden, ist der Unterschied zwischen einer Alarmierung und
einem Fehlalarm.

> Bis zum 2026-08-27 gab dieser Endpunkt fest `{"status":"ok"}` zurück, ohne irgendetwas zu prüfen.
> Ein Health-Check, der immer „ok" sagt, ist keiner.

### `GET /metrics`

Prometheus-Textformat. **Nicht offen** — zwei Wege herein:

| Weg | Wofür |
|---|---|
| `Authorization: Bearer <OTA_METRICS_TOKEN>` | ein Sammler. Das Merkmal steht in `deploy/.env`; ist es leer, gibt es diesen Weg nicht |
| angemeldet als Administrator (oder mit *Einstellungen ändern*) | ein Mensch, der einmal nachsieht |

Die Zahlen verraten für sich genommen wenig — aber sie verraten, wie viele Menschen hier arbeiten
und wann. Das gehört nicht ins offene Netz.

```
ota_sessions{status="running"}          Sessions je Zustand
ota_users, ota_users_active,
ota_users_totp                          Konten, davon anmeldefähig, davon mit zweitem Faktor
ota_templates, ota_templates_enabled    Workspaces
ota_registries                          eingetragene Kataloge
ota_builds{status="…"}                  Image-Builds je Zustand
ota_host_memory_bytes,
ota_host_memory_available_bytes,
ota_host_disk_free_bytes, ota_host_cores
ota_agent_up                            1 oder 0
```

Der Zustand des Hosts wird 15 Sekunden gepuffert. Ohne das wäre der Agent damit beschäftigt,
mehreren Sammlern immer wieder dasselbe zu antworten.

Beispiel für eine Alarmregel:

```yaml
- alert: OTAAgentWeg
  expr: ota_agent_up == 0
  for: 2m
- alert: OTAPlatteKnapp
  expr: ota_host_disk_free_bytes < 10e9
  for: 10m
- alert: OTABuildHaengt
  expr: ota_builds{status="building"} > 0
  for: 45m
```

Beobachtenswert:

| Wert | Warum |
|---|---|
| Freier Arbeitsspeicher | Der knappste Posten. Unter 15 % wird es eng |
| Freier Plattenplatz | Ein volles Dateisystem bringt laufende Arbeitsplätze zum Stehen |
| Fehlgeschlagene Builds | Meist ein Paketname, den das Image nicht kennt |
| `ota_agent_up` | Ohne Agent startet nichts, und die Oberfläche sagt es erst beim Versuch |

## Platz: Kontingent und Untergrenze ✅

Unter **Verwaltung → Einstellungen → Dateien und Platz → Platz** stehen zwei Zahlen:

| | Standard | Wirkung |
|---|---|---|
| **Kontingent je Zuhause** | 20 GB | Wer darüber liegt, startet **keine neue Session** mehr |
| **Untergrenze freier Plattenplatz** | 5 GB | Fällt der Host darunter, startet **niemand** mehr eine Session |

**0 schaltet die jeweilige Grenze ab.**

Beides wirkt **beim Start einer Session, nicht beim Schreiben einer Datei**. Es ist kein
Dateisystem-Kontingent: Wer schon drin sitzt, kann weiter schreiben, und eine laufende Session wird
nicht abgeschnitten. Der Zweck ist eine verständliche Ablehnung statt eines Containers, der
irgendwann mitten in der Arbeit beim Schreiben stehenbleibt.

Gemessen wird mit `du` über das Profilverzeichnis, gezählt werden **belegte Blöcke** — die Frage
lautet ja, wie viel Platz auf der Platte weg ist. Der Wert wird im Agent **zehn Minuten** gepuffert;
ein Profil wächst zwischen zwei Starts nicht um Gigabytes. Wer in der Nutzerverwaltung nachsieht,
löst eine frische Messung aus.

**Ab 80 % steht ein Hinweis auf dem Dashboard**, ab 100 % steht dort, dass nichts mehr startet.
Der Wert wird nachgeladen und ist nicht Teil des ersten Seitenaufbaus — sonst wartete jeder beim
Anmelden auf eine Messung.

Die Meldung beim Start nennt Zahl und Ausweg:

> Dein Zuhause belegt 21,4 GB und damit die gesamten 20 GB, die dir zustehen. Räume auf —
> Downloads, Caches, alte Container-Abbilder — oder bitte deinen Administrator um mehr Platz.

In der **Nutzerverwaltung** steht der Verbrauch je Konto — dort frisch gemessen, weil jemand
ausdrücklich nachsieht.

**Gezählt wird der ganze Ordner des Kontos**, `/srv/ota/profiles/<kennung>/`: das gemeinsame
Zuhause `user/` und das eigene Zuhause jeder Vorlage und jedes Root-Arbeitsplatzes, auch von
gelöschten Arbeitsplätzen (das Zuhause bleibt beim Löschen immer). Im Container sieht der Nutzer
nur eines davon. Wer wissen will, wo der Platz liegt:

```bash
du -sh /srv/ota/profiles/<kennung>/* | sort -h
```

### Speicherabbilder räumt OTA selbst ✅

`dockerd` läuft mit `LimitCORE=infinity`, jeder Container erbte das, und der Wirt schreibt mit
`core_pattern = core` ein Abbild jedes abgestürzten Programms als `core.<pid>` ins aktuelle
Verzeichnis — fast immer das Zuhause. Gemessen am 2026-10-20: 24 Abbilder von
Firefox-Unterprozessen in einem Zuhause, die beim Anhalten jeder Sitzung sterben; auf einer
Anlage ein einzelnes von 4,3 GB. Niemand hat sie angelegt, und sie sperrten den Nutzer aus.

Seither:

- **Neue Container** starten mit `ulimit -c 0` — es entstehen keine Abbilder mehr. Ein bestehender
  Root-Arbeitsplatz behält seinen Container und damit die alte Grenze; ihn räumt der zweite Punkt.
- **Vor jeder Messung** (also vor jedem Start) entfernt der Agent die Abbilder im Ordner des
  Kontos, und **einmal am Tag** in allen Zuhausen. Das Protokoll der API nennt Anzahl und Größe.
- Gelöscht wird **nur, was nachweislich ein Abbild ist**: Name `core` oder `core.<Zahl>`, eine
  gewöhnliche Datei (kein Verweis), älter als fünf Minuten und im Kopf eine ELF-Datei vom Typ
  `ET_CORE`. Eine Datei des Nutzers, die zufällig `core` heisst, bleibt liegen.

Wer ein Abbild zur Fehlersuche braucht, holt es sich innerhalb der fünf Minuten oder schaltet es im
Root-Arbeitsplatz mit `ulimit -c unlimited` für diese Shell an — der tägliche Lauf räumt es danach
trotzdem.

## Softwaremonitoring ✅

Unter **Verwaltung → Softwaremonitoring** steht, welche Anwendung in welchem Arbeitsplatz welches
Nutzers installiert ist. Ziel ist, Wildwuchs zu bemerken, nicht ihn zu verhindern: Installiert
werden kann weiter, was die Rechte des Arbeitsplatzes erlauben.

**Einmal je Stunde** liest OTA jeden **laufenden** Arbeitsplatz, auf Knopfdruck auch sofort
(**Jetzt erfassen**). Erfasst werden Anwendungen, keine Versionen:

| Herkunft | Was |
|---|---|
| apt | Von Hand installierte Debian-Pakete, wie `apt-mark showmanual`. Was apt als automatisch mitinstalliert vermerkt hat, fällt weg. Ein per `dpkg -i` eingespieltes `.deb` zählt mit |
| Startmenü | Programme mit Starteintrag (`*.desktop`), systemweit und im Zuhause, etwa AppImages. Versteckte Einträge (`NoDisplay`) zählen nicht |
| Flatpak, Snap | Erkannt an den Starteinträgen, die beide anlegen |

Massgeblich ist nur der Name: Das Paket `gimp` und der Starteintrag `gimp.desktop` sind dieselbe
Anwendung.

**Gelesen, nicht ausgeführt.** Der Agent holt die Statusdateien von dpkg und apt über die
Docker-Schnittstelle (wie `docker cp`) und liest das Zuhause direkt auf dem Wirt. Im Container
läuft dafür kein Befehl. Ein `apt-mark` aufzurufen hiesse, einem Programm zu glauben, das in einem
Root-Arbeitsplatz der Nutzer selbst austauschen kann.

### Whitelist und Meldungen

- **Eine Whitelist für alle Arbeitsplätze.** Auch was das Image mitbringt, muss darauf stehen.
- **Aus dem aktuellen Stand befüllen** nimmt alles auf, was gerade irgendwo installiert ist.
  Das ist der Startpunkt. Ein Arbeitsplatz-Image bringt schnell einige hundert Pakete mit.
- Was nicht darauf steht, erscheint unter **Nicht auf der Whitelist**, mit Nutzer, Vorlage und
  Zeitpunkt. Administratoren sehen es zusätzlich auf ihrem **Dashboard**.
- Nach Rücksprache mit dem Nutzer gibt es zwei Wege:
  - **In die Whitelist** übernehmen.
  - Der Nutzer deinstalliert die Anwendung. Bei der nächsten Erfassung fehlt sie dann, und
    die Meldung verschwindet von selbst.
- Ein angehaltener Root-Arbeitsplatz wird nicht gelesen und behält seinen letzten Stand. Ein
  beendeter Arbeitsplatz verliert ihn, weil es seinen Container nicht mehr gibt.

Sehen darf das Softwaremonitoring, wer alle Sitzungen sehen darf. Die Whitelist ändert, wer die
Einstellungen ändert. Jede Änderung steht im Protokoll: `software.freigegeben`,
`software.entzogen` und `software.whitelist_befuellt`.

## Rückfall auf Kasm

Solange Kasm parallel installiert ist, ist der Rückweg kurz:

```bash
cd /opt/openterminalapps/deploy && docker compose down
sudo /opt/kasm/bin/start
```

Der Rollback-Plan gehört schriftlich festgehalten und **einmal geprobt**, bevor OTA auf Port 443
umzieht.
