# 8 · Nutzer, Gruppen und Rechte

> **Seit dem 2026-08-28 kommen die Konten aus Keycloak.** OTA führt sie weiter als Projektion —
> Gruppen, Rechte und Zuteilungen bleiben hier —, aber geprüft werden sie dort. **Seit dem
> 2026-10-08 entstehen sie auch dort:** Ein Konto, das hier angelegt wird, legt OTA in Keycloak an;
> Passwort und zweiter Faktor ändert man unter Mein Konto über Keycloak. Lokal ist nur das
> Notfallkonto. Wie das zusammenhängt, steht in [Kapitel 18](18-zentrale-anmeldung.md).
>
> **Die E-Mail ist Pflichtfeld.** Sie war es lange nicht; seit sie an angebundene Anwendungen
> weitergereicht wird, ist ein Konto ohne Adresse eines, das sich dort nicht anmelden kann. Interne
> Adressen (`chef@firma.local`) sind ausdrücklich erlaubt — OTA ist ein Werkzeug fürs interne Netz
> und setzt dort keine Internet-Regeln durch. Zwei Konten mit derselben Adresse gehen nicht:
> Angebundene Anwendungen erkennen Menschen daran wieder, und zwei wären dort ein Mensch.

*Für Administratoren.* AD-Anbindung ✅, Kerberos gestrichen

## Grundsatz

Die Nutzerverwaltung von OTA ist **eigenständig**. LDAP/AD und OIDC sind zuschaltbare Zusätze, keine
Voraussetzung. Es gibt keinen Zwang zu einem externen Identity-Provider.

## Rollen

Drei Systemgruppen, nicht löschbar:

| Gruppe | Darf |
|---|---|
| **`admins`** | Alles: Workspaces, Golden Images, Nutzer, Gruppen, Zuweisungen, Registries, alle Sessions, Audit-Log, globale Einstellungen |
| **`users`** | Nur das Eigene: zugewiesene Workspaces starten, eigene Sessions verwalten, eigene Einstellungen |
| **`datenschutz`** | *Seit 2026-11-27.* Für Datenschutzbeauftragte (Recht `datenschutz.pruefen`): Seite **Datenschutz** mit Überblick, Rechten, Zugriffen, Prüfprotokoll, Auskunft nach Art. 15 und Datenschutzhinweis. Nur lesend, keine Verwaltung ([Kapitel 42](42-datenschutz.md)) |

Weitere Gruppen sind frei anlegbar und dienen der Zuweisung und den Ressourcen-Abweichungen
([Kapitel 6](06-ressourcen-und-zuteilung.md)).

Im Datenmodell existieren feingranulare Rechte (`images.manage`, `users.manage`, `sessions.view_all`,
`settings.manage`, `audit.view`), damit später Rollen wie „Support" (darf Sessions sehen, nichts
konfigurieren) ohne Schemaänderung möglich sind.

### Durchsetzung

An drei Stellen, nicht nur im Menü:

1. Route-Schutz im Frontend — Komfort
2. Prüfung an **jedem** API-Endpunkt — die Wahrheit
3. Abfrage-Beschränkung: Nicht-Admins bekommen ausschließlich die eigenen Datensätze; nicht „alles
   holen und im Frontend filtern"

## Administratoren sind root in ihrem Container ✅

Wer in OTA administriert, bekommt in **seinen eigenen** Session-Containern passwortloses `sudo`.
Ohne das liesse sich dort nichts nachinstallieren und nichts prüfen — und genau dafür meldet sich
ein Administrator ja an einem Arbeitsplatz an.

Technisch heisst das zweierlei: Der Container läuft ohne `no-new-privileges`, und ihm werden die
Linux-Fähigkeiten nicht entzogen. Beides ist nötig, damit `sudo` überhaupt anläuft. Für alle
anderen Nutzer bleibt beides scharf.

**Was das bedeutet, in aller Deutlichkeit:** Root in einem Container ist nicht Root auf dem Host,
aber der Abstand dazwischen ist kleiner als bei einem unprivilegierten Container. Diese Rechte
gehören deshalb an dieselbe wenige Personen wie der Zugang zum Docker-Host — nicht an „alle, die
mal etwas verwalten müssen". Wer Nutzer nur anlegen und Workspaces pflegen soll, bekommt dafür die
einzelnen Rechte (*Nutzer anlegen und ändern*, *Workspaces anlegen und ändern*) statt
*Vollzugriff auf alles*.

Änderungen an `/etc` und nachinstallierte Pakete überleben den Container nicht — sie liegen
ausserhalb von `/home`. Was dauerhaft dabei sein soll, gehört ins Golden Image
([Kapitel 7](07-golden-images.md)) — oder der Arbeitsplatz ist ein **Root-Arbeitsplatz**: Dort ist
root auf dem Wirt unprivilegiert (Sysbox), und was installiert wird, bleibt
([Kapitel 25](25-root-arbeitsplatz.md)).

## Zwei Rechte für Root-Arbeitsplätze ✅

