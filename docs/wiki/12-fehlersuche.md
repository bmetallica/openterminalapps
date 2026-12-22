# 12 · Fehlersuche

Die hier dokumentierten Fälle sind beim Aufbau tatsächlich aufgetreten. Sie haben gemeinsam, dass sie
**lautlos** scheitern — nichts stürzt ab, es funktioniert nur nicht.

## Docker ist auf dem Wirt langsam

Dauern `make update`, das Starten von Arbeitsplätzen oder schon `docker ps` Sekunden bis Minuten, findet
`sudo scripts/docker-diagnose.sh` die üblichen Ursachen. Das Skript ändert nichts, es misst nur:

- Antwortzeiten von Docker.
- Last, Speicher und Swap, dazu PSI (wie lange Prozesse auf CPU, Platte und Speicher warten).
- Platte: Füllstand, Inodes und ein kurzer Schreibtest, auch mit kleinen synchronen Schreibvorgängen,
  wie Docker sie für seine Metadaten macht. Getestet wird das Docker-Verzeichnis und, wenn es auf
  einer anderen Platte liegt, `/var/lib/containerd`: Mit dem Speichertreiber `overlayfs` (containerd)
  liegen Images und Container-Schichten dort, nicht unter `DockerRootDir`. Dazu jede eigene Platte,
  auf die Daten von OTA umgezogen sind ([Kapitel 40](40-datenorte.md)).
- OTA selbst: eine Abfrage an die Datenbank, der Katalog der Registry, die Startseite und die
  Anmeldung, dazu `pg_test_fsync` im Datenverzeichnis der Datenbank (gesund auf SSD: über 1000/s).
- Wie viele Container, Netze, Images und wie viel Build-Cache es gibt; große Protokolle.
- dockerd und containerd: CPU, Speicher und die Fehler im Protokoll der letzten Stunde.
- Regeln in iptables und nft, Netz-Namensräume, conntrack.
- Sysbox, Kernel-Meldungen zu Plattenfehlern und hängenden Aufgaben, Steal-Zeit in einer VM.

Am Ende stehen Hinweise auf das, was auffällt. Der häufigste Befund in VMs: zu wenige synchrone
Schreibvorgänge je Sekunde (unter 100). Dann wartet jeder Container-Start, jede Image-Schicht und
jede Datenbank in einem Volume auf die Platte. Abhilfe schafft nur schnellerer Speicher im Hypervisor
(SSD statt HDD oder Netzspeicher, passender Cache-Modus des virtuellen Laufwerks). btrfs unter dem
Docker-Verzeichnis verstärkt das, weil btrfs bei vielen `fsync` deutlich langsamer ist als ext4 oder
xfs. Datenbanken und Docker-Daten von OTA lassen sich im laufenden Betrieb auf eine SSD umziehen
([Kapitel 40](40-datenorte.md)). Der Bericht liegt unter `/tmp/docker-diagnose-<Zeit>.txt`.

Ist die Platte am Limit, zeigt `sudo scripts/platten-last.sh [Pfad] [Sekunden]`, wer sie belastet:
Lesen und Schreiben je Container und je Prozess, die Auslastung der Platte, wer auf sie wartet, und
bei btrfs Quotas, Snapshots, Balance und Scrub. Ohne Angabe misst es `/storage` 30 Sekunden lang.

Erreicht ein Arbeitsplatz OTA, die KI oder das Netz nicht mehr, prüft
`sudo scripts/platz-diagnose.sh ota-s-<Sitzung> [host:port …]` beide Seiten. Von aussen: ob der
Container an seinem Sitzungsnetz hängt, der Router darin, und Adressen und Routen im Platz. Von
innen: Routen, DNS, den Weg zu Router, Proxy und KI (aus den Einstellungen von Continue und
opencode), beim Root-Arbeitsplatz die Netze des Docker darin und ob eines eine benötigte Adresse
überdeckt, dazu Paketfilter, Prozess- und Speichergrenzen. Das Skript läuft auch direkt im
Arbeitsplatz (`bash platz-diagnose.sh`). Der Bericht liegt unter `/tmp/platz-diagnose-<Name>-<Zeit>.txt`.

## „Läuft ota-agent?“ oder „antwortet nicht rechtzeitig“, obwohl der Agent läuft

*2026-11-05.* Der Agent war gesund, aber Docker brauchte für einfache Abfragen über eine Minute,
und Starts scheiterten. Die Ursache war **Betrieb → Arbeitsplätze**: Die Seite lädt alle 15
Sekunden neu und ließ dabei für jeden Root-Arbeitsplatz den belegten Platz messen. Jede Messung
lässt Docker die Schicht des Containers durchgehen und `du` über seine Docker-Daten laufen, bei
großen Plätzen über eine Million Dateien. Zwei Dutzend solcher Messungen stauten sich.

Seitdem gibt der Agent den letzten Messwert zurück und misst je Platz höchstens einmal in der Stunde
neu (`OTA_PLATZ_MESSEN_MINUTEN`), im Hintergrund und einen Platz nach dem anderen. Direkt nach einem Neustart des Agents steht deshalb
kurz 0 da. Der Start eines Arbeitsplatzes darf außerdem 300 s statt 60 s dauern. Läuft die Antwort
trotzdem ab, heißt die Meldung jetzt „antwortet nicht rechtzeitig — Docker ist gerade überlastet“,
nicht mehr „nicht erreichbar“. Dann zeigt `sudo scripts/docker-diagnose.sh`, warum Docker langsam
ist, und `sudo scripts/platten-last.sh`, wer die Platte belastet.

*2026-11-20, noch einmal.* Nach einem Neustart des Agents (etwa beim Umzug von `/srv/ota`)
scheiterte ein neuer Root-Arbeitsplatz achtmal hintereinander. Im Protokoll des Agents stand
`ReadTimeout … read timeout=60` in `_docker_volume`, und der Platz stand nicht unter **Betrieb**,
weil er nie einen Container bekam. Der Agent misst nach einem Neustart alle Root-Plätze nach, und
jede Messung ließ `docker system df` über **alle** Volumes des Wirts neu rechnen. Solange das
läuft, sperrt Docker die Volumes, und der Start wartete dahinter.

Seitdem rechnet `df` höchstens einmal je Messzeitraum (`OTA_PLATZ_MESSEN_MINUTEN`, Vorgabe 60) für
alle Plätze zusammen, und Start und Fortsetzen warten bis zu 240 s auf Docker statt 60 s
(`OTA_DOCKER_START_TIMEOUT`).

## „Diese Sitzung läuft nicht mehr", obwohl sie gerade gestartet wurde

Diese Seite kommt vom Schutzwall aus `deploy/traefik/dynamic/session-guard.yml`. Er antwortet, wenn
für einen `/s/…`-Pfad **kein** Session-Router passt.

Das passierte früher direkt nach dem Start: Traefiks Docker-Anbindung bemerkt einen neuen Container
erst beim nächsten Durchlauf, die Oberfläche öffnete den Stream aber sofort. In der Lücke dazwischen
gab es keine Route.

**Behoben:** Die API meldet eine Session erst als `running`, wenn Traefik ihre Route kennt
(`_wait_for_route()` in `api/ota/routers/sessions.py`), und der Agent wartet zusätzlich, bis
KasmVNC im Container Verbindungen annimmt. Bleibt die Route aus, steht die Session auf `starting`
statt auf `running` — das Dashboard versucht es dann weiter, statt eine Sackgasse zu zeigen.

Kommt die Seite trotzdem, ist die Session wirklich weg: beendet, aufgeräumt oder der Container
gestorben. Ein Blick in **Betrieb → Sessions** zeigt, was gilt.

## Sessions scheitern sprunghaft — und jedes Mal woanders

Das hier war der unangenehmste Fall bisher, weil er nie zweimal gleich aussah. Die Symptome, alle
vom selben Grund:

- `Startskript in ota-s-… endete mit 137` — das ist SIGKILL
- ein Einmal-Skript, das nichts zurückgibt, und OTA bucht es folgerichtig als „nicht gelaufen"
- `KasmVNC in ota-s-… war nach 40s noch nicht bereit`
- drei 409er direkt danach: `container … is not running`
- in der Oberfläche: „Der Arbeitsplatz läuft gerade nicht", obwohl er gerade gestartet wurde

Gemeinsam war nur, dass es **unter Last** häufiger passierte und bei einem ruhigen Rechner kaum.
Genau das führt in die Irre: Es sieht nach Speichermangel aus. War es nicht — der Container
benutzte 231 MB von 3 GB, und nichts wurde vom Kernel wegen Speichers getötet.

