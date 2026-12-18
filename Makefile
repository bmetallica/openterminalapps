# OpenTerminalApps — Betriebsbefehle
#
# Alles läuft in Containern. Auf dem Host wird nur Docker gebraucht,
# kein Node, kein Python.

SHELL := /bin/bash
# Der Eingang für externe KI-Dienste nur, wenn ein Port dafür gesetzt ist
# (deploy/docker-compose.ki-extern.yml, Handbuch Kapitel 28).
KI_EXTERN := $(shell grep -qsE '^OTA_KI_EXTERN_PORT=[0-9]+' deploy/.env && echo -f deploy/docker-compose.ki-extern.yml)
COMPOSE := docker compose -f deploy/docker-compose.yml $(KI_EXTERN) --env-file deploy/.env
# Kalenderwoche als Build-Argument: Die Schicht mit den Paket-Upgrades in den
# eigenen Images wird damit spaetestens woechentlich neu gebaut (siehe
# api/Dockerfile). Gleich fuer `up` und `update`, sonst baute jeder Wechsel neu.
export OTA_PAKETSTAND ?= $(shell date +%G-%V)

.PHONY: help
help:
	@echo "OpenTerminalApps"
	@echo
	@echo "  make setup     Zertifikat erzeugen und .env anlegen (einmalig)"
	@echo "  make up        Stack bauen und starten"
	@echo "  make update    Nach einem git pull: .env ergaenzen, neu bauen, starten"
	@echo "  make down      Stack stoppen (Sessions laufen weiter)"
	@echo "  make restart   Dienste neu starten, Sessions bleiben verbunden"
	@echo "  make identity  Keycloak-Realm einrichten oder ergänzen"
	@echo "  make logs      Logs aller Dienste mitlesen"
	@echo "  make ps        Zustand aller Dienste"
	@echo "  make cve       Behebbare Sicherheitslücken in allen Images (grype)"
	@echo "  make admin     Ersten Administrator anlegen (NAME=... setzen)"
	@echo "  make test      Alle Prüfreihen (Rechte, Konten, Zwischenablage, Oberfläche,"
	@echo "                 Verzeichnis, Medienweg, Netz, Root-Arbeitsplatz, Paketquelle,"
	@echo "                 Selkies-Paket, Sicherung)"
	@echo "  make root-image  Basisimage für Root-Arbeitsplätze bauen und prüfen"
	@echo "                 (braucht Sysbox, Handbuch Kapitel 25)"
	@echo "  make messung   Die beiden Streaming-Maschinen vergleichen (~12 min,"
	@echo "                 braucht eine ruhige Maschine)"
	@echo "  make bilder    Alle Bilder der Doku erzeugen (Diagramme + Bildschirmfotos)"
	@echo "  make backup    Datenbank und Profile von Hand sichern"
	@echo "  make cert      Serverzertifikat erneuern (CA bleibt)"
	@echo

.PHONY: setup
setup:
	@./scripts/setup-env.sh
	@./scripts/traefik-config.sh
	@./scripts/make-cert.sh
	@mkdir -p /srv/ota/profiles /srv/ota/skeletons /srv/ota/shared \
	          /srv/ota/backups /srv/ota/runtime /srv/ota/userfiles \
	          /srv/ota/groupfiles /srv/ota/sharefiles
	@echo
	@echo "Bereit. Weiter mit:  make up"