*Seit dem 2026-10-06* ([Kapitel 25](25-root-arbeitsplatz.md)).

| Recht | Bedeutet |
|---|---|
| **Root-Arbeitsplatz nutzen** (`arbeitsplatz.root`) | Vorlagen der Klasse „Root mit Docker" starten: root und Docker im Container, angehalten statt gelöscht. Ohne das Recht wird der Start mit einer Erklärung abgelehnt |
| **Per Webterminal als root in laufende Arbeitsplätze** (`arbeitsplatz.terminal`) | Unter Betrieb → Arbeitsplätze eine root-Shell im Browser öffnen — in jedem laufenden Arbeitsplatz, auch fremden. Jede Eingabe wird mit Namen protokolliert |

Administratoren haben beide. Das zweite ist mächtiger als das Aufschalten auf den Bildschirm: Wer es
hat, liest jede Datei im Zuhause eines Nutzers. Vergeben wie den Zugang zum Docker-Host.

## Was ein Recht bedeutet — und was nicht

*Alle Sessions sehen und beenden* (`sessions.view_all`) heisst genau das: In der Verwaltung stehen
alle laufenden Sessions, und sie lassen sich beenden. Es heisst **nicht**, dass man sich auf einen
fremden Bildschirm schalten kann.

Bis zum 2026-08-27 tat es das doch. Die Prüfung vor jedem Aufruf von `/s/<id>/` benutzte dieselbe
Funktion wie die Liste, und damit reichte das Recht bis auf den laufenden Bildschirm eines anderen
Menschen — mit seinem offenen Terminal und seinem entsperrten Passwortspeicher. Zwischen „sehen,
dass etwas läuft" und „daran sitzen" liegt der ganze Unterschied.

Auf einen fremden Bildschirm kommt jetzt nur ein **voller Administrator**, und der sitzt ohnehin am
Docker-Host und erreicht dort dasselbe.

### Und es steht im Protokoll ✅

Seit dem 2026-09-04 hinterlässt das eine Spur. Schaltet sich jemand auf den Bildschirm eines
anderen, entsteht ein Eintrag `session.attached` mit dem Namen des Eigentümers — nachzulesen unter
**Betrieb → Protokoll**, dort im Klartext als „Auf fremden Bildschirm geschaltet". Er gehört zur
langen Aufbewahrungsklasse und bleibt ein Jahr stehen ([Kapitel 11](11-betrieb.md)).

Zwei Feinheiten, damit die Zahlen niemanden in die Irre führen:

* **Ein Eintrag je Viertelstunde und Paar**, nicht je Aufruf. Die Rechteprüfung läuft vor *jeder*
  Anfrage einer Sitzung, auch vor jedem Bild — ein Eintrag je Anfrage wäre kein Protokoll, sondern
  Rauschen, und die interessante Zeile ginge darin unter.
* **Der Blick auf den eigenen Bildschirm erzeugt keinen Eintrag.** Sonst stünde das Protokoll
  voll mit dem Normalfall.

Was weiterhin fehlt: **Der Mensch am Bildschirm merkt nichts davon.** Ein Hinweis in der Sitzung,
solange jemand Fremdes zusieht, und darüber hinaus eine Fernhilfe auf ausdrückliche Einwilligung
wären die nächsten beiden Stufen. Für eine Betriebsvereinbarung ist der Protokolleintrag die
Grundlage: Ohne ihn ist eine Regel über das Aufschalten nicht überprüfbar.

## Passwörter und Anmeldung

- **Argon2id**, Mindestlänge 12, Abgleich gegen bekannt kompromittierte Passwörter
- Sitzung über `HttpOnly`/`Secure`/`SameSite`-Cookie, kurze Gültigkeit, Erneuerung mit Rotation
- **Sperre nach acht Fehlversuchen für 15 Minuten — je Konto *und Absenderadresse*.** Wer zusperrt,
  sperrt sich selbst aus
- **Zehn Anmeldeversuche je Minute und Absender** an der lokalen Anmeldung, davor an Traefik
- Alles im Audit-Log

### Warum die Sperre am Absender hängt ✅

Bis zum 2026-09-04 galt sie für das **Konto**, gleich woher die Fehlversuche kamen. Damit war sie
eine Waffe: Wer den Anmeldenamen eines Kollegen kannte, sperrte ihn mit acht falschen Passwörtern
aus — und beim Notzugang ausgerechnet den Weg herein, den man braucht, wenn die zentrale Anmeldung
ausfällt.

Jetzt zählt OTA je **(Konto, Absenderadresse)**. Ein anderer Absender fängt bei null an; der
Kollege kommt von seinem Platz unbehelligt herein. Was das kostet: Wer aus zwei Adressen
abwechselnd probiert, wird nicht gesperrt. Das ist verkraftbar — davor steht die Bremse, das
Passwort hat mindestens zwölf Zeichen, und jeder Fehlversuch steht im Protokoll.

### Und die Bremse davor ✅