**Die Ursache** lag zwei Ebenen weiter oben. Die API legte die Session-Zeile mit `flush` an, nicht
mit `commit`. Ein `flush` schreibt nur *innerhalb* der eigenen Transaktion; für jede andere
Verbindung gab es die Session bis zum abschließenden `commit` nicht — und der kam erst, wenn der
Container vollständig stand: Skeleton kopiert, Einmal-Skripte gelaufen, Startskript durch, KasmVNC
bereit. Unter Last dauert das über eine Minute.

In genau diesem Fenster läuft der **Aufräumer** (`_reap_once` in `api/ota/main.py`, minütlich). Er
sieht einen Container mit OTA-Kennzeichnung, findet in der Datenbank keine Session dazu — und
entfernt ihn. Mitten im Start. Je länger der Start dauerte, desto wahrscheinlicher der Treffer.

**Behoben** an beiden Enden:

1. Die Session-Zeile wird **committet, bevor der Container entsteht**. Ab da ist sie für jede
   Verbindung da.
2. Der Aufräumer vergleicht zusätzlich die **Session-Kennung** aus dem Container-Label, nicht nur
   die `container_id` — die steht während des Starts noch nicht in der Zeile.

Geprüft wird die Ursache und nicht das Symptom: `scripts/test-authz.sh` startet eine Session im
Hintergrund und sieht währenddessen mit einer **zweiten** Verbindung in der Datenbank nach, ob die
Zeile da ist.

> **Die Lehre daraus**, falls etwas Ähnliches auftaucht: Wenn Fehler sprunghaft sind und unter Last
> häufiger, ist die Versuchung groß, an Zeitgrenzen zu drehen. Das hätte hier das Fenster nur
> verschoben. Die Frage, die weiterhalf, war nicht „warum ist es zu langsam", sondern „wer bringt
> den Prozess um".

## Der Stream bricht nach Minuten ab, obwohl die Grenze bei Stunden steht

Zwei Ursachen, die zusammen genau das Bild ergaben: Man sieht einem Build zu oder liest ein langes
Dokument, fasst dabei weder Maus noch Tastatur an — und irgendwann ist das Bild weg und kommt nicht
wieder. In **Betrieb → Sessions** steht die Session weiter auf `running`.

**Erstens: Der Client hatte seine eigene Uhr.** KasmVNC trennt von sich aus nach 20 Minuten *ohne
Eingabe*; gezählt werden nur Maus und Tastatur, nicht der Bildinhalt. Zusehen zählt dort als
Nichtstun. Weil `reconnect` im Client aus ist, blieb es danach schwarz.

```js
// aus dem Client, /usr/share/kasmvnc/www/assets/ui-*.js
const s = (Date.now() - rfb.lastActiveAt) / 1000
let l = 1200                                     // 20 Minuten, wenn nichts gesetzt ist
if (Number.isFinite(parseFloat(rfb.idleDisconnect))) l = parseFloat(rfb.idleDisconnect) * 60
if (s > l) window.location.replace("disconnect…")
```

**Behoben:** Über die Laufzeit einer Session entscheidet OTA, nicht der Client. Der Viewer stellt
die Uhr beim Verbinden auf ein Jahr (`set_idle_timeout` in
`web/src/screens/SessionViewer.tsx`), und die Stream-Adresse hebt sie zusätzlich auf 60 Minuten
(`STREAM_ARGS` in `api/ota/routers/sessions.py`). Solange ein Fenster offen ist, kommt alle 30
Sekunden ein Herzschlag; erst wenn der ausbleibt, greift `idle_minutes` der Vorlage.

Eine Falle dabei: `idle_disconnect` ist im Client ein Auswahlfeld mit genau vier Werten
(10, 20, 30, 60). Ein anderer Wert in der Adresse wird nicht übernommen, sondern fällt auf den
**ersten** Eintrag zurück — aus einem gut gemeinten `525600` wurden gemessene 10 Minuten. Eine `0`
ist noch schlimmer: Die Grenze ist dann null Sekunden, und die Verbindung fällt sofort. Deshalb der
Umweg über die Nachricht an den laufenden Client, die am Auswahlfeld vorbeigeht.

**Zweitens: Ein Abbruch heilte nicht.** Riss die Verbindung aus einem Grund ab, den OTA nicht kennt
— ein Zwischenstück im Netz, das eine schweigende Verbindung abräumt, ein Rechner, der schlafen geht
—, blieb KasmVNCs eigener Abbruchbildschirm im iframe stehen. Der ist ausgeblendet; im Fenster sah
man nur ein eingefrorenes Bild.

**Behoben:** Der Viewer beobachtet die Verbindung von aussen. Solange sie steht, trägt das
Wurzelelement im iframe die Klasse `noVNC_connected`; ihr Verschwinden ist das Signal. Danach lädt
er den Stream neu, mit wachsendem Abstand und höchstens acht Mal, und zeigt währenddessen ein
Banner mit einem Knopf für „sofort versuchen". Ist die Session inzwischen wirklich beendet, sagt er
das, statt weiter zu versuchen.

Gemessen: Abbruch erkannt nach 5 Sekunden, wieder verbunden im zweiten Versuch, Banner von selbst
weg. Geprüft wird der ganze Weg in `tests/e2e.mjs` (Abschnitt Session-Viewer).

## Eine Anwendung lässt sich nicht mehr starten und der Tab bleibt tot

Stirbt das X-Display einer Anwendung im Arbeitsplatz — Absturz, `Xvnc` weg —, führte OTA sie
weiterhin als `running`. Der Startknopf tat dann scheinbar nichts: Der Aufruf sah den Eintrag, hielt
alles für in Ordnung und kehrte sofort zurück. Damit war die Anwendung für immer tot.

**Behoben:** Der Start sieht beim Agent nach, ob es das Display wirklich noch gibt
(`_display_lebt()` in `api/ota/routers/sessions.py`). Fehlt es, wird der Eintrag auf `stopped`
gesetzt und die Anwendung neu aufgemacht. Antwortet der Agent gar nicht, gilt das Display als
lebendig — eine Störung beim Nachsehen darf keine laufende Anwendung abräumen.

## Zwischenablage funktioniert nicht

In dieser Reihenfolge prüfen:

**1 · Läuft die Seite über HTTPS?**
`navigator.clipboard` existiert nur im Secure Context. Über `http://` ist die Zwischenablage
technisch nicht verfügbar. → [Kapitel 10](10-zertifikate-und-https.md)

**2 · Erlaubt das iframe es?**
Der Session-Viewer bettet den Stream ein. Ohne `allow="clipboard-read; clipboard-write"` blockiert die
Permissions-Policy den Zugriff — **ohne Fehlermeldung**. Das ist die häufigste Ursache in
Eigenbauten.

**2b · Hat der Client die Zwischenablage im iframe abgeschaltet?**
KasmVNC tut das von sich aus, sobald er nicht die oberste Seite ist. Im Viewer die Kontrollleiste
des Streams öffnen und nachsehen, oder in der Browser-Konsole:

```js
const d = document.querySelector('.viewer__frame').contentDocument
d.getElementById('noVNC_setting_clipboard_down').checked   // muss true sein
```

Ist der Wert `false`, fehlen die Parameter in der Stream-Adresse. Sie muss
`…&clipboard_up=1&clipboard_down=1` enthalten. Der Weg **aus der Session heraus** ist sonst tot,
und zwar völlig lautlos: kein Fehler, keine Konsolenmeldung, das Feld bleibt leer. Der Weg **in die
Session hinein** funktioniert davon unabhängig weiter — wenn also nur eine Richtung fehlt, ist das
hier die erste Vermutung.

**3 · Nimmt der Server es zurück?**
```bash
curl -sI --cacert deploy/certs/ota-ca.crt https://<host>:8443/ | grep -i permissions-policy
```
Erwartet: `clipboard-read=(self), clipboard-write=(self), …`
Fehlt der Header oder ist er restriktiv, macht er alles andere wirkungslos.

**4 · Firefox?**
Firefox stellt Webseiten `navigator.clipboard.readText()` nicht zur Verfügung. Wer nur gegen Chrome
entwickelt, merkt das erst beim ersten Firefox-Nutzer. OTA nutzt dort das `paste`-Ereignis.

**5 · Hat die Session den Fokus?**
Ohne Fokus im iframe erreichen Tastenanschläge den Stream nicht.

**6 · Ist es im Workspace erlaubt?**
Rechte → Zwischenablage. Kopieren und Einfügen sind getrennt schaltbar.