.PHONY: up
up:
	@# Traefiks statische Konfiguration haengt an einem Wert aus deploy/.env
	@# und wird deshalb vor jedem Start neu erzeugt. Siehe die Vorlage daneben.
	@cp deploy/traefik/traefik.yml deploy/traefik/.vorher 2>/dev/null || true
	@./scripts/traefik-config.sh
	@# Die Konfiguration des TURN-Servers haengt an den **echten** Subnetzen
	@# dieser Anlage, nicht an geratenen. Beim allerersten Lauf gibt es die
	@# Netze noch nicht — dann traegt der zweite Durchgang weiter unten nach.
	@./scripts/turn-config.sh
	@# LXCFS: Arbeitsplätze sehen in free/htop ihre eigenen Grenzen
	@# (Kapitel 11). Nur, was fehlt; nie ein Neustart, solange es benutzt wird.
	@./scripts/lxcfs-einrichten.sh
	$(COMPOSE) up -d --build
	@# Zweiter Durchgang: Jetzt stehen die Netze. Aendert sich dabei etwas,
	@# bekommt der TURN-Dienst seine Datei und wird einmal neu gestartet —
	@# das kostet einen Moment Bildstrom und sonst nichts.
	@# Traefik liest seine statische Konfiguration (Eingänge) nur beim Start.
	@# Hat sie sich geändert, einmal neu starten — sonst fehlt etwa der Eingang
	@# für OTA-Git, und niemand merkt, warum.
	@if [ -f deploy/traefik/.vorher ] && ! cmp -s deploy/traefik/traefik.yml deploy/traefik/.vorher; then \
	  echo "  traefik.yml geändert — Traefik startet neu"; docker restart ota-traefik >/dev/null; fi
	@# Keycloak hält sein Thema im Speicher (KEYCLOAK_THEME_CACHE). Neue Texte
	@# oder Meldungen darin kämen sonst erst mit dem nächsten Neustart an.
	@S=$$(find deploy/keycloak-theme -type f ! -name .stand -exec sha1sum {} + | sort | sha1sum | cut -c1-12); \
	  if [ "$$S" != "$$(cat deploy/keycloak-theme/.stand 2>/dev/null)" ]; then \
	    echo "  Keycloak-Thema geändert — Keycloak startet neu"; docker restart ota-keycloak >/dev/null; \
	    echo "$$S" > deploy/keycloak-theme/.stand; fi
	@cp deploy/turn/turnserver.conf deploy/turn/.vorher 2>/dev/null || true
	@./scripts/turn-config.sh >/dev/null
	@if ! cmp -s deploy/turn/turnserver.conf deploy/turn/.vorher; then \
	  echo "  TURN-Sperrliste nachgezogen — Dienst wird neu gestartet"; \
	  $(COMPOSE) up -d turn >/dev/null 2>&1 || true; \
	fi
	@rm -f deploy/turn/.vorher
	@# Der Realm wird nach dem Hochfahren eingerichtet, nicht bei `make setup`:
	@# Dort läuft Keycloak noch nicht. Idempotent — was da ist, bleibt.
	@#
	@# Und **mit Warten**. Keycloak braucht beim ersten Start rund eine halbe
	@# Minute, bis es antwortet; ohne diese Schleife scheiterte die Einrichtung
	@# beim ersten `make up` verlässlich, und der Realm entstand erst, wenn
	@# jemand die Zeile mit `make identity` von Hand nachholte. Ein
	@# Schnellstart, dessen zweiter Schritt stillschweigend nichts tut, ist
	@# keiner.
	@#
	@# Bis zu zehn Minuten: Auf einer ausgelasteten Platte brauchte Keycloak
	@# nach einem Update (es baut sich mit --optimized=false beim Start neu)
	@# länger als die drei Minuten, die hier früher reichten. Danach lief die
	@# Einrichtung ins Leere, und ein neuer Pflichtschritt fehlte still —
	@# gesehen am 2026-11-17 (kc-admin-api, Keycloak 26.8.2).
	@printf '  Warte auf Keycloak'
	@for i in $$(seq 1 200); do \
	  if [ "$$(docker inspect -f '{{.State.Health.Status}}' ota-keycloak 2>/dev/null)" = "healthy" ]; then \
	    printf ' — bereit\n'; break; \
	  fi; \
	  if [ $$((i % 20)) = 0 ]; then printf ' %s min ' "$$((i * 3 / 60))"; fi; \
	  printf '.'; sleep 3; \
	  if [ $$i = 200 ]; then printf '\n  (nach zehn Minuten noch nicht bereit)\n'; fi; \
	done
	@./scripts/keycloak-init.sh || { \
	  echo; \
	  printf '  \033[31m!! Keycloak wurde NICHT eingerichtet.\033[0m Konten anlegen und andere\n'; \
	  echo '     Verwaltungsschritte können scheitern, bis das nachgeholt ist:'; \
	  echo '       make identity     (sobald ota-keycloak in docker ps als healthy steht)'; \
	  echo; }
	@echo
	@$(COMPOSE) ps --format '  {{.Name}}\t{{.Status}}'
	@# **Das Arbeitsplatz-Basisimage gehoert zum Start dazu.**
	@#
	@# Bis zum 2026-09-10 baute `make up` nur die Dienste. Auf einem frischen
	@# Host lag danach kein einziges Abbild, aus dem sich ein Arbeitsplatz
	@# starten liesse — der erste Klick in der Oberflaeche endete in einer
	@# Meldung ueber coturn, und der Betreiber suchte einen Schalter, wo ein
	@# Abbild fehlte.
	@#
	@# **Nur wenn es fehlt.** Der Bau dauert Minuten, und die allermeisten
	@# Laeufe fassen ihn nicht an; deshalb steht hier `inspect` davor und nicht
	@# einfach der Aufruf. Wer neu baut, ruft das Skript selbst auf —
	@# `make update` sagt es, sobald die Bauanleitung neuer ist als das Abbild.
	@if ! docker image inspect ota/base-desktop:1 >/dev/null 2>&1; then \
	  echo; \
	  echo "  Das Arbeitsplatz-Basisimage fehlt und wird jetzt gebaut:"; \
	  echo "  Debian 13 + XFCE + Selkies, ohne KasmVNC. Das dauert einige Minuten."; \
	  echo; \
	  ./scripts/build-desktop-image.sh || { \
	    echo; \
	    echo "  Der Bau ist gescheitert. Ohne Arbeitsplatz-Abbild laesst sich"; \
	    echo "  kein Workspace anlegen. Von Hand nachholen:"; \
	    echo "    scripts/build-desktop-image.sh --pruefen"; \
	  }; \
	fi
	@# **Das Paket ota-selkies in die eigene Paketquelle** (Kapitel 20), falls
	@# diese Fassung dort fehlt. Aus ihr heben sich Root-Arbeitsplaetze beim
	@# Fortsetzen an, und der Bildbauer hebt alte Golden Images damit an. Ohne
	@# diesen Schritt fehlte es nach einem Update ohne Neubau des Basisimages.
	@./scripts/build-selkies-deb.sh --hochladen --wenn-noetig || \
	  echo "  (ota-selkies nicht in der Paketquelle — von Hand: scripts/build-selkies-deb.sh --hochladen)"
	@# **Die Pakete von IDE-AI** (Kapitel 28), ebenso nur, wenn sie fehlen.
	@# Beim ersten Mal holt das Continue aus dem Internet (rund 450 MB, danach
	@# zwischengespeichert in dist/ide-ai-quellen). Scheitert es, laeuft OTA
	@# weiter — nur IDE-AI kommt dann nicht in die Arbeitsplaetze.
	@./scripts/build-ide-ai-deb.sh --hochladen --wenn-noetig || \
	  echo "  (IDE-AI nicht in der Paketquelle — von Hand: scripts/build-ide-ai-deb.sh --hochladen)"
	@# **opencode** (Kapitel 38), ebenso nur, wenn es fehlt (beim ersten Mal
	@# rund 120 MB aus dem Internet, danach in dist/opencode-quellen).
	@./scripts/build-opencode-deb.sh --hochladen --wenn-noetig || \
	  echo "  (opencode nicht in der Paketquelle — von Hand: scripts/build-opencode-deb.sh --hochladen)"
	@# **Das Root-Image, wenn der Host es tragen kann** (Kapitel 25). Nur mit
	@# Sysbox: Ohne startet ein Root-Arbeitsplatz ohnehin nicht, und ein Image,
	@# das niemand benutzen kann, kostet nur Platz. Gebaut wird nur, wenn es
	@# fehlt — es baut auf dem Desktop-Basisimage auf und dauert eine Minute.
	@if docker info 2>/dev/null | grep -q sysbox-runc \
	   && docker image inspect ota/base-desktop:1 >/dev/null 2>&1 \
	   && ! docker image inspect ota/base-desktop-root:1 >/dev/null 2>&1; then \
	  echo "  Sysbox ist da, das Root-Image fehlt — es wird jetzt gebaut."; \
	  ./scripts/build-root-image.sh || echo "  (Bau gescheitert — von Hand: scripts/build-root-image.sh --pruefen)"; \
	fi
	@echo