**Jeder Anmeldeversuch kostet einen Argon2-Durchlauf** — absichtlich teuer, damit Passwörter nicht
durchprobierbar sind. Das gilt auch für einen Namen, den es gar nicht gibt: OTA lässt ihn genauso
lange dauern, sonst wäre über die Antwortzeit die Nutzerliste abfragbar. **Gezählt wurde er
nirgends** — eine Sperre gibt es nur am Konto, und ein Name ohne Konto hat keines. Damit war das
ein ungedeckelter Rechenzeitfresser auf genau der Maschine, auf der auch die Arbeitsplätze rechnen.

Zwei Bremsen dagegen:

| Wo | Was | Einstellbar |
|---|---|---|
| Traefik, vor `/api/auth/login` | 10 Versuche je Minute und Absender, Stoss 30 | `OTA_ANMELDUNG_PRO_MINUTE`, `OTA_ANMELDUNG_STOSS` |
| In der API, vor dem Hash | 20 **Fehlversuche** je Absender in einer Minute | im Quelltext (`auth.py`) |

**Die zweite Bremse zählt jeden Fehlversuch, nicht nur den mit erfundenem Namen** — und das ist
keine Kleinigkeit. Eine Bremse, die nur bei unbekannten Namen greift, beantwortet einen erfundenen
Namen mit 429 und einen echten mit 401. Damit wäre sie genau die Nutzerliste, die der Dummy-Hash
oben verhindern soll. Beim Bauen ist das passiert, und die vorhandene Zeitmessung in
`scripts/test-authz.sh` hat es gefunden: 113 Millisekunden für ein echtes Konto, 14 für ein
erfundenes. Ist der Zähler voll, bekommt **jeder** Versuch von dieser Adresse dieselbe Antwort.

**Gebremst wird nur `/api/auth/login`**, nicht `/api/auth/*`: Darunter liegen auch `/me` (bei jedem
Seitenaufruf), die ganze OIDC-Anmeldung und der Rückkanal, über den Keycloak Abmeldungen meldet.
Und dieser eine Pfad ist die **Nottür**, nicht die Haupttür — Konten aus Keycloak werden dort
abgewiesen und zur zentralen Anmeldung geschickt. Zehn Versuche je Minute kosten deshalb niemanden
etwas.

> **Steht ein Reverse Proxy davor**, muss seine Adresse in `OTA_TRUSTED_PROXIES` stehen. Sonst
> kommt jede Anfrage von derselben Adresse, und die Bremse wirft die ganze Firma in einen Topf.
> `scripts/traefik-config.sh` erzeugt beides aus dieser einen Angabe, damit es nicht auseinanderläuft.

## Mein Konto ✅

Jeder Angemeldete verwaltet sein eigenes Konto unter **Mein Konto** (unten in der Leiste). Das
braucht keine Verwaltungsrechte — es geht um die eigene Person.

| Reiter | Was dort geht |
|---|---|
| **Passwort** | Bei Konten der zentralen Anmeldung: Knopf, der zu Keycloak führt und zurück. Bei Konten aus dem Verzeichnis: Hinweis, dass es dort geändert wird. Beim Notfallkonto: selbst ändern; der Wechsel meldet alle *anderen* Sitzungen ab |
| **Zwei-Faktor** | Bei Konten der zentralen Anmeldung: Authenticator-App oder Passkey in Keycloak einrichten. Beim Notfallkonto: OTAs eigener (unten) |
| **Sprache** | Deutsch oder Englisch, am Konto gemerkt statt nur im Browser |

Daneben die Sprache oben rechts und unten in der Leiste das **Gewand** — dunkel, hell oder „wie
der Rechner". Beides gibt es **auch schon auf der Anmeldemaske**. Gewand und Sprache liegen im
Browser: Sie sind eine Frage des Arbeitsplatzes, nicht der Identität. Dieselbe Person am hellen
Bildschirm im Büro und am dunklen zu Hause soll dafür nicht ihr Konto umstellen müssen. Die Sprache
wird zusätzlich am Konto gemerkt; wer nie wählt, bekommt die Standardsprache der Anlage
(Einstellungen → Allgemein → Sprache).

„Wie der Rechner" ist die Vorgabe und folgt dem Betriebssystem, auch wenn es abends von selbst
umschaltet. Wer sich festlegt, überschreibt das dauerhaft.

> Eine Auflösung lässt sich nicht einstellen, und das ist kein Versehen: Der ferne Bildschirm folgt
> der Grösse des Browserfensters ([Kapitel 3](03-arbeitsplatz.md)).

## Zwei-Faktor ✅