**7 · Zwischen zwei Apps im selben Arbeitsplatz?**
Jede App läuft auf einem eigenen X-Display mit eigener Zwischenablage. Dafür läuft die Brücke im
Container. Prüfen, ob sie läuft — und ob das Kopieren in den Rechten überhaupt erlaubt ist, denn
sonst startet sie bewusst nicht. → [Kapitel 4](04-zwischenablage.md)

## VS Code öffnet sich, aber der Bildschirm bleibt leer

**Symptom:** Im Arbeitsplatz startet VS Code, der Stream verbindet sich — und es kommt kein Bild.
Oder: Der Container füllt sich ohne erkennbaren Grund mit Arbeitsspeicher.

**Ursache (behoben am 2026-08-27), zwei Schichten:**

**1 · Das geerbte Startskript.** Kasm-Images für einzelne Anwendungen bringen ein
`/dockerstartup/custom_startup.sh` mit, das „ihre" Anwendung startet. `vnc_startup.sh` beaufsichtigt
dieses Skript und **startet es alle drei Sekunden neu**, sobald es sich beendet. In einem davon
abgeleiteten Arbeitsplatz-Image ist das verheerend: Das Skript rief `code` auf, VS Code ist
einzelinstanzig, die zweite Instanz reichte den Aufruf an die erste weiter und beendete sich —
worauf die Aufsicht sie erneut startete. Nach sechs Minuten: 119 leere VS-Code-Fenster, 2,5 GB
belegt, schwarzer Bildschirm.

OTA hängt in Arbeitsplatz-Containern jetzt ein Ersatzskript darüber, das nichts startet, und neu
gebaute Arbeitsplatz-Images bringen es gleich mit. Anwendungen startet der Agent auf Zuruf.

**2 · Der gespeicherte Fensterzustand.** VS Code merkt sich seine offenen Fenster und stellt sie
beim nächsten Start wieder her. Nach einem solchen Fenstersturm steht die Zahl im Profil — und der
Sturm wiederholt sich bei jedem Start, auch nachdem die Ursache behoben ist.

**Reparatur eines betroffenen Profils.** Die Reihenfolge ist wichtig: erst VS Code beenden, dann die
Datei ändern. Sonst schreibt VS Code beim Beenden seinen alten Zustand zurück.

```bash
CN=<container>   # docker ps --filter "label=ota.session_id"

docker exec -u 1000 "$CN" pkill -f /usr/share/code/code
sleep 3

docker exec -i -u 1000 "$CN" python3 - <<'EOF'
import json, pathlib
p = pathlib.Path("/home/kasm-user/.config/Code/User/globalStorage/storage.json")
d = json.loads(p.read_text())
d.setdefault("windowsState", {})["openedWindows"] = []
p.write_text(json.dumps(d))
EOF
```

Danach die Anwendung im Dashboard neu starten. Wie viele Fenster wirklich offen sind, zeigt

```bash
docker exec "$CN" bash -lc 'export HOME=/home/kasm-user XAUTHORITY=$HOME/.Xauthority
  DISPLAY=:1 wmctrl -l'
```

Genau zwei Zeilen sind richtig: `Desktop` (das Hintergrundbild) und die Anwendung.

## Zwei Arbeitsplätze lassen sich nicht gleichzeitig starten

**Meldung:** „… läuft schon und benutzt dasselbe Zuhause."

Das ist keine Störung, sondern Absicht. Alle Workspaces mit Persistenz **Pro Nutzer** teilen sich
dasselbe `/home/kasm-user`. Zwei laufende Container auf einem Zuhause haben in der Praxis zweimal
Schaden angerichtet:

- Der Startvorgang der Kasm-Images schreibt `~/.kasmpasswd` neu — der zweite Container entwertete
  damit die Zugangsdaten des ersten (siehe Abschnitt zu 401).
- VS Code legt seinen Steuerkanal als Socket im Profil ab. Der zweite Container fand ihn und
  schickte seine Fenster in den *ersten* Container.