.PHONY: root-image
# Das Basisimage fuer Root-Arbeitsplaetze neu bauen (Kapitel 25).
root-image:
	@./scripts/build-root-image.sh --pruefen

.PHONY: update
update:
	@# Nach `git pull`. Die Reihenfolge ist nicht beliebig:
	@#
	@#   1. Neue Einstellungen ergaenzen, **bevor** gebaut wird — sonst startet
	@#      ein Dienst gegen eine Variable, die es noch nicht gibt.
	@#   2. Bauen und starten. Datenbank-Wanderungen laufen dabei von selbst,
	@#      beim Start der API (Alembic, plus fehlende Spalten aus dem Modell).
	@#   3. Erst danach sagen, was **nicht** von selbst passiert.
	@#
	@# Vorhandene Werte in der .env bleiben unangetastet; das Skript ergaenzt
	@# nur, was fehlt.
	@#
	@# Davor das Banner auf allen OTA-Seiten („Update im Gange, danach neu
	@# laden"), danach wieder weg — aber erst, wenn die neue API gesund ist.
	@# Scheitert ein Schritt, bleibt es stehen: dann ist die Meldung wahr.
	@./scripts/wartung.sh an
	@./scripts/setup-env.sh
	@# Frische Images, damit Sicherheitsupdates ankommen: die fremden Dienste
	@# (Postgres, Keycloak, Traefik … — innerhalb ihrer Versionsreihe) und
	@# die Basis der eigenen (python, nginx, debian). Ohne das baute `up`
	@# immer wieder auf dem Stand vom ersten Tag. Ohne Netz geht es mit dem
	@# weiter, was da ist.
	@$(COMPOSE) pull --ignore-buildable --quiet \
	  || echo "  Hinweis: Dienst-Images nicht aktualisiert (kein Netz?) — weiter mit den vorhandenen."
	@$(COMPOSE) build --pull --quiet \
	  || { echo "  Hinweis: Basis-Images nicht aktualisiert — weiter mit den vorhandenen."; $(COMPOSE) build --quiet; }
	@$(MAKE) --no-print-directory up
	@./scripts/wartung.sh aus
	@echo
	@# Das Basisimage wird hier bewusst **nicht** mitgebaut: Es dauert Minuten,
	@# und die allermeisten Updates fassen es gar nicht an. Statt dessen wird
	@# nachgesehen, ob es aelter ist als seine Bauanleitung — dann steht der
	@# Hinweis da, und sonst nicht.
	@NEUESTE=$$(find images/base-desktop -type f -printf '%T@\n' 2>/dev/null | sort -rn | head -1 | cut -d. -f1); 	 GEBAUT=$$(date -d "$$(docker image inspect ota/base-desktop:1 --format '{{.Created}}' 2>/dev/null)" +%s 2>/dev/null); 	 if [ -z "$$GEBAUT" ]; then 	   echo "  Das Basisimage fehlt noch:  scripts/build-desktop-image.sh --pruefen"; 	 elif [ -n "$$NEUESTE" ] && [ "$$NEUESTE" -gt "$$GEBAUT" ]; then 	   echo "  Das Basisimage hat sich geaendert:  scripts/build-desktop-image.sh --pruefen"; 	   echo "  Danach die Arbeitsplatz-Images neu bauen (Verwaltung -> Software)."; 	 else 	   echo "  Das Basisimage ist auf Stand."; 	 fi
	@echo "  Laufende Sitzungen behalten ihr Abbild, bis sie beendet werden."
	@echo