> **Was folgt, gilt für lokale Konten — also das Notfallkonto.** Konten der zentralen Anmeldung
> haben ihren zweiten Faktor in Keycloak ([Kapitel 18](18-zentrale-anmeldung.md#mein-konto-bei-der-zentralen-anmeldung-)).

**Mein Konto → Zwei-Faktor.** Einrichten mit einer Authenticator-App: Code abscannen, sechs Ziffern
zur Probe eintippen, fertig. Wer nicht scannen kann, trägt das Geheimnis von Hand ein — es steht
daneben.

Gespeichert wird erst, wenn die Probe besteht. Sonst schaltete man sich mit einem Tippfehler aus.

### Rückfallcodes

Bei der Einrichtung entstehen **zehn Codes**. Sie erscheinen genau einmal; danach liegen sie nur
noch gehasht auf dem Server, wie Passwörter. **Jeder gilt einmal** und wird beim Einlösen entfernt.

Sie sind kein Zubehör, sondern die Antwort auf ein verlorenes Telefon. Die Alternative wäre „ein
Administrator schaltet den zweiten Faktor ab" — und genau das wäre die Hintertür, die er verhindern
soll. **In OTA kann niemand den zweiten Faktor eines anderen entfernen.**

Bei der Anmeldung wird ein Rückfallcode einfach statt der sechs Ziffern eingetippt.

Gehen sie zur Neige, erzeugt *Codes erneuern* zehn neue; die alten gelten dann nicht mehr.

### Wenn Telefon und Rückfallcodes weg sind ✅

Dann kommt der Mensch nicht mehr herein — und niemand könnte helfen. Deshalb kann ein Administrator
im Nutzer-Editor unter **Zweiter Faktor** auf *„Zweiten Faktor abnehmen"* klicken. Danach genügt
wieder das Passwort, und der Nutzer richtet den Faktor neu ein.

**Das ist eine bewusste Schwächung, und sie steht so im Protokoll.** Wer Konten verwaltet, kann
damit den zweiten Faktor eines anderen aushebeln. Die Alternative — niemand kann helfen — ist
schlechter: Sie führt in der Praxis dazu, dass niemand den zweiten Faktor einschaltet.

Zwei Dinge machen es nachvollziehbar:

- **Alle Sitzungen des Kontos werden beendet.** Wer den zweiten Faktor verloren hat, hat vielleicht
  mehr verloren.
- Der Vorgang steht mit **Namen des Administrators** im Audit-Log.

### Abschalten

Verlangt **Passwort und einen gültigen Code**. Wer nur das Passwort hat — etwa an einem
unbeaufsichtigten Rechner —, soll den zweiten Faktor nicht entfernen können; sonst wäre er keiner.

### Was noch fehlt

**Raten wird gesperrt.** Acht Fehlversuche sperren das Konto für 15 Minuten. Seit dem 2026-08-27
zählen Fehlversuche beim **zweiten Faktor** genauso mit — vorher taten sie es nicht, und damit war
der zweite Faktor bei bekanntem Passwort beliebig oft ratbar: sechs Ziffern, davon drei zu jedem
Zeitpunkt gültig. Dasselbe galt für die Rückfallcodes.

### Zwang je Gruppe ✅

Im Gruppen-Editor steht **„Zweiter Faktor ist Pflicht"**. Ist er an, gilt für jedes Mitglied:

- **Die Anmeldung bleibt möglich.** Wer sich nicht anmelden kann, kommt nicht an *Mein Konto* und
  kann den zweiten Faktor gar nicht erst einrichten — eine Sperre an der Anmeldung wäre eine Sperre
  gegen ihre eigene Auflösung.
- **Es startet kein Arbeitsplatz.** Der Versuch endet mit dem Hinweis, den Faktor einzurichten.
- Im Dashboard steht ein Streifen mit einer Schaltfläche, die direkt zur Einrichtung führt.

Der Zwang lässt sich auch für die Systemgruppen setzen — gerade für sie: *„admins muss
Zwei-Faktor haben"* ist der häufigste Wunsch.

Ebenfalls im Gruppen-Editor: **„Gruppenlaufwerk"** (Vorgabe an). Aus heißt, die Gruppe bekommt
kein gemeinsames Laufwerk; die Dateien bleiben auf der Platte. Gut für Gruppen, die nur Rechte
bündeln ([Kapitel 17](17-ablage-und-startskript.md)).

WebAuthn und Passkeys stehen ✅ zur Verfügung — als zweiter Faktor neben dem Einmalkennwort,
nicht als Ersatz für das Passwort.

## Active Directory und LDAP ✅

**Ein Weg, nicht zwei.** Ein Verzeichnis wird in **Keycloak** angebunden — dort liegt die
Anmeldung, dort werden die Konten geführt, und OTA übernimmt sie und ordnet ihre Gruppen zu.
Eingerichtet wird das aus OTAs Oberfläche heraus: **Verwaltung → Einstellungen → Anmeldung → Anmeldung und
Verzeichnis**. Die Keycloak-Konsole braucht man dafür nicht.

Wie das im Einzelnen geht, steht in [Kapitel 18](18-zentrale-anmeldung.md#ein-active-directory-anbinden).

> **Bis zum 2026-09-04 gab es einen zweiten Weg:** OTA sprach selbst LDAP — eigene Anbindung,
> eigener nächtlicher Abgleich, eigene Anmeldung. Er ist entfallen. Zwei Wege zu derselben Sache
> waren einer zu viel, und der alte war der, den niemand mehr gepflegt hat
> (`auth-roadmap.md`, Entscheidung 4).

### Gruppen aus dem Verzeichnis ✅

*Seit dem 2026-10-19.* Eine OTA-Gruppe kann ihre Mitglieder aus Gruppen des Verzeichnisses
beziehen. Beispiel: Die OTA-Gruppe `ki1` bekommt alle aus der LDAP-Gruppe `cn=ki-team`. Über die
Gruppe `ki1` bekommen sie dann ihre Workspaces und Rechte, und in angebundenen Anwendungen wie
Open WebUI auch ihren MCP-Server (siehe [Kapitel 18](18-zentrale-anmeldung.md#gruppen-in-der-anwendung-open-webui-)).

**Einrichten**, in dieser Reihenfolge:

1. **Verzeichnis → Gruppen aus dem Verzeichnis:** Basis der Gruppen eintragen (z. B.
   `ou=groups,dc=firma,dc=de`), Form auf *Automatisch* lassen, **Speichern und Gruppen holen**.
   - OTA probiert die drei üblichen Formen (`groupOfNames`, `groupOfUniqueNames`, `posixGroup`)
     und nimmt die erste, unter der Gruppen auftauchen.
   - Die Antwort nennt die gefundenen Gruppen. Ein Filter wie `(cn=ki-*)` schränkt die Liste ein.
2. **Nutzer und Gruppen → Gruppe → Mitglieder aus dem Verzeichnis:** eine oder mehrere
   Verzeichnisgruppen wählen.
   - Vor dem Speichern zeigt OTA, wer dazukommt und wer wegfällt.
   - Beim Speichern gleicht OTA gleich ab.
3. **Verzeichnis → Abgleich:** den Takt wählen (aus, 15 Min., 1 Std., 6 Std., 1 Tag; Vorgabe
   1 Std.). **Jetzt abgleichen** läuft sofort.

**Von Hand und aus dem Verzeichnis zugleich.** Jede Mitgliedschaft weiss, woher sie kommt:

| | gesetzt von | entfernt von |
|---|---|---|
| **von Hand** | der Verwaltung (Nutzer → Gruppen) | der Verwaltung |
| **aus dem Verzeichnis** | dem Abgleich bzw. der Anmeldung | dem Abgleich bzw. der Anmeldung |

- Wer von Hand aufgenommen ist, bleibt drin, auch wenn das Verzeichnis ihn nicht nennt.
- Was das Verzeichnis vergibt, lässt sich in OTA nicht wegnehmen. Der Nutzer-Editor zeigt es
  gesperrt mit „LDAP“, die Nutzerliste mit „·L“.
- Das Notfallkonto lässt sich weiterhin von Hand in `admins` halten.

**Wann eine Änderung im Verzeichnis wirkt:**

- **Bei der nächsten Anmeldung in OTA, sofort.** Keycloak liest die Gruppen dafür live aus dem
  Verzeichnis (`cachePolicy: NO_CACHE`, das setzt OTA beim Einrichten selbst).
- **Beim Abgleich**, auch für alle, die sich gerade nicht anmelden. Ihre Gruppen gehen dabei gleich
  nach Keycloak, sodass angebundene Anwendungen sie bei der nächsten Anmeldung dort sehen.
- **Eine laufende Sitzung in einer fremden Anwendung** endet dadurch nicht. Das kann nur die
  Anwendung selbst.

**Wer im Verzeichnis fehlt**, wird beim Abgleich in OTA **deaktiviert, nie gelöscht**.
Sein Zuhause und seine Arbeitsplätze bleiben. Würde ein Abgleich mehr als die Hälfte aller
Verzeichniskonten deaktivieren, hält er an und meldet das. So sieht ein falscher Filter oder ein
halb erreichbares Verzeichnis aus, und ohne diese Bremse wäre die halbe Belegschaft ausgesperrt.

**Eine Verzeichnisgruppe gibt von sich aus nichts.** Keycloak führt sie als Rollen eines eigenen
Clients `ota-verzeichnis`, nicht als Gruppen. Deshalb stehen sie nicht im Token unter `groups`.
Eine LDAP-Gruppe namens `admins` macht niemanden zum OTA-Admin, solange sie nicht ausdrücklich an
die OTA-Gruppe `admins` gekoppelt ist. Das Testverzeichnis enthält genau so eine Gruppe, und die
Prüfreihe besteht darauf, dass sie nichts bewirkt.

**Konten ohne Gruppe** melden sich an und sehen ein leeres Dashboard mit einem Hinweis. Den Text
stellst du unter **Verzeichnis → Konten ohne Gruppe** ein. In der Nutzerliste stehen sie mit
„ohne Gruppe“, und der Schalter **Nur Konten ohne Gruppe** zeigt nur sie.

> **Bis zum 2026-10-19** übernahm OTA bei jeder Anmeldung die Gruppen aus dem Token. Jetzt rechnet
> OTA sie selbst aus: von Hand vergebene aus der eigenen Datenbank, die übrigen aus dem
> Verzeichnis. Danach trägt OTA das Ergebnis nach Keycloak. Wer in Keycloak selbst Konten in
> `/ota/…`-Gruppen schiebt, ändert damit in OTA nichts mehr.

### Domänenkonto einem bestehenden Konto zuordnen ✅

Ein Beispiel: Jemand hat ein OTA-Konto mit Arbeitsplätzen und meldet sich jetzt mit dem
Domänenkonto aus AD oder LDAP an. OTA kennt dieses Domänenkonto noch nicht und legt dafür ein
**neues, leeres Konto** an. So läuft die Zuordnung:

1. Der Mensch meldet sich mit dem Domänenkonto an, sieht ein leeres Dashboard und sagt der
   Verwaltung Bescheid.
2. Du öffnest unter **Nutzer und Gruppen** sein **altes** Konto. Unter **Domänenkonto zuordnen**
   suchst du nach Name, Anmeldename oder E-Mail. Die Suche zeigt nur Konten aus dem Verzeichnis.
   Hat sich jemand schon angemeldet, steht das Konto aus dieser Anmeldung dabei.
3. Mit **Zuordnen** gibt es danach nur noch das alte Konto. Es heisst wie im Verzeichnis und
   meldet sich nur noch über die Domäne an.

Was mitkommt: Sitzungen und Root-Arbeitsplätze, Zuhause, eigene Ablage, Gruppen und Kontingente.
Das alles hängt an der Kennung des Kontos, nicht am Namen.

Was sich ändert:

- **Das lokale Passwort und OTAs zweiter Faktor entfallen.** Sonst bliebe ein zweiter Weg hinein,
  an Keycloak und an einer Sperre im Verzeichnis vorbei.
- **Das Konto aus der ersten Domänenanmeldung wird entfernt.** Läuft darin noch eine Sitzung, wird
  nichts angefasst; erst beenden. Sein Zuhause bleibt auf der Platte.
- **Hatte OTA dem alten Konto ein Konto in Keycloak angelegt, wird es dort deaktiviert, nicht
  gelöscht.** Das Domänenkonto gehört dem Verzeichnis und bleibt, wie es ist.
- Angemeldete Sitzungen des alten Kontos laufen ab. Die Arbeitsplätze laufen weiter.

Nicht zuordnen lassen sich das Notfallkonto, das eigene Konto und ein Konto, das sich schon über
das Verzeichnis anmeldet. Im Protokoll steht `user.domaene_verknuepft` mit altem und neuem Namen.

**Rückweg:** `POST /api/admin/identity/uebernahme/zuruecknehmen` mit Name und neuem Passwort macht
das Konto wieder lokal. Das Domänenkonto bleibt dabei aktiv; meldet es sich wieder an, wird es
abgewiesen, weil der Name schon vergeben ist.

### Die Regel, die über allem steht

> **Ein lokales Konto wird niemals über das Verzeichnis angemeldet, und ein Verzeichniseintrag kann
> ein lokales Konto niemals übernehmen.**

Wo ein Passwort geprüft wird, entscheidet allein das Konto selbst (`auth_provider`) — nicht die
Anfrage und nicht das Verzeichnis. Dieser Wert ändert sich nie von selbst.

Der Angriff, gegen den das steht, ist unspektakulär und deshalb leicht zu übersehen: Wer im
Verzeichnis einen Eintrag anlegen darf, legt einen mit dem Namen des ersten Administrators an und
meldet sich mit seinem eigenen Passwort als dieser an. Ohne diese Regel funktioniert das.

Das Testverzeichnis (`scripts/ldap-test-server.sh`) enthält deshalb absichtlich einen Eintrag mit
dem Namen eines bestehenden lokalen Kontos und einem anderen Passwort. Die Prüfung besteht darin,
dass er **nicht** hereinkommt — weder bei OTA noch bei Keycloak.

### Selbst ausprobieren

```bash
scripts/ldap-test-server.sh start     # OpenLDAP mit vier Einträgen
scripts/test-ldap.sh                  # die ganze Reihe, von Anbinden bis Ausfall
scripts/test-verzeichnis.sh           # Gruppen, Abgleich, Zugang zu Anwendungen
scripts/ldap-test-server.sh stop
```

Der Testserver gehört **nicht** zum Stack: Ein Verzeichnisdienst, der beim `make up` mitstartet,
wäre eine Einladung, gegen ihn zu produzieren.

### Was nicht kommt

**Kerberos und Netzlaufwerke** (`sec=krb5`, `k5start`, UID/GID aus dem Verzeichnis) sind **am
2026-09-03 gestrichen**. Dafür reicht ein LDAP-Server nicht — es bräuchte ein echtes AD mit KDC
und Dateiservern, und ohne eines liesse sich nichts davon ehrlich prüfen. Wer im Arbeitsplatz ein
Netzlaufwerk braucht, verbindet es dort selbst (Weg 3 unten).

**Die Passwort-Durchreichung bleibt draußen.** Sie wäre der kürzeste Weg zu eingehängten
Laufwerken und der einzige, bei dem OTA das Anmeldepasswort eines Menschen aufbewahren müsste
(`plan.md` §17.9).

## Netzlaufwerke im Arbeitsplatz — gestrichen

**Gestrichen am 2026-09-03.** OTA reicht keine Anmeldedaten an Dateiserver weiter und wird das
nicht tun. Wer im Arbeitsplatz ein Netzlaufwerk braucht, verbindet es dort selbst — das ist Weg 3
in der folgenden Tabelle, und er braucht von OTA nichts.

Die Abwägung bleibt hier stehen, weil sie erklärt, **warum** Weg 4 draußen bleibt — diese
Entscheidung gilt unabhängig davon, ob Kerberos je gebaut wird. Vier Wege, geordnet nach
Sauberkeit:

| Weg | Was passiert | Bewertung |
|---|---|---|
| **1 · Kerberos-SSO mit Delegation** | Browser meldet sich per Negotiate an, OTA holt per eingeschränkter Delegation ein Ticket für den Fileserver | Sauberste Lösung. **Ein Passwort erreicht OTA nie.** Verlangt SPNs und konfigurierte Delegation |
| **2 · Kerberos-Ticket-Injektion** | OTA prüft gegen AD, holt dabei ein Ticket und legt es in den Container. Mount per `sec=krb5` | **Standardweg.** Kein Passwort im Container, Ticket läuft nach ~10 h ab |
| **3 · Nutzer verbindet selbst** | Knopf im Container, Passworteingabe dort | **Immer verfügbar.** Null Risiko für die Plattform |
| **4 · Passwort-Durchreichung** | OTA hält das Passwort für die Sitzungsdauer | **Standardmäßig aus.** Macht OTA zum Passwortspeicher |

**Weg 4 ist bewusst nicht die Voreinstellung.** Er ist bequem, aber er vergrößert den Schadensradius
erheblich: Wer OTA kompromittiert, bekommt Passwörter statt nur Sitzungen. Wer ihn einschalten will,
sieht im Admin-UI einen unmissverständlichen Hinweis.

**Wenn jemals wieder jemand daran denkt, gilt unabhängig vom Weg:**
- Zugangsdaten niemals als Umgebungsvariable — über `docker inspect` lesbar und in Logs sichtbar
- Niemals ins Golden Image und nie ins persistente Profil
- Ablage in einer `tmpfs`-Datei mit `0600`, die nie auf Platte geht
- Damit Dateirechte auf den Shares stimmen, wird die UID/GID aus dem Verzeichnis übernommen

## Offboarding

Beim Ausscheiden: Konto deaktivieren, Sessions beenden, dann löschen. Profile enthalten
personenbezogene Daten (SSH-Schlüssel, Browser-Verlauf, Verläufe der KI-Assistenten) und
unterliegen der DSGVO.

### Was mit den Daten eines gelöschten Kontos geschieht ✅

*Seit dem 2026-11-25.* Unter **Einstellungen → Protokoll und Löschen → Löschen von Konten**:

| Einstellung | Zuhause und Ablage | Sicherungen des Kontos |
|---|---|---|
| **Behalten** *(Vorgabe)* | bleiben auf der Platte, gelöscht wird von Hand | bleiben, auch über die Aufbewahrung hinaus (siehe unten) |
| **Löschen**, Frist N Tage | kommen in den Papierkorb und werden nach N Tagen endgültig gelöscht | werden mit dem Zuhause gelöscht |
| **Löschen**, Frist 0 | werden sofort gelöscht | werden sofort gelöscht |

Immer, unabhängig von der Einstellung, gehen mit: Root-Arbeitsplätze samt Docker-Daten, die Daten
in Erweiterungen (Gedächtnis) und die Git-Tokens. Immer bleiben: das Konto in Keycloak und in
OTA-Git, beide **gesperrt**, und das Konto in Open WebUI (eine eigene Anwendung, die OTA nicht
anfasst; dort unter *Administration → Benutzer* löschen).

**Der Papierkorb** liegt in der jeweiligen Wurzel: `/srv/ota/profiles/.geloescht/<Kennung>` und
`/srv/ota/userfiles/.geloescht/<Kennung>`, nur für root lesbar. Daneben steht
`<Kennung>.json` mit Zeitpunkt und Anmeldenamen. Die Verweise unter dem Namen
(`/srv/ota/profiles/anna`) verschwinden sofort. Gelöscht wird beim täglichen Aufräumen der API.
Es gilt die Frist, die **dann** eingestellt ist, auch für Konten von früher; und was im
Papierkorb liegt, wird auch dann gelöscht, wenn die Einstellung inzwischen auf „Behalten“ steht.

**Ein Irrtum innerhalb der Frist** lässt sich von Hand zurückholen. Das gelöschte Konto selbst
kommt nicht zurück: Meldet sich der Mensch wieder an (Keycloak-Konto entsperren), bekommt er
eine neue Kennung. Seine Daten ziehen dann um:

```bash
ALT=<Kennung aus dem Papierkorb>; NEU=<neue Kennung, Verwaltung → Nutzer>
mv /srv/ota/profiles/.geloescht/$ALT /srv/ota/profiles/$NEU      # Zuhause; vorher ein leeres $NEU entfernen
mv /srv/ota/userfiles/.geloescht/$ALT /srv/ota/userfiles/$NEU    # Ablage
rm /srv/ota/profiles/.geloescht/$ALT.json /srv/ota/userfiles/.geloescht/$ALT.json
```

**Warum die Sicherungen mitgehen:** Die Aufbewahrung behält die letzten `keep_daily` Sicherungen
je Name. Für ein gelöschtes Konto entstehen keine neuen mehr, also verdrängt auch nichts die alten.
Mit „Behalten“ bleiben sie deshalb unbegrenzt; dann gehören sie in die Handarbeit des
Löschkonzepts. Sicherungen der Datenbank enthalten das Konto weiter, bis sie aus der Aufbewahrung
fallen.

**Ein echtes Verzeichnis unter dem Namen** (`/srv/ota/profiles/anna` als Ordner, nicht als
Verweis) stammt von vor der Umstellung auf Kennungen und wird nie angefasst.

**Im Protokoll:** `settings.konto_daten` (wer die Regel wann auf welchen Wert gesetzt hat),
`user.daten_entfernt` (in den Papierkorb bzw. sofort gelöscht), `user.daten_geloescht` (nach der
Frist endgültig) und `user.daten_nicht_entfernt`, wenn der Agent nicht erreichbar war. Dann
liegen die Daten weiter an ihrem Platz und müssen von Hand gelöscht werden.

## Auskunft nach Art. 15 ✅

*Seit dem 2026-11-25.* Unter **Personen → Konto öffnen → Auskunft erstellen** (Recht *Nutzer
anlegen und ändern*) und auf der Seite **Datenschutz → Auskunft** (Gruppe `datenschutz`,
[Kapitel 42](42-datenschutz.md)). **Seit 2026-11-27 nur mit Begründung**, mindestens zehn
Zeichen, zum Beispiel Aktenzeichen und Datum des Antrags. Das Ergebnis ist ein ZIP mit allem, was OTA über das Konto gespeichert hat:

| Datei | Inhalt |
|---|---|
| `liesmich.txt` | was in den Dateien steht, was fehlt und warum, wer die Auskunft wann erstellt hat |
| `konto.json` | Stammdaten, Gruppen, Rechte, eigene Kachelnamen, News gelesen bis, feste Netzadressen, Portfreigaben, Einmal-Skripte; aus Keycloak: aktiv, aus dem Verzeichnis, Anmeldemittel (Art und Datum) |
| `protokoll.csv` | Einträge, die das Konto ausgelöst hat oder die es betreffen |
| `terminal.csv` | was Administratoren per Webterminal in seinen Arbeitsplätzen getippt haben |
| `sitzungen.csv` | Arbeitsplätze: Vorlage, Beginn, Ende, Grund |
| `ki_anfragen.csv`, `ki_stunden.csv` | KI-Nutzung, je Anfrage und je Stunde |
| `software.csv` | Programme in laufenden Arbeitsplätzen |
| `sicherungen.csv` | Sicherungen von Zuhause und Arbeitsplätzen |
| `git.json` | das Konto in OTA-Git und die Namen seiner Repositories |
| `dateien.csv` | die **Liste** der Dateien in Zuhause und eigener Ablage: Pfad, Größe, Änderungszeit |

CSV mit Semikolon und BOM, damit Excel es ohne Rückfrage richtig öffnet.

**Nicht enthalten:** Passwort-Hash, Startwert des zweiten Faktors, Zugangsdaten der Sitzungen
(sie würden die Anmeldung gefährden), der **Inhalt** der Dateien (den hat die Person selbst im
Arbeitsplatz), das Gedächtnis von opencode (dort selbst exportierbar) und Open WebUI (eigene
Verarbeitung). Ein symbolischer Verweis im Zuhause wird als Verweis gelistet, nicht verfolgt.

**Vor dem Herausgeben lesen.** `protokoll.csv` nennt die Administratoren, die etwas mit dem Konto
getan haben, und `terminal.csv` enthält, was sie getippt haben. Ob das so hinausgeht, ist eine
Abwägung nach Art. 15 Abs. 4 DSGVO; im Zweifel mit dem Datenschutz abstimmen.

**Im Protokoll:** `user.auskunft`, mit Begründung und der Zahl der Einträge je Datei.

## Audit-Log

Erfasst Anmeldungen, Session-Start und -Ende sowie alle administrativen Änderungen — **keine
Inhalte**. Aufbewahrung konfigurierbar, Vorgabe 90 Tage, CSV-Export.

Session-Recording und Tastaturprotokollierung sind **bewusst nicht implementiert**. Falls später
gewünscht: vorher Mitbestimmung und Zweckbindung klären.