**Was tun:** Entweder den anderen Arbeitsplatz beenden — oder dem zweiten Workspace unter
*Ressourcen → Persistentes Profil* die Einstellung **Pro Workspace** geben. Dann bekommt er sein
eigenes Zuhause und beide laufen nebeneinander. Der Preis: getrennte Einstellungen und Projekte.
Besser meist **Gemeinsame Daten**: eigene Einstellungen, aber `Desktop`, `Documents` & Co. geteilt
([Kapitel 5](05-workspaces-verwalten.md#ressourcen)).

## Alles ruckelt, obwohl der Host nicht ausgelastet ist

Gesehen am 2026-10-27: fünf Leute gleichzeitig, 24 Kerne und 100 GB RAM, die Bilder ruckelten, aber
weder Proxmox noch `htop` zeigten eine Überlastung.

**Ursache:** Bis dahin waren die Kerne eines Workspaces eine **harte Grenze** (CFS-Kontingent).
Ohne GPU kodiert Selkies H.264 in Software mit 30 Bildern pro Sekunde, Xvfb zeichnet ebenfalls in
Software, und dazu kam ein `vitest`, der allein einen Kern belegte. Damit war das Kontingent von zwei
Kernen in jedem 100-ms-Fenster aufgebraucht, und der Kernel hielt den ganzen Container bis zum
nächsten Fenster an. Der Host stand dabei halb leer.

**Seitdem:** Die Kerne sind ein Gewicht, und ein Container darf bis zum Vierfachen nutzen
([Ressourcen](05-workspaces-verwalten.md#ressourcen)). Container, die vor dem Update angelegt
wurden, behalten die alte Grenze, bis sie neu entstehen oder ihre Ressourcen geändert werden.

**Prüfen**, während es ruckelt:

```bash
docker stats --no-stream $(docker ps --filter name=ota-s- -q)
for c in $(docker ps --filter name=ota-s- -q); do
  id=$(docker inspect -f '{{.Id}}' $c)
  echo "$(docker inspect -f '{{.Name}} nano={{.HostConfig.NanoCpus}} gewicht={{.HostConfig.CpuShares}}' $c)" \
       "$(grep -E 'nr_throttled|throttled_usec' /sys/fs/cgroup/system.slice/docker-$id.scope/cpu.stat | tr '\n' ' ')"
done
```

Wächst `nr_throttled` zwischen zwei Aufrufen deutlich, bremst die Grenze. Ist der Host dagegen
wirklich voll, hilft nur mehr Hardware oder weniger Last.

## Ein Arbeitsplatz startet langsam

Wo die Zeit bleibt, steht im Protokoll des Agents, je Start eine Zeile mit allen Schritten:

```bash
docker logs ota-agent 2>&1 | grep -E "(Start|Fortsetzen) ota-s-" | tail -20
```

Was die Schritte bedeuten und was hilft:
[Root-Arbeitsplatz → Startzeit](25-root-arbeitsplatz.md#startzeit). Auf einem ruhigen Host braucht
ein Start etwa 3 s, ein Fortsetzen etwa 2,5 s. Fehlt die Zeit in der Zeile, lag sie vor dem Agent:
in der Prüfung des Zuhauses (`du` über das Profil, zwischengespeichert) oder beim Warten auf die
Route in Traefik.

Bis zum 2026-10-27 verlor der Agent jede Info-Zeile, weil sein Protokoll nie eingerichtet war; auch
die API verlor ihre nach dem Start an Alembic. Ältere Protokolle enthalten deshalb nur Warnungen.

## Ein Root-Arbeitsplatz steht auf „läuft", aber nichts geht

**Zeichen:** Unter *Betrieb* steht „Läuft", beim Platz nur `…`. Anwendungen melden „Diese Sitzung
läuft nicht mehr", das Admin-Terminal verbindet nicht. `docker ps -a` kennt den Container nicht.

**Ursache bis 2026-10-27:** Fehlte ein Root-Container (von Hand oder von einem fremden Aufräumer
entfernt), brach der OTA-Aufräumer mit einem Fehler ab. Die Zeile blieb auf „läuft", und ein
neuer Start desselben Arbeitsplatzes scheiterte mit „Unerwarteter Fehler". Seitdem setzt ihn der
Aufräumer binnen einer Minute auf **angehalten**. Der nächste Start baut den Container neu, mit
derselben Kennung und demselben Zuhause. Was außerhalb des Zuhauses installiert war, ist dann
weg, ebenso die Docker-Daten, falls das Volume mit entfernt wurde.

**Wer hat ihn entfernt?**
```bash
docker logs ota-api 2>&1 | grep -iE "<erste 12 Zeichen der Container-ID>|ohne gültige Session"
docker events --since 24h --filter event=destroy --filter type=container | grep ota-s-
```

## Softwareerfassung: „Nicht lesbar: … openat" bei Root-Arbeitsplätzen

```
Nicht lesbar: kieferjo: 500 Server Error … /archive?path=%2Fvar%2Flib%2Fdpkg%2Fstatus … ("openat
```

**Ursache:** Docker liest Dateien aus einem laufenden Root-Arbeitsplatz (Sysbox) nicht per Archiv,
solange der Container seit dem Anlegen nie angehalten war. Es fehlt der Einhaengepunkt von
`/etc/ota/umgebung.sh`. `docker cp` scheitert genauso.

**Behoben am 2026-10-27:** In diesem Fall packt der Agent die Dateien mit `tar` im Container. Das
betraf auch die **Sicherung der Container-Schicht**: Gemessen wurden 7 Änderungen gemeldet und
0 Einträge gesichert, und die Sicherung meldete trotzdem Erfolg. Wer Root-Arbeitsplätze sichert,
sollte nach dem Update einmal neu sichern (Betrieb → Sicherung).

## „Die Daten konnten nicht geladen werden" nach einem Update

**Ursache (behoben am 2026-08-27):** `Base.metadata.create_all()` legt fehlende **Tabellen** an,
fehlende **Spalten** nicht. Eine neue Spalte im Modell bedeutete deshalb: Der Start meldete „Schema
bereit", und danach scheiterte jede Abfrage auf diese Tabelle mit

```
column templates.start_script does not exist
```

Für den Anwender sah das aus wie „Unerwarteter Fehler. Der Vorgang wurde abgebrochen."

**Behoben:** Beim Start werden fehlende Spalten ergänzt (`api/ota/schema_sync.py`). Was dabei
passiert, steht im Protokoll:

```bash
docker compose -f deploy/docker-compose.yml logs api | grep "Spalte ergänzt"
```

Ergänzt wird nur, **hinzugefügt** — nie gelöscht, nie umbenannt, nie ein Typ geändert. Eine Spalte,
die im Modell fehlt, kann ein vergessener Rest sein oder das Zeichen dafür, dass die Datenbank
neuer ist als der Code; im zweiten Fall wäre Löschen Datenverlust. Was sich nicht gefahrlos
ergänzen lässt — eine Spalte ohne Vorgabewert, die nicht leer sein darf — wird gemeldet und
verlangt eine Migration von Hand.

## „Es sind höchstens 6 Anwendungen gleichzeitig möglich", obwohl keine läuft

**Ursache (behoben am 2026-08-27):** Die Displaynummer wurde aus der **Position im App-Katalog**
abgeleitet. Damit galt die Grenze nicht für gleichzeitig offene Anwendungen, sondern für die Grösse
des Katalogs: Ab dem siebten Eintrag liess sich eine Anwendung nie starten. Alphabetisch traf es
meist VS Code und VSCodium.

**Behoben:** Vergeben wird das erste freie Display, gemessen an den laufenden Streams. Der Katalog
darf beliebig gross sein; gleichzeitig offen sind weiterhin höchstens sechs.

## Eine Anwendung öffnet, der Bildschirm bleibt schwarz

Zuerst das Protokoll der Anwendung im Container ansehen:

```bash
docker exec <container> cat /tmp/ota-app-<slug>.log
```

**Der häufigste Fund bei Electron- und Chromium-Anwendungen** (VS Code, VSCodium, Chrome, viele
Chat-Programme):

```
Failed to move to new namespace: ... errno = Operation not permitted
FATAL: Check failed: . : Invalid argument (22)
```

Diese Programme legen ihre Sandbox über PID-Namespaces an; im Container scheitert das. Sie brauchen
`--no-sandbox`. Die `.desktop`-Datei sagt darüber nichts — sie ist für einen normalen Desktop
geschrieben.

OTA erkennt das inzwischen beim *Im Image nachsehen*: Ein Programm, neben dem eine Datei
`chrome-sandbox` liegt, bekommt den Schalter von selbst. Steht er in einem älteren Katalogeintrag
noch nicht, genügt ein erneutes Durchsehen und Übernehmen.

## Der Desktop ist leer — kein Menü, keine Leiste

Dann fehlt `xfce4-panel` im Golden Image. Frühe Arbeitsplatz-Images hatten es bewusst entfernt, weil
Anwendungen über OTA gestartet werden; für den Desktop als Ansicht braucht es die Leiste aber.

Nachrüsten über *Software → Pakete*: `xfce4-panel` und `xfce4-whiskermenu-plugin`, bauen,
aktivieren. Laufende Sessions bekommen es beim nächsten Start.

## Eine laufende Session antwortet plötzlich mit 401

**Symptom:** Ein Arbeitsplatz läuft, das Bild stand eben noch — und auf einmal kommt für jeden
seiner Streams `401`. Neu anmelden hilft nicht. Der Container läuft weiter, `docker ps` zeigt ihn,
die Anwendungen darin arbeiten.

**Ursache (behoben am 2026-08-27):** Alle Sessions eines Nutzers teilen sich dasselbe
`/home/kasm-user` — das ist der Sinn des persistenten Profils. Der Startvorgang der Kasm-Images
schreibt aber bei *jedem* Containerstart `~/.kasmpasswd` aus `VNC_PW` neu. Startete jemand eine
zweite Session, überschrieb sie damit das Passwort der bereits laufenden ersten. Deren Traefik-Regel
schickte weiterhin die alten Zugangsdaten — KasmVNC lehnte sie ab.

Der Fehler war unauffällig, weil an der laufenden Session nichts passiert war: kein Neustart, kein
Fehler im Log, nur 401 aus dem Nichts.

**Behebung:** Das VNC-Passwort hängt jetzt am Profil und nicht mehr an der Session
(`vnc_secret()` in `api/ota/security.py`). Wer sich dasselbe Zuhause teilt, teilt sich den Zugang —
und ein Überschreiben schreibt denselben Wert.

**Prüfen, ob es wieder auftritt:**

```bash
# Zeigt der Container ein PID-File mit fremdem Hostnamen, hat ein anderer
# Container in dasselbe Profil geschrieben.
docker exec <container> bash -c 'hostname; ls /home/kasm-user/.vnc/*.pid'
```

Stimmen Hostname und PID-Datei nicht überein, sind zwei Container auf demselben Profil — das ist
normal. Kommt dann trotzdem 401, sind die Passwörter auseinandergelaufen; die betroffenen Sessions
einmal beenden und neu starten.

## Traefik erzeugt keine Route — alles gibt 404

**Ursache A: Docker-API-Version.**
Docker 29 hat alle API-Versionen unter 1.40 abgeschafft. Ältere Traefik-Versionen melden sich fest
mit 1.24. Der Docker-Provider bleibt dann **völlig stumm** — keine Route entsteht, ohne dass an der
Konfiguration etwas falsch aussieht.

```bash
docker logs ota-traefik 2>&1 | grep "too old"
# "client version 1.24 is too old. Minimum supported API version is 1.40"
```

Abhilfe: Traefik ≥ v3.7 (handelt die Version aus) und `DOCKER_API_VERSION` in `deploy/.env`.

**Ursache B: Der Container gilt als nicht gesund.**
Traefik ignoriert Container, deren Healthcheck nicht grün ist — kommentarlos.

```bash
docker logs ota-traefik 2>&1 | grep -i "filtering"
# "Filtering unhealthy or starting container: web-ota-…"
docker inspect ota-web --format '{{.State.Health.Status}}'
```

**Ursache D: Docker wurde neu gestartet, Traefik nicht.** ✅ *gefunden am 2026-10-19*
Mit `live-restore` überleben die Container einen Neustart des Docker-Dienstes. Der Dienst legt dabei
aber `/var/run/docker.sock` **neu** an, und Traefik hängt weiter am alten Socket. Ab da sieht er
keinen neuen Container mehr. Laufende Sitzungen bleiben erreichbar, jede neue bleibt auf
„starting“. Im Protokoll steht es ununterbrochen:

```bash
docker logs --since 5m ota-traefik 2>&1 | grep -c "Cannot connect to the Docker daemon"
systemctl show docker -p ActiveEnterTimestamp       # später als der Start von ota-traefik?
docker inspect ota-traefik -f '{{.State.StartedAt}}'
```

Abhilfe: `docker restart ota-traefik`. Alle Sitzungen sind danach wieder erreichbar. Der Agent
hängt am selben Socket, wird aber bei jedem `make update` neu erzeugt und ist deshalb selten
betroffen. Bei Zweifel ihn ebenso neu starten.

**Ursache C: CLI-Argumente werden ignoriert.**
Traefik liest die statische Konfiguration aus **genau einer Quelle**. Sobald eine `traefik.yml`
existiert, werden `command:`-Argumente im Compose **vollständig ignoriert** — sie werden nicht
zusammengeführt. Alles Statische gehört in die Datei.

## Container bleibt „unhealthy", obwohl der Dienst läuft

Klassiker: Der Healthcheck fragt `http://localhost/...`, aber `localhost` löst im Container zuerst
auf `::1` auf, während der Dienst nur auf IPv4 lauscht.

```bash
docker inspect <container> --format '{{range .State.Health.Log}}{{.Output}}{{end}}'
# "wget: can't connect to remote host: Connection refused"
docker exec <container> sh -c 'netstat -tln'
# tcp 0.0.0.0:80 LISTEN   ← nur IPv4
```

Abhilfe: im Healthcheck **`127.0.0.1`** statt `localhost`.

Bei Traefik selbst braucht `traefik healthcheck --ping` zusätzlich einen aktivierten `ping:`-Abschnitt
in der statischen Konfiguration — fehlt er, bleibt der Container dauerhaft unhealthy.

## Browser warnt vor dem Zertifikat

Normal, solange die lokale CA nicht importiert ist. → [Kapitel 10](10-zertifikate-und-https.md)

Bleibt die Warnung **nach** dem Import, fehlt meist der passende Name im Zertifikat:

```bash
openssl x509 -in deploy/certs/ota.crt -noout -ext subjectAltName
```

Moderne Browser ignorieren den Common Name vollständig — der aufgerufene Name muss im SAN stehen.
Wer über eine IP zugreift, braucht dort einen `IP Address:`-Eintrag, kein `DNS:`.

## Session startet nicht

**Zu wenig Speicher.** OTA prüft vor dem Start den tatsächlich freien Speicher und lehnt mit einer
Meldung ab, statt den Host in den OOM-Kill laufen zu lassen. Prüfen: `free -h` und die
Kapazitätsanzeige über der Workspace-Liste.

**Image fehlt.** Beim ersten Start eines neuen Workspace wird es gezogen. Ein 6-GB-Image braucht
seine Zeit; im Startdialog steht die Phase.

**Zu viele Sessions.** Das Limit je Nutzer steht in den Gruppen-Einstellungen.

## Kein Bild, obwohl die Session läuft

Fast immer die WebSocket-Verbindung. Steht ein zusätzlicher Reverse Proxy davor, muss er
WebSocket-Upgrades durchlassen und `X-Forwarded-Proto: https` setzen. Ohne das erscheint kein Bild.


## Session lädt, aber es kommt kein Bild

Die Seite erscheint, bleibt aber schwarz oder zeigt „Connecting…". Fast immer
der WebSocket.

**Ursache A: Der Client sucht den WebSocket an der falschen Stelle.**
Der KasmVNC-Client hängt seinen Pfad an die **Wurzel** der Seite, nicht an den
aktuellen Pfad. Ohne Gegenmaßnahme versucht er `wss://host/websockify` — das
landet bei der Weboberfläche, die für jeden Pfad die Anwendung mit HTTP 200
ausliefert. Kein Upgrade, kein Bild, und **keine Fehlermeldung im Server-Log**.

OTA gibt dem Client deshalb den vollen Pfad als URL-Parameter mit:

```
/s/<session-id>/?path=s/<session-id>/websockify
```

Erkennbar in der Browser-Konsole:
```
WebSocket connection to 'wss://…/websockify' failed:
Error during WebSocket handshake: Unexpected response code: 200
```

**Ursache B: Ein vorgelagerter Proxy reicht WebSockets nicht durch.**
Er muss Upgrade-Anfragen weiterleiten und `X-Forwarded-Proto: https` setzen.

## Alle Session-Routen verschwinden auf einmal

Symptom: `/s/<id>/` antwortet plötzlich mit der Weboberfläche statt mit dem
Stream, und im Traefik-Dashboard fehlen sämtliche Session-Router.

```bash
docker logs ota-traefik 2>&1 | grep "cannot be linked"
# "Router s-… cannot be linked automatically with multiple Services: [...]"
```

**Ursache**: Sobald ein Container mehr als einen Traefik-Dienst definiert — beim
Arbeitsplatz sind es einer je App-Display —, muss **jeder Router seinen Dienst
ausdrücklich benennen** (`traefik.http.routers.<name>.service=<name>`). Fehlt
das, verwirft Traefik **alle** Router dieses Containers, nicht nur die
mehrdeutigen.

Weil eine solche Anfrage sonst auf der Weboberfläche landet und dort mit 200
beantwortet wird, sähe das von aussen aus wie eine Session ohne Anmeldung. OTA
legt deshalb einen Schutzwall über `/s/` (`deploy/traefik/dynamic/session-guard.yml`):
Er greift nur, wenn kein Session-Router passt, verlangt trotzdem eine Anmeldung
und antwortet dann mit einer verständlichen Meldung statt mit der Anwendung.

## Eine App im Arbeitsplatz startet nicht

```bash
docker exec <session-container> ls /tmp/.X11-unix/     # welche Displays laufen
docker exec <session-container> cat /tmp/ota-display-3.log
docker exec <session-container> cat /tmp/ota-app-<slug>.log
```

Fehlt die Datei `ota-app-<slug>.log` vollständig, wurde die Anwendung nie
gestartet. Fehlt `X<n>` unter `/tmp/.X11-unix/`, kam das Display nicht hoch.

**Zwei häufige Ursachen:**

*Die Anwendung ist eine Einzelinstanz.* VS Code, Chrome und Thunderbird laufen nur
einmal je Nutzer. Ein zweiter Aufruf meldet sich bei der laufenden Instanz und
beendet sich — das Logfile bleibt leer, das Display schwarz. Prüfen mit
`docker exec <container> pgrep -a <anwendung>`. Lösung: im App-Katalog das feste
Display eintragen (Handbuch, Kapitel 7).

*Der Selbsttreffer beim Prozessabgleich.* `pgrep -f <name>` findet das eigene
Startskript, weil dessen Kommandozeile den Namen enthält — das Skript hält sich
dann selbst für die laufende Anwendung und beendet sich. OTA prüft deshalb über
die Fensterliste des Displays, nicht über Prozessnamen. Dieselbe Falle gilt für
`pkill -f`: Es bringt die eigene Shell um. Deshalb wird die
Zwischenablage-Brücke ausschliesslich über ihre PID-Datei gesteuert.

## Umlaute kommen nicht an, `/` wird zu `?`

Nur bei Arbeitsplätzen mit **Selkies**. Das Tastaturlayout im Container passt nicht zur Tastatur im
Browser: Umlaute verschwinden ohne Meldung, Zeichen auf Shift oder AltGr kommen falsch an.

```bash
grep KEYBOARD deploy/.env                            # OTA_KEYBOARD_LAYOUT=de ?
docker exec -u 1000 <ota-s-…> sh -c 'DISPLAY=:1 setxkbmap -query'   # layout: de ?
```

Fehlt die Zeile (Anlagen vor dem 2026-09-28): `git pull`, `sudo make update`, Arbeitsplatz beenden
und neu starten. Steht das Layout richtig und es geht trotzdem nicht, wurde es gesetzt, **nachdem**
Selkies gestartet war. Das passiert etwa, wenn jemand `setxkbmap` von Hand aufruft: Selkies liest
die Belegung nur beim Start. Den Arbeitsplatz neu starten. Hintergrund in
[Kapitel 20](20-selkies-versuch.md), „Das Tastaturlayout".

## Das Tastenkürzel Strg+Alt+Shift wirkt im Stream nicht

Das ist so und lässt sich nicht beheben. Der ferne Desktop beansprucht die
Tastatur für sich — sonst könnte man dort keine Tastenkombination benutzen.
Gemessen wurde: Control und Alt erreichen das eingebettete Fenster noch, Shift
und Buchstabentasten nicht mehr.

**Der Griff am rechten Rand** liegt im Elternfenster und funktioniert immer. Er
ist der eigentliche Weg zur Kontrollleiste; das Kürzel ist die Abkürzung für
alles ausserhalb des Streams.

## Golden Image ist nach dem Bau wieder verschwunden

Der Build läuft durch, meldet Erfolg — und beim ersten Sessionstart heisst es
„Image liegt nicht auf diesem Host".

**Ursache**: Läuft Kasm Workspaces auf demselben Docker-Host, räumt dessen Agent
im Modus „Aggressive" alle 30 Sekunden auf. Er löscht dabei **genau die Images,
die das Label `com.kasmweb.image=true` tragen** und nicht in seiner Datenbank
stehen. Ein von einem Kasm-Image abgeleitetes Golden Image **erbt dieses Label**
und wird deshalb als verwaiste Workspace-Version eingestuft.

```bash
docker logs kasm_agent --since 5m | grep -i prune
# "Docker image id (...): with tags (['ota/...']): is not needed."
# "Successfully pruned unneeded Docker image id (...)"
```

**Behoben.** OTAs Builder löscht das Label in jedem erzeugten Dockerfile:

```dockerfile
LABEL com.kasmweb.image="" \
      org.opencontainers.image.title="OpenTerminalApps Golden Image"
```

Images ohne dieses Label betrachtet Kasm gar nicht erst. Damit laufen OTA und
Kasm dauerhaft nebeneinander, **ohne dass an Kasm etwas umgestellt werden muss**.

Prüfen lässt sich das am gebauten Image:

```bash
docker image inspect ota/<name>:v1 \
  --format '{{index .Config.Labels "com.kasmweb.image"}}'
# leer = richtig.  "true" = das Image wird gelöscht werden.
```

OTA merkt es ausserdem selbst: 45 Sekunden nach einem erfolgreichen Build wird
nachgesehen, ob das Image noch da ist. Fehlt es, gilt der Build als
fehlgeschlagen und das Log nennt den Grund.

**Rückfallebene**, falls ein anderes System nach anderen Regeln aufräumt: Ein
Build kann fremde Aufräumdienste für seine Dauer anhalten
(`pause_foreign_cleanup`, Vorgabe `kasm_agent`). Sie werden in jedem Fall wieder
gestartet — auch wenn der Build scheitert.

## Build meldet Erfolg, das Image taucht nie in `docker images` auf

Anderes Symptom, andere Ursache: Auf einem Host mit **containerd-Image-Store** legt
der klassische Docker-Builder bei Multi-Plattform-Basisimages kein benutzbares Image
im Store ab.

```bash
docker info | grep -i snapshotter
#   driver-type: io.containerd.snapshotter.v1
```

OTA baut deshalb über `docker buildx build --load`. Wer eigene Build-Skripte schreibt,
sollte dasselbe tun — `DOCKER_BUILDKIT=0` oder das Python-SDK reichen hier nicht.

## Ein Workspace ist plötzlich bei niemandem mehr im Dashboard

**Symptom.** Der Workspace steht in der Verwaltung, ist eingeschaltet, das Image liegt da — und
trotzdem sieht ihn kein Nutzer mehr. Auch kein Fehler, nirgends.

**Ursache.** Seine Gruppenzuweisung ist leer. Bis zum 2026-08-28 reichte dafür ein
`PUT /api/templates/{id}`, das `group_ids` gar nicht erwähnte: Ein fehlendes Feld galt als leere
Liste, und wer nur eine Einstellung ändern wollte, nahm dabei allen die Zuweisung weg.

**Nachsehen.**

```bash
curl -sk -b cookies.txt https://<host>:8443/api/templates \
  | python3 -c 'import sys,json;[print(t["slug"], t["group_ids"]) for t in json.load(sys.stdin)]'
```

Steht dort `[]`, ist es das.

**Reparatur.** Im Workspace-Editor unter *Zuteilung* die Gruppe wieder setzen.

**Behoben.** `group_ids` ist jetzt `None`-fähig: nicht mitgeschickt heißt „lass stehen", eine leere
Liste heißt „niemand mehr". Eine Prüfung in `scripts/test-authz.sh` hält das fest.

## Firefox meldet „CanCreateUserNamespace() clone() failure: EPERM"

**Symptom.** Im Protokoll unter `/tmp/ota-app-firefox.log` steht diese Zeile. Firefox startet
trotzdem und funktioniert.

**Das ist kein Fehler**, sondern die Folge einer bewussten Entscheidung: Der Arbeitsplatz-Container
bekommt seit dem 2026-08-27 kein `CAP_SYS_ADMIN` mehr. Der Standard-seccomp-Filter von Docker lässt
eigene User-Namespaces nur mit dieser Fähigkeit zu, und ohne sie fällt Firefox auf eine schwächere
interne Sandbox zurück.

Der Tausch ist bewusst: Firefox' Sandbox schützt vor einer bösartigen Webseite, und die landet im
schlimmsten Fall in genau dem Container, in dem der Nutzer ohnehin ein Terminal hat. `SYS_ADMIN`
dagegen ist ein Weg **aus** dem Container heraus ([Kapitel 11](11-betrieb.md)).

## Ein AppImage startet nicht mehr

**Symptom.** Ein per Rezept eingebautes AppImage bricht ab, oft mit einer Meldung über FUSE oder
`/dev/fuse`.

**Ursache.** Dieselbe wie oben: kein `CAP_SYS_ADMIN`. Ein AppImage hängt sich beim Start
normalerweise selbst per FUSE ein, und das braucht diese Fähigkeit.

**Reparatur.** Das AppImage-Rezept legt seit dem 2026-08-27 einen Starter an, der
`APPIMAGE_EXTRACT_AND_RUN=1` setzt — das AppImage entpackt sich und startet daraus. Wer ein älteres
Rezept hat, ergänzt in seinem Skript:

```bash
cat > /usr/local/bin/<name> <<'RUN'
#!/bin/sh
export APPIMAGE_EXTRACT_AND_RUN=1
exec /opt/<name>.AppImage "$@"
RUN
chmod +x /usr/local/bin/<name>
```

Kostet einen Moment beim Start und sonst nichts.

## Das Einfrieren hängt und kommt nie zurück

**Symptom.** *Session einfrieren* läuft und läuft. Kein Fehler, keine Meldung, kein Fortschritt.
`docker ps` zeigt den Container als **Paused**.

**Ursache.** `docker commit` hält den Container für die Dauer der Aufnahme selbst an — und ein
bereits angehaltener Container lässt sich nicht ein zweites Mal anhalten. Der Aufruf wartet dann auf
etwas, das nie passiert.

Zwei Wege führten dorthin, beide am 2026-08-28 gemessen:

1. Der Container war **vorher schon** pausiert — meist durch den Leerlauf-Aufräumer.
2. Der Aufräumer pausierte ihn **mitten in der Aufnahme**.

**Behoben, an zwei Stellen:** Der Agent prüft vor dem Einfrieren den Zustand des Containers und
weckt ihn — er verlässt sich dabei nicht auf das, was die API über den Container zu wissen glaubt.
Und der Aufräumer lässt Sessions in Ruhe, an deren Workspace gerade gebaut oder eingefroren wird.

**Wenn es doch einmal hängt:**

```bash
docker ps --filter "name=ota-s-" --format '{{.Names}} {{.Status}}'
docker unpause <container>     # die Aufnahme läuft dann weiter
```

## Ein Arbeitsplatz lässt sich nicht mehr starten, es steht nur „starting"

**Symptom.** Der Startknopf tut nichts Sichtbares. Die Session steht auf `starting` und bleibt
dort — auch nach Minuten, auch nach einem Neuladen. Ein Container ist keiner zu sehen.

**Ursache.** Eine frühere Session derselben Vorlage steht in der Datenbank noch als lebendig, ihr
Container ist aber weg. OTA gibt beim Start eine bereits laufende Session zurück, statt eine
zweite anzulegen — und bekam damit jedes Mal dieselbe Leiche.

Dorthin führte ein Zeitablauf: Meldet Traefik die Route eines neuen Containers nicht innerhalb von
25 Sekunden, bleibt die Session auf `starting`. Danach prüfte nichts mehr nach.

**Nachsehen.**

```bash
docker compose -f deploy/docker-compose.yml exec -T db psql -U ota -d ota \
  -c "SELECT id, status, container_id FROM sessions WHERE status IN ('starting','running');"
docker ps --filter "label=ota.session_id" --format '{{.Names}}'
```

Steht dort eine Session, zu der kein Container gehört, ist es das.

**Behoben am 2026-08-28**, an zwei Stellen: Der Start sieht selbst nach, ob der Container noch
existiert, und schliesst die Session, wenn nicht. Und der Aufräumer räumt solche Leichen bei jedem
Durchlauf weg — auch ohne dass jemand einen Start versucht.

## `pruef-turn.py` meldet „403 Forbidden IP"

**Symptom.** Die Sitzung startet, der Tab bleibt leer, und die Prüfung sagt:

```
3. Erlaubnis für 192.168.50.22:59236 -> ABGELEHNT: 403 Forbidden IP
```

Der TURN-Server verweigert die Erlaubnis für die Gegenstelle, weil deren Adresse in seiner
**Sperrliste** liegt. Nachsehen, welcher Bereich zutrifft:

```bash
grep denied-peer-ip deploy/turn/turnserver.conf
```

Die Datei wird von `scripts/turn-config.sh` erzeugt und enthält nur zweierlei: die universell
unbrauchbaren Bereiche (0.x, Rückkanal, Link-Local) und die **konkreten** Subnetze von
`ota_internal` und `ota_public`, gelesen aus `docker network inspect`. Liegt die eigene Adresse in
einem davon, überschneidet sich das LAN mit einem Docker-Netz — dann gehört das Docker-Netz
verlegt, nicht die Sperrliste geändert.

> **Wie das entstanden ist:** Bis zum 2026-09-10 stand die Liste fest im Compose-Bestand, mit
> geratenen Bereichen. Einer lautete `192.168.0.0-192.168.15.255` und war doppelt falsch: Er
> sperrte keines der eigenen Netze (die lagen anderswo), und er brach **jede Anlage, deren LAN in
> 192.168.0.x oder 192.168.1.x liegt** — also die häufigste Adressierung überhaupt. Gefunden beim
> Aufsetzen auf frischem Debian. Geraten wird jetzt nichts mehr, und `scripts/test-streaming.sh`
> prüft nach, dass die eigene Adresse in keinem gesperrten Bereich liegt.

**Der Uplink gehört ausdrücklich nicht in die Liste.** Der Verkehr eines Arbeitsplatzes erreicht
den TURN-Dienst hinter der NAT des Routers, also unter dessen Uplink-Adresse. Wer dieses Netz
sperrt, sperrt den Bildstrom aus, den er gerade aufbauen will.

## Alte Protokolleinträge sind verschwunden

**Symptom.** Im Protokoll steht nichts mehr von vor drei Monaten, und der Eintrag, den man sucht,
ist weg.

Das ist kein Verlust, sondern die Aufbewahrungsfrist: **90 Tage für Verhaltensdaten**
(Anmeldungen, Sitzungen), **365 Tage für Verwaltungsvorgänge**. Nachsehen, ob und wann
aufgeräumt wurde:

```sql
SELECT ts, detail FROM audit_log
 WHERE action = 'protokoll.aufgeraeumt' ORDER BY ts DESC LIMIT 5;
```

Steht dort ein Eintrag mit den Zahlen, hat der Aufräumer gearbeitet — der Vorgang protokolliert
sich selbst, damit eine Lücke in den Daten nicht wie ein Ausfall aussieht. Wer länger
zurückschauen muss, stellt `OTA_PROTOKOLL_VERHALTEN_TAGE` in `deploy/.env` höher oder schickt die
Einträge an einen Sammler; `0` schaltet das Löschen ab und ist dann eine Entscheidung
([Kapitel 11](11-betrieb.md), [`dsgvo.md`](../../dsgvo.md)).

**Was nie verschwindet, weil es in der langen Klasse steht:** wer wen angelegt hat, welche Rechte
vergeben wurden, welche Freigabe eingetragen wurde — und wer sich auf einen fremden Bildschirm
geschaltet hat.

## „Zu viele Fehlversuche", obwohl niemand sich vertippt hat

**Symptom.** Die lokale Anmeldung antwortet mit **429**, auch mit dem richtigen Passwort.

Zwei verschiedene Bremsen können das sein, und sie stehen an verschiedenen Stellen:

| Antwort | Wer bremst | Was hilft |
|---|---|---|
| `Zu viele Fehlversuche. Bitte in N Minuten erneut versuchen.` | OTA: acht Fehlversuche von **dieser** Adresse | Warten, oder von einem anderen Platz anmelden — die Sperre gilt je Absender |
| Leere Antwort mit 429, ohne Meldung | Traefik: mehr als zehn Versuche je Minute von dieser Adresse | Eine Minute warten |

**Der zweite Fall trifft eine ganze Firma auf einmal**, wenn ein Reverse Proxy davorsteht und seine
Adresse **nicht** in `OTA_TRUSTED_PROXIES` steht: Dann kommt für Traefik jede Anfrage von derselben
Adresse, und alle teilen sich zehn Versuche je Minute. Nachsehen:

```bash
grep OTA_TRUSTED_PROXIES deploy/.env
cat deploy/traefik/dynamic/anmeldebremse.yml     # steht der Proxy unter excludedIPs?
```

Steht er dort nicht: eintragen, `sudo make up`. Die Datei wird dabei neu erzeugt.

Eine Sperre von Hand aufheben:

```bash
docker compose exec db psql -U ota -d ota \
  -c "UPDATE users SET locked_until = NULL, failed_logins = 0, failed_from = NULL
      WHERE username = 'notfall';"
```

## Im Arbeitsplatz geht plötzlich nichts mehr ins Netz

**Symptom.** Der Arbeitsplatz läuft, das Bild kommt an, aber im Browser darin lädt keine Seite —
oder `apt` bleibt hängen.

Das Bild geht **nicht** über den Router; dass es ankommt, sagt über das Netz des Arbeitsplatzes
nichts aus. Der Reihe nach:

```bash
docker ps --filter name=ota-firewall            # läuft der Router überhaupt?
docker logs --tail 50 ota-firewall              # was sagt er?
docker exec ota-firewall nft list table inet ota | head -40
```

| Bild | Ursache |
|---|---|
| Der Router läuft nicht | Ohne ihn hat **kein** Arbeitsplatz Netz. `docker compose up -d firewall` |
| Er läuft, aber die Sitzung steht in keinem seiner Netze | Passiert nach einem Neustart des Routers. Der Abgleich zieht es alle 30 Sekunden selbst nach — bleibt es dabei, steht der Grund im Protokoll des Agents |
| Nur ein bestimmtes Ziel geht nicht | Vorgabe: Das Firmennetz ist zu. Freigabe eintragen, global oder im Profil ([Kapitel 23](23-netz.md)) |
| Ein freigegebener **Name** geht nicht | Die Anwendung fragt über verschlüsseltes DNS (DoH) und damit nicht den Namensdienst des Routers. Adresse statt Name freigeben |
| Gar nichts geht, auch nicht die Namensauflösung | Profil steht auf **abgeschottet**. Steht so auch im Dashboard des Nutzers |
| Keine Namensauflösung, obwohl alles freigegeben ist | Der Router fragt den falschen Server: `docker exec ota-firewall grep ^server= /etc/dnsmasq.d/ota.conf`. Steht dort `9.9.9.9`, ist die Anlage älter als der 2026-10-06 (der Router las nicht die Server des Wirts) — `git pull`, `make update`, oder sofort `OTA_FW_DNS_UPSTREAM` setzen. **Freigaben ändern daran nichts**: Die Namensauflösung läuft immer über den Router |

> **Wo ein Paket endet, und warum** — dafür stehen in [Kapitel 23](23-netz.md) fünf Diagramme, je
> eines für die drei Stufen, eine Freigabe nach Namen und eine Portfreigabe. Sie beantworten die
> Frage schneller als jede Regelwerksausgabe.

**Anpingen lässt sich ein Arbeitsplatz vom Host aus grundsätzlich nicht** — die Sitzungsnetze sind
`internal`, die Brücke des Wirts hat dort keine Adresse. Das ist kein Fehler, sondern der Aufbau.
Wer hineinsehen will, geht über `docker exec`.

## Nach einem Neustart des Hosts hat kein Arbeitsplatz Netz

**Symptom.** Nach einem Neustart des Hosts läuft alles — ausser `ota-firewall`. `docker ps -a`
zeigt ihn als `Exited (128)` oder `(255)`, `docker inspect ota-firewall -f '{{.State.Error}}'`
sagt:

```
failed to set up container networking: Address already in use
```

**Ursache (behoben am 2026-09-25).** Router und Traefik hängen in jedem Sitzungsnetz. Der Router
hat dort eine feste Adresse (`.2`), Traefik bekam bis dahin irgendeine. Startet Traefik nach einem
Neustart vor dem Router, ist `.2` frei — Traefik nimmt sie, und Docker kann den Router mit seiner
Adresse nicht mehr anbinden. Er startet dann **gar nicht**, und `restart: unless-stopped` versucht
es nicht noch einmal. Seither hat Traefik die letzte Adresse im Netz (`.254`), der Agent hängt alte
Anbindungen beim ersten Abgleich einmal um und startet einen so liegengebliebenen Router selbst.

Von Hand, auf einer Anlage älteren Stands:

```bash
docker inspect ota-traefik -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{$v.IPAddress}}{{"\n"}}{{end}}'
docker network disconnect -f <netz mit .2> ota-traefik
docker start ota-firewall
```

## Traefik startet nicht: „network ota-n-… not found"

Ein gescheitertes `docker network connect` bleibt in der Konfiguration des Containers stehen
(`invalid IP` in `docker inspect`). Wird das Netz danach entfernt, verweigert Docker den nächsten
Start. Seit dem 2026-09-25 räumt der Agent einen solchen halben Eintrag sofort wieder ab. Auf einer
betroffenen Anlage hilft, den Container neu zu erzeugen — die Sitzungsnetze hängt der Agent beim
nächsten Abgleich wieder an:

```bash
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --force-recreate traefik
```

## Ein Root-Arbeitsplatz startet nicht, oder Docker darin geht nicht

Siehe die Tabelle am Ende von [Kapitel 25](25-root-arbeitsplatz.md). Die häufigsten Fälle: Sysbox
fehlt (`docker info | grep -i runtimes`), das Recht „Root-Arbeitsplatz nutzen" fehlt, die
Platzgrenze ist erreicht, oder das Image ist nicht `ota/base-desktop-root:1`.

**„Dein Zuhause belegt … GB", obwohl `du` im Container viel weniger zeigt.** Gezählt wird der
ganze Ordner des Kontos, also die Zuhause aller Vorlagen und Arbeitsplätze, auch gelöschter.
Bis 2026-10-20 kamen Speicherabbilder (`core.<pid>`) abgestürzter Programme dazu, bis zu mehreren
GB je Stück; die räumt OTA inzwischen selbst ([Kapitel 11](11-betrieb.md#speicherabbilder-räumt-ota-selbst-)).
Wo der Rest liegt: `du -sh /srv/ota/profiles/<kennung>/* | sort -h`. Als Administrator lässt sich
der Arbeitsplatz unter Betrieb trotzdem starten — dort gilt die Grenze nicht.

**`apt install sysbox-ce` verlangt `docker rm $(docker ps -a -q) -f`.** Nicht ausführen — das löscht
jeden Container des Wirts. `scripts/sysbox-einrichten.sh` richtet Sysbox ohne Neustart ein.

## Nach einem Neustart startet kein Container: „RWLayer … unexpectedly nil"

**Symptom.** Nach einem Neustart des Hosts läuft kein Container von OTA. `docker ps -a` zeigt alle
als `Exited (255)`, `docker start` scheitert, das Journal von Docker meldet für viele Container
`RWLayer of container … is unexpectedly nil`, `make update` scheitert mit
`failed to rename … snapshots/…: file exists` oder `parent snapshot … does not exist`.

**Ursache.** Docker mit dem Speicher von containerd (`docker info`: `driver-type:
io.containerd.snapshotter.v1`) führt Buch über seine Schichten in containerd (`meta.db`). Wurden die
Daten von containerd (`/var/lib/containerd`) oder das Datenverzeichnis von Docker **im laufenden
Betrieb** verschoben oder kopiert, passt diese Buchführung nicht mehr zu den Schichten auf der
Platte. Das fällt erst beim nächsten Neustart auf. Deshalb vor jedem Umzug dieser Verzeichnisse
**`systemctl stop docker docker.socket containerd`** ([Kapitel 40](40-datenorte.md)).

**Was verloren ist und was nicht.** Daten in Volumes und Bind-Mounts bleiben: Datenbank, Git,
Gedächtnis, Registry, Zuhause, die Docker-Daten der Root-Arbeitsplätze. Verloren sind die Container
selbst — und damit bei **Root-Arbeitsplätzen** alles, was jemand außerhalb von Zuhause und Docker
geändert hat (installierte Pakete, `/etc`, `/opt`). Das liegt in der beschreibbaren Schicht des
Containers. Gibt es noch eine Kopie der alten containerd-Daten (alte Platte, Sicherung der VM),
lässt sie sich zurückspielen, siehe unten.

**Wiederherstellen.**

1. Was noch geht, sichern: die Datenorte aus Kapitel 40 bei angehaltenen Containern kopieren,
   `docker inspect $(docker ps -aq) > container.json` für die Angaben fremder Container.
2. containerd frisch aufsetzen — nichts löschen, nur beiseitelegen:
   ```bash
   systemctl stop docker docker.socket containerd
   mv /var/lib/containerd /var/lib/containerd.kaputt            # bzw. das Ziel des Verweises
   mv <data-root>/containers <data-root>/containers.kaputt
   mv <data-root>/buildkit   <data-root>/buildkit.kaputt
   mkdir -m 711 /var/lib/containerd
   systemctl start containerd docker
   docker volume ls                                              # alle Volumes noch da
   ```
3. `sudo make update`, danach `sudo scripts/build-desktop-image.sh --pruefen` und
   `sudo make root-image`. Fremde Container in ihren Compose-Ordnern mit `docker compose up -d`.
4. OTA-Git legt die API binnen einer Minute selbst wieder an (seit 2026-12-11; vorher in der
   Verwaltung Git aus- und wieder einschalten).
5. Root-Arbeitsplätze: Der Platz bleibt in OTA, nur sein Container fehlt. Der nächste Start baut ihn
   mit derselben Kennung neu auf. Um die alte Schicht zurückzuholen:
   - Die alte Schicht finden. Docker legt je Container zwei Snapshots direkt hintereinander an:
     erst `…-init` (enthält `.dockerenv`), dann die beschreibbare Schicht. Ohne `meta.db` hilft der
     Zeitpunkt: Das Verzeichnis `snapshots/<n>` entsteht zur Minute, die `docker ps -a` als
     „Created“ des alten Containers zeigte (`stat -c %W`).
   - Die Schicht kopieren: `rsync -aHAXS --numeric-ids <alt>/snapshots/<n>/fs/ <rettung>/<name>/`.
   - Den Arbeitsplatz in OTA starten (baut ihn neu), anhalten, dann
     ```bash
     sudo scripts/platz-zurueckspielen.sh ota-s-… <rettung>/ota-s-… --bild <altes Image> --probe
     sudo scripts/platz-zurueckspielen.sh ota-s-… <rettung>/ota-s-… --bild <altes Image>
     ```
     und in OTA fortsetzen. Das Skript ersetzt die neue Schicht durch die gerettete. Das Image muss
     dasselbe sein wie vorher: Die Schicht enthält nur die Unterschiede dazu.
   - **Alle auf einmal**, ohne Browser und ohne die Nutzer: Liegen die geretteten Schichten als
     `<rettung>/ota-s-…/` nebeneinander, erledigt das ein Lauf — starten (baut neu), anhalten,
     zurückspielen, je Arbeitsplatz. Danach sind alle angehalten wie vorher.
     ```bash
     docker ps -a --format '{{.Names}}\t{{.CreatedAt}}\t{{.Image}}' > alte-images.tsv   # vor dem Neuaufsetzen!
     sudo scripts/plaetze-zurueckspielen.sh <rettung> --verwalter <admin> --bilder alte-images.tsv --probe
     sudo scripts/plaetze-zurueckspielen.sh <rettung> --verwalter <admin> --bilder alte-images.tsv
     ```
     Arbeitsplätze, die schon einen Container haben, überspringt es. Am Ende steht, was nicht ging.
     Hat jemand zwei Root-Arbeitsplätze derselben Vorlage, baut die Verwaltung seit 2026-12-11 genau
     den gewählten auf; vorher immer den zuletzt benutzten. Läuft der andere, erst ihn anhalten.

## Erste Installation: „Anmeldung am Keycloak fehlgeschlagen" direkt nach „bereit"

**Symptom.** `make up` meldet beim ersten Lauf „Warte auf Keycloak … — bereit" und gleich danach
„✗ Anmeldung am Keycloak fehlgeschlagen" und „Keycloak wurde NICHT eingerichtet". `make admin`
schreibt dann „Keycloak nicht erreichbar", und `/healthz` zeigt `"keycloak":"nicht erreichbar"`.

**Ursache.** Beim allerersten Start meldet Keycloak sich als „healthy", bevor er fertig hochgefahren
ist. Er antwortet dann noch mit 503 und legt das Erstkonto `setup` erst einige Sekunden später an.
Bis 2026-12-22 versuchte `scripts/keycloak-init.sh` die Anmeldung nur einmal.

**Reparatur.** Seit 2026-12-22 versucht das Skript es bis zu zwei Minuten lang erneut. Auf älteren
Ständen: `sudo make identity` und danach `sudo make admin NAME=…` wiederholen.

## Nützliche Befehle

```bash
cd /opt/openterminalapps/deploy

docker compose ps                                   # Zustand aller Dienste
docker compose logs -f --tail=100 ota-traefik       # Traefik mitlesen
curl -s http://127.0.0.1:8449/api/http/routers | python3 -m json.tool   # aktive Routen
docker inspect <container> --format '{{.State.Health.Status}}'

# Traefik ausführlich, wenn Routen fehlen: level: DEBUG in traefik.yml,
# danach wieder auf INFO zurücksetzen — DEBUG ist sehr gesprächig.
```