.PHONY: bilder
bilder:
	@# Alle Bilder der Dokumentation. Keine Pruefung — ein Werkzeug.
	@#
	@# Zwei Quellen: Die Netzfluss-Diagramme entstehen aus einer Beschreibung,
	@# die Bildschirmfotos aus der laufenden Anlage. Das Foto-Werkzeug liegt bei
	@# den Tests, weil es denselben Browser braucht.
	@python3 scripts/netzfluss.py
	@set -a; . ./deploy/.env; set +a; cd tests && node screenshots.mjs

.PHONY: down
down:
	$(COMPOSE) down

.PHONY: identity
identity:
	@./scripts/keycloak-init.sh

.PHONY: restart
restart:
	$(COMPOSE) restart api web
	@echo "Laufende Sessions sind davon nicht betroffen."

.PHONY: logs
logs:
	$(COMPOSE) logs -f --tail=80

.PHONY: ps
ps:
	@$(COMPOSE) ps --format '  {{.Name}}\t{{.Status}}'

.PHONY: admin
admin:
	@test -n "$(NAME)" || { echo "Aufruf: make admin NAME=<benutzername>"; exit 1; }
	$(COMPOSE) exec -T api python -m ota.seed --admin "$(NAME)"

.PHONY: cert
cert:
	@./scripts/make-cert.sh
	@echo "Traefik lädt das Zertifikat von selbst neu — kein Neustart nötig."

.PHONY: test
# Die Zugangsdaten der Pruefung stehen in deploy/.env, nicht im Repository.
# `export` weil die Skripte und der Browsertest sie als Umgebungsvariable
# erwarten; `-include` damit ein fehlendes .env eine verstaendliche Meldung
# ergibt statt eines Make-Fehlers.
-include deploy/.env
# Make liest die Werte woertlich, Anfuehrungszeichen eingeschlossen. Stand ein
# Name schon in der Umgebung (etwa nach `set -a; . deploy/.env`), reichte Make
# ihn so an `docker compose` weiter — und das zieht die Umgebung der --env-file
# vor: Keycloak bekam JAVA_OPTS_APPEND="-Xms256m -Xmx512m" mit den Zeichen
# und startete nie mehr (2026-10-12). Deshalb geht ausser den zwei Werten
# unten nichts aus der .env an die Befehle; compose liest sie selbst.
$(foreach v,$(shell sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' deploy/.env 2>/dev/null),$(eval unexport $(v)))
export OTA_TEST_ADMIN_PW
# Und das Geheimnis des Dienstkontos: Ohne das ueberspringt die Rechtepruefung
# ihre Keycloak- und Passkey-Abschnitte — und zwar rot, nicht still. Es stand
# lange nicht hier, und ein `make test` war deshalb nur dann vollstaendig, wenn
# jemand die .env vorher von Hand in seine Umgebung geladen hatte.
export OTA_KEYCLOAK_SECRET

test:
	@# Zweisprachigkeit: Oberfläche, Servermeldungen, Handbuch (Sekunden, ohne Stack).
	@python3 scripts/i18n-pruefen.py
	@echo
	@./scripts/test-authz.sh
	@echo
	@# Konten der zentralen Anmeldung: Anlegen in Keycloak, Mein Konto ueber
	@# Keycloak, Umzug lokaler Bestandskonten mit ihrem Passwort.
	@./scripts/test-konten.sh
	@echo
	@# Daten gelöschter Konten: behalten, Papierkorb mit Frist, sofort.
	@./scripts/test-konto-daten.sh
	@./scripts/test-auskunft.sh
	@./scripts/test-datenschutz.sh
	@./scripts/test-syslog.sh
	@echo
	@# Geaenderte CPU/RAM erreichen vorhandene Container (docker update).
	@./scripts/test-ressourcen.sh
	@./scripts/test-software.sh
	@./scripts/test-git.sh
	@./scripts/test-git-branchschutz.sh
	@./scripts/test-git-geheimnisse.sh
	@./scripts/test-duplizieren.sh
	@# News: Rechte, Entwürfe, Zähler für die Seitenleiste.
	@./scripts/test-news.sh
	@# Umfragen in den News: anonym, bearbeitbar, Ergebnisse nur für die Verwaltung.
	@./scripts/test-umfragen.sh
	@# Geteilte Ordner: Rechte, und Ein-/Aushängen im laufenden Arbeitsplatz.
	@./scripts/test-freigaben.sh
	@# Gruppenlaufwerke für die Anlage und je Gruppe abschaltbar.
	@./scripts/test-gruppenlaufwerke.sh
	@# Zwei Root-Arbeitsplaetze gleichzeitig, Datenordner geteilt.
	@./scripts/test-gemeinsame-daten.sh
	@# IDE-AI gegen den KI-Server in OTA_TEST_KI_URL (Kapitel 28).
	@./scripts/test-ide-ai.sh
	@# KI-Sicherheit: Muster, unsichtbare Zeichen, Sperren über :8791, Zähler ohne Inhalt.
	@./scripts/test-ki-sicherheit.sh
	@echo
	@./scripts/test-clipboard-bridge.sh || \
	  echo "  (übersprungen — dafür muss ein Arbeitsplatz mit zwei Apps laufen)"
	@echo
	@cd tests && npm install --silent --no-audit --no-fund && node e2e.mjs
	@echo
	@# Startet ein Wegwerf-Verzeichnis, richtet die Anbindung ein und nimmt
	@# beides danach wieder zurück. Läuft vor der Sicherung, damit die
	@# angelegten Verzeichniskonten nicht in einem Sicherungsstand landen.
	@./scripts/test-ldap.sh
	@echo
	@# Gruppen aus dem Verzeichnis und der Zugang zu fremden Anwendungen.
	@# Dasselbe Wegwerf-Verzeichnis, ebenso danach wieder weg.
	@./scripts/test-verzeichnis.sh
	@./scripts/test-verknuepfen.sh
	@echo
	@# Der Medienweg. Eigene Reihe, weil die teuersten Fehler dieses Projekts
	@# genau dort lagen und keine andere sie gefunden haette — sie sahen im
	@# Browser alle gleich aus ("Waiting for stream") und standen in keinem
	@# Protokoll. Ohne konfigurierten TURN wird uebersprungen statt rot.
	@./scripts/test-streaming.sh
	@echo
	@# Die Netzabsicherung. Eigene Reihe, weil sie **von innen** misst: Ein
	@# Regelwerk zu lesen beweist nichts — in der ersten Fassung standen
	@# fremde Regeln davor und liessen alles durch, und die Bruecke des
	@# Wirts war erreichbar, obwohl das Regelwerk vollstaendig aussah.
	@./scripts/test-firewall.sh
	@echo
	@# Root-Arbeitsplatz: root und Docker unter Sysbox, Anhalten statt Loeschen,
	@# Webterminal mit Protokoll. Ohne Sysbox wird uebersprungen statt rot.
	@./scripts/test-root-arbeitsplatz.sh
	@echo
	@# LXCFS und ota-top: Grenzen des Arbeitsplatzes in free/htop, auch für
	@# Root-Arbeitsplätze von vor LXCFS nach dem Fortsetzen (Kapitel 11).
	@./scripts/test-lxcfs.sh
	@echo
	@# Eigene Paketquelle (Kapitel 26); der Spiegel nur mit OTA_REPO_SPIEGEL=1.
	@./scripts/test-repo.sh
	@echo
	@# Das Paket ota-selkies: alte Golden Images anheben, Root-Arbeitsplaetze
	@# beim Fortsetzen. Legt kurz eine Pruef-Fassung in die Paketquelle.
	@./scripts/test-selkies-paket.sh
	@echo
	@# Zuletzt, weil dieser Test Sessions beendet, um die Wiederherstellung
	@# überhaupt prüfen zu können — **nur die eigenen**: `/api/sessions`
	@# liefert ohne `all_users` ausschliesslich die des anfragenden Kontos,
	@# und die Reihe prueft das ausdruecklich nach.
	@./scripts/test-backup.sh

.PHONY: messung
# Was eine Sitzung kostet: CPU, Reaktionszeit, Bandbreite — Selkies gegen
# KasmVNC unter derselben Last. Keine Prüfreihe, deshalb nicht in `make test`:
# Der Lauf dauert eine Viertelstunde und misst Unsinn, wenn nebenher etwas
# anderes läuft. Ergebnisse landen in `docs/messungen/`.
messung:
	@./scripts/mess-streaming.sh $(SELKIES) $(KASMVNC)

.PHONY: cve
cve:
	@# Behebbare Sicherheitslücken in allen Images der Anlage (grype).
	@./scripts/cve-pruefen.sh

.PHONY: sbom
# Stückliste je Image — nötig, sobald ein Image das Haus verlässt.
sbom:
	@./scripts/sbom.sh

.PHONY: backup
backup:
	@mkdir -p backups
	@$(COMPOSE) exec -T db pg_dump -U $${POSTGRES_USER:-ota} $${POSTGRES_DB:-ota} \
	  | zstd -q -o backups/db-$$(date +%F-%H%M).sql.zst
	@# Keycloak liegt in einer eigenen Datenbank. Ohne sie käme OTA aus einer
	@# Wiederherstellung mit Nutzern zurück, die auf Identitäten ohne
	@# Gegenstück zeigen — Sessions, Profile und Kontingente hängen an
	@# `external_id`. Fehlt die Datenbank (fremdes Keycloak), wird es
	@# übersprungen; dann sichert sie jemand anders.
	@$(COMPOSE) exec -T db psql -U $${POSTGRES_USER:-ota} -tAc \
	  "SELECT 1 FROM pg_database WHERE datname='keycloak'" 2>/dev/null | grep -q 1 \
	  && $(COMPOSE) exec -T db pg_dump -U $${POSTGRES_USER:-ota} keycloak \
	     | zstd -q -o backups/keycloak-$$(date +%F-%H%M).sql.zst \
	  || echo "  (keine eigene Keycloak-Datenbank — übersprungen)"
	@tar --zstd -cf backups/profiles-$$(date +%F-%H%M).tar.zst \
	  --exclude='.cache' --exclude='core.*' --exclude='*.sock' \
	  --exclude='*/Cache*' -C / srv/ota/profiles 2>/dev/null || true
	@# Alles, was jemand von Hand angelegt hat und was sich nicht aus Code
	@# oder Image wiederherstellen laesst. Bis zum 2026-08-28 fehlten diese
	@# drei: Gesichert wurden nur die Zuhause der Nutzer, und ein
	@# zurueckgespielter Stand kam ohne Skeleton-Profile, ohne die gemeinsame
	@# Ablage und ohne die eigenen Ablagen zurueck.
	@tar --zstd -cf backups/inhalte-$$(date +%F-%H%M).tar.zst \
	  --exclude='*.sock' -C / \
	  $$(cd / && ls -d srv/ota/skeletons srv/ota/shared srv/ota/userfiles \
	     srv/ota/groupfiles srv/ota/sharefiles \
	     2>/dev/null) 2>/dev/null || true
	@ls -la backups/ | tail -5
	@echo "Ein Backup, dessen Wiederherstellung nie getestet wurde, ist kein Backup."
