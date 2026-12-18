"""OTA-Agent — der einzige Dienst mit Zugriff auf den Docker-Socket.

Bewusst schmal gehalten: Er nimmt konkrete Auftraege entgegen ("starte diesen
Container mit diesen Grenzen") und trifft keine Entscheidungen darueber, wer
was darf. Das passiert in der API.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import shutil
import secrets
import shlex
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

import docker
from docker.errors import APIError, ImageNotFound, NotFound
from fastapi import (
    Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile,
    WebSocket, status,
)
from pydantic import BaseModel, Field

from . import apps as app_scripts
from . import backup as backup_ops
from . import builder
from . import freeze as freeze_ops
from . import freigaben as freigaben_ops
from . import skeleton as skeleton_ops
from . import git_dienst
from . import erweiterungen as erweiterungen_ops
from . import ide_ai
from . import opencode as opencode_ops
from . import software as software_ops
from . import kerne
from . import konto_daten
from . import lxcfs as lxcfs_ops
from . import clipboard as clip_scripts
from . import discover
from . import registry as registry_reader
from . import shared as shared_store
from . import fwclient
from . import netz as netz_ops

AGENT_TOKEN = os.environ.get("OTA_AGENT_TOKEN", "")
PROFILES_ROOT = os.environ.get("OTA_PROFILES_ROOT", "/srv/ota/profiles")
# Ablage fuer Dateien, die in Session-Container gemountet werden. Muss im
# Agent und auf dem Host unter demselben Pfad liegen — Docker loest Bind-Mounts
# gegen den Host auf, nicht gegen den Container, der sie anfordert.
RUNTIME_ROOT = os.environ.get("OTA_RUNTIME_ROOT", "/srv/ota/runtime")
# Adresse der eigenen Registry. Leer schaltet sie ab.
REGISTRY = os.environ.get("OTA_REGISTRY", "").strip()
# Gemeinsame Ablage. Liegt in jedem Session-Container **nur lesbar** — sie ist
# der Weg der Administration zu den Nutzern, nicht umgekehrt.
SHARED_ROOT = os.environ.get("OTA_SHARED_ROOT", "/srv/ota/shared")
SHARED_MOUNT = "/mnt/ota"
# Die eigene Ablage des Nutzers. Anders als die gemeinsame ist sie
# **beschreibbar** — sie ist der Weg in den Container und wieder heraus.
USERFILES_MOUNT = "/mnt/austausch"
# Darunter je Gruppe ein Ordner mit ihrem Namen. Ein gemeinsames Elternteil
# statt eines Einhaengepunkts je Gruppe: Sonst waere nach der dritten Gruppe
# nicht mehr zu erkennen, was zum Arbeitsplatz gehoert und was eine Ablage
# ist.
GROUPFILES_MOUNT = "/mnt/gruppen"
PUBLIC_NETWORK = os.environ.get("OTA_PUBLIC_NETWORK", "ota_public")

# Wie viel Protokoll ein Sitzungscontainer behalten darf. Dieselben Werte wie
# fuer die Dienste im Stack; geaendert wird beides an einer Stelle, in der
# `.env`.
LOG_MAX_SIZE = os.environ.get("OTA_LOG_MAX_SIZE", "10m")
LOG_MAX_FILE = os.environ.get("OTA_LOG_MAX_FILE", "3")

# Was jede Sitzung erreichen darf, damit OTA ueberhaupt funktioniert — auch in
# der Stufe „abgeschottet". Mehr steht hier nicht: Jede Zeile, die hier
# grosszuegig ist, ist in **jedem** Arbeitsplatz grosszuegig.
#
# Die eigene Adresse ist dabei, weil der Browser im Arbeitsplatz OTA selbst
# erreichen koennen muss — die Firefox-Erweiterung fuer die Zwischenablage wird
# von dort geladen (`/api/help/extension/firefox`).
def _proxy_ziel() -> tuple[str, str]:
    """Adresse und Port des Firmenproxys — **abgeleitet aus `OTA_HTTP_PROXY`**.

    Der Proxy wird an genau einer Stelle eingetragen (`deploy/.env`, drei
    Zeilen, Kapitel 21). Verlangte diese Regel eine **vierte** Angabe, waere
    sie in jeder Anlage genau einmal vergessen worden — und das Ergebnis waere
    ein Arbeitsplatz ohne Internet, dessen Ursache nirgends steht. Deshalb
    zerlegt OTA die Adresse selbst.

    `OTA_PROXY_HOST` und `OTA_PROXY_PORT` gehen weiterhin vor, fuer den Fall,
    dass der Proxy fuer die Dienste unter einem anderen Namen erreichbar ist
    als fuer die Arbeitsplaetze.
    """
    host = os.environ.get("OTA_PROXY_HOST", "").strip()
    if host:
        return host, os.environ.get("OTA_PROXY_PORT", "3128").strip() or "3128"

    roh = (os.environ.get("OTA_HTTP_PROXY")
           or os.environ.get("HTTP_PROXY")
           or os.environ.get("http_proxy") or "").strip()
    if not roh:
        return "", ""
    # Ohne Schema liest urlparse den Namen als Pfad.
    if "://" not in roh:
        roh = "http://" + roh
    try:
        teil = urlparse(roh)
    except ValueError:
        return "", ""
    if not teil.hostname:
        return "", ""
    return teil.hostname, str(teil.port or 3128)


def _wirt(wert: str) -> str:
    """Aus einer Angabe in der .env den blossen Wirt machen.

    Gemessen am 2026-10-05 auf der Produktivanlage: `OTA_SELF_ADDRESS` stand
    auf `https://ota.ki.firma`. Das landete wortwoertlich im Regelwerk des
    Routers, `nft` verwarf den **ganzen** Satz, und jeder Abgleich endete mit
    500 — neue Arbeitsplaetze bekamen weder Regeln noch Route. Eine Adresse
    mit Schema, Port oder Pfad ist ein naheliegender Tippfehler; er soll eine
    Zeile kosten, nicht das Netz aller Arbeitsplaetze.
    """
    wert = (wert or "").strip()
    if not wert:
        return ""
    if "://" in wert:
        teil = urlparse(wert)
        bereinigt = teil.hostname or ""
    else:
        bereinigt = wert.split("/", 1)[0] if not _ist_netz(wert) else wert
        if bereinigt.count(":") == 1:          # Name:Port oder IPv4:Port
            bereinigt = bereinigt.split(":", 1)[0]
    if bereinigt != wert:
        log.warning("Adresse %r als %r gelesen — in die .env gehoert nur der "
                    "Wirt, ohne Schema, Port oder Pfad", wert, bereinigt)
    return bereinigt


def _ist_netz(wert: str) -> bool:
    try:
        ipaddress.ip_network(wert, strict=False)
        return True
    except ValueError:
        return False


def _grundregeln() -> list[dict]:
    """Was jede Sitzung erreichen darf, damit OTA funktioniert — **mit Grund**.

    Der Grund steht dabei, weil diese Liste in der Oberflaeche erscheint. Eine
    Regel ohne Begruendung ist dort dasselbe wie eine Freigabe ohne Notiz: Sie
    steht da, und in einem Jahr traut sich niemand, sie anzufassen.

    Sie ist **abgeleitet, nicht eingetragen**: Was hier steht, kommt aus der
    Umgebung (`.env`) — Adresse des TURN-Servers, eigene Adresse, Proxy, NTP.
    Deshalb ist sie in der Oberflaeche nicht aenderbar; geaendert wird sie
    dort, wo sie herkommt.
    """
    raus: list[dict] = []

    # Der Medienweg. Der TURN-Dienst laeuft im Namensraum des Wirts, ist also
    # unter dessen Adresse erreichbar — und die liegt im privaten Bereich, den
    # die Stufe „internet" sonst sperrt. Ohne diese Zeilen kommt kein Bild an.
    #
    # **Freigegeben wird die Adresse des Hosts, nicht die veroeffentlichte.**
    # Hinter einer NAT sind das zwei verschiedene (`_turn_adressen`), und das
    # Regelwerk sieht ein Paket erst nach der Umleitung weiter unten — also
    # schon mit der Adresse des Hosts als Ziel. Auch die Relay-Adressen, die
    # coturn vergibt, sind die des Hosts.
    aussen, innen = _turn_adressen()
    if innen:
        herkunft = "OTA_TURN_BIND" if innen != aussen else "OTA_TURN_HOST"
        raus.append({"ziel": innen, "ports": os.environ.get("OTA_TURN_PORT", "3478"),
                     "protokoll": "beide", "herkunft": f"{herkunft}/PORT",
                     "grund": "Der Medienweg. Ohne ihn kommt kein Bild an."})
        raus.append({"ziel": innen,
                     "ports": f"{os.environ.get('OTA_TURN_MIN', '49160')}-"
                              f"{os.environ.get('OTA_TURN_MAX', '49260')}",
                     "protokoll": "beide", "herkunft": "OTA_TURN_MIN/MAX",
                     "grund": "Der Bereich, über den der TURN-Server vermittelt."})
    for u in _umleitungen():
        raus.append({"ziel": f"{u['von']} → {u['nach']}", "ports": u["ports"],
                     "protokoll": u["protokoll"], "herkunft": "OTA_TURN_HOST → OTA_TURN_BIND",
                     "umleitung": True,
                     "grund": "Die veröffentlichte Adresse des TURN-Servers wird im "
                              "Router auf die des Hosts umgebogen. Ohne das liefe "
                              "der Arbeitsplatz über die äussere Firewall zu sich "
                              "selbst zurück — und das kann nicht jede."})

    # OTA selbst. Der Browser im Arbeitsplatz muss es erreichen — die
    # Firefox-Erweiterung fuer die Zwischenablage wird von dort geladen.
    eigene = _wirt(os.environ.get("OTA_SELF_ADDRESS", ""))
    if eigene:
        raus.append({"ziel": eigene, "ports": os.environ.get("OTA_HTTPS_PORT", "8443"),
                     "protokoll": "tcp", "herkunft": "OTA_SELF_ADDRESS/OTA_HTTPS_PORT",
                     "grund": "OTA selbst — der Browser im Arbeitsplatz lädt von "
                              "dort die Erweiterung für die Zwischenablage."})

    # Der Firmenproxy, falls einer gesetzt ist. Ohne ihn kommt dahinter
    # nichts durch — und ein Firmenproxy steht fast immer im privaten Bereich,
    # den die Stufe „internet" sonst sperrt.
    proxy_host, proxy_port = _proxy_ziel()
    if proxy_host:
        raus.append({"ziel": proxy_host, "ports": proxy_port,
                     "protokoll": "tcp", "herkunft": "OTA_HTTP_PROXY",
                     "grund": "Der Firmenproxy. Ohne ihn kommt dahinter nichts durch."})

    # Zeit. Eine falsche Uhr bricht TLS und macht Fehler, die nach allem
    # aussehen ausser nach der Uhr.
    ntp = _wirt(os.environ.get("OTA_NTP_HOST", ""))
    if ntp:
        raus.append({"ziel": ntp, "ports": "123", "protokoll": "udp",
                     "herkunft": "OTA_NTP_HOST",
                     "grund": "Zeit. Eine falsche Uhr bricht TLS."})

    # Was der Router selbst mitbringt und nirgends steht: der Namensdienst.
    # Er ist der Router; erreichbar ist er, ohne dass es dafür eine Regel
    # braucht — und genau deshalb gehört er in diese Liste, sonst sucht ihn
    # jemand vergeblich im Regelwerk.
    raus.append({"ziel": "der Router selbst", "ports": "53", "protokoll": "beide",
                 "herkunft": "eingebaut",
                 "grund": "Namensauflösung. Ein anderer Namensdienst ist aus "
                          "einem Arbeitsplatz nicht erreichbar — sonst wären "
                          "Freigaben nach Namen wirkungslos."})
    raus.append({"ziel": "Traefik → Arbeitsplatz", "ports": "6901, 8080",
                 "protokoll": "tcp", "herkunft": "eingebaut",
                 "grund": "Die Gegenrichtung: der Bildstrom. Nur von Traefik, "
                          "nicht von irgendwoher."})
    return raus


def _grundfreigaben() -> list[tuple[str, str, str]]:
    """Dieselbe Liste, wie der Router sie braucht — ohne die Begruendungen.

    Die beiden eingebauten Zeilen (Namensdienst, Traefik) sind hier nicht
    dabei: Sie ergeben sich aus dem Aufbau und nicht aus einer Regel. Die
    Umleitung auch nicht — sie geht als eigene Liste an den Router
    (`_umleitungen`) und steht oben nur, damit man sie sieht.
    """
    return [(r["ziel"], r["ports"], r["protokoll"])
            for r in _grundregeln()
            if r["herkunft"] != "eingebaut" and not r.get("umleitung")]


def _turn_adressen() -> tuple[str, str]:
    """(veroeffentlicht, eigen) — unter welcher Adresse die Browser den
    TURN-Dienst erreichen, und an welche er sich auf dem Host bindet.

    Ohne NAT ist beides dasselbe, und `OTA_TURN_BIND` bleibt leer. Hinter
    einer Firewall mit Portweiterleitung nicht: Dort kennt der Browser nur die
    Adresse der Firewall, coturn kann sich aber nur an eine eigene binden.
    Bis zum 2026-09-25 gab es dafuer nur `OTA_TURN_HOST`, und OTA liess sich
    hinter einer NAT nicht betreiben (Kapitel 24 des Handbuchs).
    """
    aussen = _wirt(os.environ.get("OTA_TURN_HOST", ""))
    innen = _wirt(os.environ.get("OTA_TURN_BIND", "")) or aussen
    return aussen, innen


def _umleitungen() -> list[dict]:
    """Was der Router auf dem Weg aus einem Arbeitsplatz umbiegt.

    Selkies im Arbeitsplatz bekommt **dieselbe** TURN-Adresse wie der Browser
    — es ist ein Wert, den Selkies an beide Seiten verteilt. Hinter einer NAT
    ist das die Adresse der Firewall. Ohne Umleitung ginge der Weg ueber die
    aeussere Firewall und von dort zurueck auf diesen Host („Hairpin-NAT"),
    was nicht jede Firewall kann und keine gern tut. Der Router ist ohnehin
    der einzige Weg aus einem Arbeitsplatz; er biegt das Ziel gleich um.

    Ein Name in `OTA_TURN_HOST` wird erst im Router aufgeloest: Dieser Dienst
    haengt nur im internen Netz und hat keinen Namensdienst nach draussen.
    """
    aussen, innen = _turn_adressen()
    if not aussen or aussen == innen:
        return []
    return [{"von": aussen, "nach": innen,
             "ports": os.environ.get("OTA_TURN_PORT", "3478"), "protokoll": "beide"}]

log = logging.getLogger("ota.agent")
# Ohne das kamen nur Warnungen an (Pythons Notbehelf), und jede Info-Zeile des
# Agents — Sitzungsnetz, Tastaturlayout, Startprotokoll — ging verloren.
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")

@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI):
    # Statt `@app.on_event("startup")`: Starlette 1.0 kennt das nicht mehr,
    # FastAPI nur noch als veralteten Umweg.
    #
    # **Der Abgleich läuft im Hintergrund**, der Agent nimmt sofort Anfragen
    # an. Bis zum 2026-11-02 wartete der Start auf ihn — und nachdem Traefik
    # und Router neu angelegt waren, hängt er beide wieder in **jedes**
    # Sitzungsnetz, auch das jedes angehaltenen Root-Arbeitsplatzes. Auf
    # einem Wirt mit langsamem Docker dauerte das länger als der Healthcheck
    # Geduld hat; der Agent galt als krank, und die API startete gar nicht
    # (Betrieb, `make update`).
    _verwaltung_laden()
    threading.Thread(target=_firewall_start, name="firewall-start", daemon=True).start()
    yield


app = FastAPI(title="OTA Agent", docs_url=None, redoc_url=None, lifespan=_lifespan)
_client: docker.DockerClient | None = None


# Was `custom_startup.sh` in einem Arbeitsplatz tun soll: nichts.
#
# Die Kasm-Images fuer einzelne Anwendungen bringen ein `custom_startup.sh`
# mit, das "ihre" Anwendung startet. `vnc_startup.sh` beaufsichtigt dieses
# Skript und startet es **alle drei Sekunden neu**, sobald es sich beendet —
# der Kommentar dort sagt ausdruecklich: "custom startup scripts track the
# target process on their own, they should not exit".
#
# In einem abgeleiteten Arbeitsplatz-Image ist das verheerend. Gemessen am
# 2026-08-27 mit `ota/arbeitsplatz:v1` (abgeleitet von kasmweb/vs-code):
# Das geerbte Skript startete `code`, VS Code ist einzelinstanzig, die zweite
# Instanz reichte den Aufruf an die erste weiter und beendete sich — worauf
# die Aufsicht sie erneut startete. Ergebnis nach sechs Minuten: 119 leere
# VS-Code-Fenster, 2,5 GB belegt, der Bildschirm zeigte nur noch Schwarz.
#
# Ein Arbeitsplatz startet seine Anwendungen selbst, auf Zuruf. Das geerbte
# Skript wird deshalb ueberdeckt — durch eines, das einfach wartet und damit
# die Aufsicht zufriedenstellt.
WORKSPACE_STARTUP = """#!/usr/bin/env bash
# Von OpenTerminalApps eingehaengt. Ersetzt das custom_startup.sh des
# Basisimages, damit im Arbeitsplatz keine Anwendung von selbst startet.
# Anwendungen startet der OTA-Agent auf Zuruf, jede auf ihrem Display.
#
# Das Skript darf sich nicht beenden: vnc_startup.sh startet es sonst alle
# drei Sekunden neu.
while true; do sleep 3600; done
"""


def _workspace_startup_file() -> str:
    """Legt das Ersatzskript ab und gibt seinen Pfad zurueck."""
    os.makedirs(RUNTIME_ROOT, exist_ok=True)
    # Nur root. In diesem Verzeichnis liegt der Socket zum Firewall-Dienst,
    # und ein Socket ist so gut geschuetzt wie das Verzeichnis darueber:
    # uvicorn legt ihn mit 0666 an. Bind-Mounts in Session-Container laufen
    # ueber den Docker-Daemon und sind davon nicht betroffen.
    try:
        os.chmod(RUNTIME_ROOT, 0o700)
    except OSError:
        pass
    path = os.path.join(RUNTIME_ROOT, "workspace-startup.sh")
    current = ""
    try:
        with open(path, encoding="utf-8") as fh:
            current = fh.read()
    except OSError:
        pass
    if current != WORKSPACE_STARTUP:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(WORKSPACE_STARTUP)
    os.chmod(path, 0o755)
    return path


def dc() -> docker.DockerClient:
    global _client
    if _client is None:
        _client = docker.from_env()
    return _client


_start_client: docker.DockerClient | None = None
# Wie lange ein Start auf eine einzelne Antwort von Docker wartet. Die API
# gibt dem ganzen Start 300 s; hier knapp darunter.
DOCKER_START_TIMEOUT = int(os.environ.get("OTA_DOCKER_START_TIMEOUT", "") or 240)


def dc_start() -> docker.DockerClient:
    """Der Docker-Zugang für Start und Fortsetzen — mit längerer Geduld.

    Gemessen am 2026-11-20: Rechnet Docker gerade `system df` über alle
    Volumes (die Platzmessung), sperrt es die Volumes. Ein Start, der nur
    nachsieht, ob das Volume seines Platzes schon da ist, wartete dahinter und
    brach mit der Vorgabe des SDK nach 60 s ab — acht Starts hintereinander.
    Warten ist hier richtig: Der Start kommt, sobald Docker wieder antwortet.
    """
    global _start_client
    if _start_client is None:
        _start_client = docker.from_env(timeout=DOCKER_START_TIMEOUT)
    return _start_client


def require_token(x_agent_token: str = Header(default="")) -> None:
    # secrets.compare_digest verhindert, dass die Laufzeit etwas ueber den
    # Token verraet.
    if not AGENT_TOKEN or not secrets.compare_digest(x_agent_token, AGENT_TOKEN):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Agent-Token ungültig")


# Wo das Zuhause im Container liegt, wenn das Image nichts dazu sagt. Die
# Kasm-Images und alles, was von ihnen abstammt, legen es hierhin.
HEIMAT_VORGABE = "/home/kasm-user"

# Der Firmenproxy. Leer ist die Vorgabe — dann verhaelt sich alles wie ohne.
# Er wird an drei Stellen gebraucht: in Session-Containern (dort installieren
# Anwender nach), beim Bauen von Images (apt, pip, curl) und im Agent selbst.
PROXY_HTTP = os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or ""
PROXY_HTTPS = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
PROXY_OHNE = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
# Der KI-Durchgang (ki.ota) ist der Router selbst — nie über den Firmenproxy.
if (PROXY_HTTP or PROXY_HTTPS) and "ki.ota" not in PROXY_OHNE.split(","):
    PROXY_OHNE = ",".join(x for x in (PROXY_OHNE, "ki.ota") if x)


def _heimat_aus_env(eintraege: list[str] | None) -> str:
    """Liest HOME aus einer Docker-Umgebungsliste.

    **Das Image weiss selbst, wo sein Zuhause liegt** — es legt das Konto an
    und setzt `HOME`. Der Agent liest es dort ab, statt einen Pfad
    festzuschreiben. Sonst haette jedes Image ohne Kasm-Erbe (`/home/ota`) ein
    leeres Zuhause: Der Bind-Mount laege an einer Stelle, die niemand benutzt,
    und der Nutzer faende beim naechsten Start nichts von dem wieder, was er
    angelegt hat.

    Der Wert wird geprueft, weil er als Mount-Ziel dient: absolut, ohne
    Rueckwaertsschritte. Ein Image darf nicht bestimmen, wohin der Agent auf
    dem Host greift.
    """
    for eintrag in eintraege or []:
        name, _, wert = eintrag.partition("=")
        if name == "HOME" and wert.startswith("/") and ".." not in wert:
            return wert.rstrip("/") or HEIMAT_VORGABE
    return HEIMAT_VORGABE


def _heimat_image(client, image: str) -> str:
    """Das Zuhause laut Image — vor dem Start, fuer das Mount-Ziel."""
    try:
        angaben = client.images.get(image).attrs
    except APIError:
        return HEIMAT_VORGABE
    return _heimat_aus_env(angaben.get("Config", {}).get("Env"))


def _heimat_container(container) -> str:
    """Dasselbe fuer einen laufenden Container."""
    return _heimat_aus_env(container.attrs.get("Config", {}).get("Env"))


class StartRequest(BaseModel):
    session_id: str
    image: str
    cores: float = Field(gt=0)
    memory_bytes: int = Field(gt=0)
    env: dict[str, str] = {}
    profile_path: str = ""
    # Persistenz „daten": {"pfad": gemeinsames Zuhause, "ordner": [...]}.
    # Die Ordner werden daraus in das eigene Zuhause gehaengt. Leer: nichts.
    daten: dict[str, Any] = {}
    # Kennung des Workspace — bestimmt, welches Skeleton gilt.
    template_slug: str = ""
    # Pfade im Skeleton, die bei **jedem** Start ueberschreiben.
    skeleton_enforce: list[str] = []
    vnc_user: str = "kasm_user"
    vnc_secret: str
    mode: str = "workspace"
    # Welche Streaming-Maschine im Image laeuft: "kasmvnc" (Vorgabe) oder
    # "selkies". Sie entscheidet ueber den Port, auf den der Agent wartet, und
    # darueber, ob TURN-Ports nach aussen durchgereicht werden.
    engine: str = "kasmvnc"
    labels: dict[str, str] = {}
    # Laeuft nach dem Start als Nutzer im Container. Siehe _run_start_script.
    start_script: str = ""
    # Darf der Anwender in seinem eigenen Container root werden? Setzt die
    # API fuer Administratoren. Siehe `_elevate()` — das ist eine bewusste
    # Lockerung, keine Nebenwirkung.
    elevated: bool = False
    # Die Arbeitsplatzklasse. `root` heisst: Sysbox, root und Docker im
    # Container, angehalten statt geloescht (Handbuch Kapitel 25, ADR-007).
    klasse: str = "standard"
    # Das eigene Paket-Repository (Kapitel 26): Modus, Quellen, Schluessel,
    # CA. Leer heisst: nichts eintragen. Siehe paketquelle.py.
    repo: dict[str, Any] = {}
    # OTA-Git (Kapitel 27): Subdomain, Token, Name, CA. Leer heisst: nichts
    # einrichten bzw. Reste entfernen. Siehe git_dienst.im_container.
    git: dict[str, Any] = {}
    # IDE-AI (Kapitel 28): Fassungen der Pakete und Continues Konfiguration.
    # Leer heisst: nichts einrichten bzw. Reste entfernen. Siehe ide_ai.py.
    ide_ai: dict[str, Any] = {}
    # opencode (Kapitel 38) samt Tokens der Erweiterungen (Kapitel 39). Leer
    # heisst: nichts einrichten bzw. Reste entfernen. Siehe opencode.py.
    opencode: dict[str, Any] = {}
    # Wem die eigene Ablage gehoert, die eingehaengt werden soll. Leer heisst:
    # keine. Die Vorlage kann das abschalten, und die API entscheidet es —
    # der Agent haengt nur ein, was ihm gesagt wird.
    shelf_user: str = ""
    # Nur fuer den Verweis im Dateisystem. Ueber den Pfad entscheidet
    # `shelf_user`; dieser Name darf sich aendern, ohne dass etwas umzieht.
    shelf_name: str = ""
    # Gruppenlaufwerke: je Eintrag {"id": …, "name": …}. Die Kennung
    # entscheidet ueber das Verzeichnis, der Name ueber den Einhaengepunkt.
    group_shelves: list[dict[str, str]] = []
    # Geteilte Ordner (freigaben.py): je Eintrag {"id", "besitzer", "pfad",
    # "schreiben"}. None heisst: abgeschaltet, auch kein /mnt/shares.
    freigaben: list[dict[str, Any]] | None = None
    # Skripte, die fuer **diesen** Nutzer noch nie gelaufen sind. Welche das
    # sind, weiss die API — der Agent fuehrt aus und berichtet, was dabei
    # herauskam. Siehe `_run_once_scripts`.
    once_scripts: list[dict[str, str]] = []
    # Was diese Sitzung im Netz darf. Kommt aus dem Netzprofil der Vorlage;
    # die API loest es auf, der Agent gibt es weiter und schreibt es als
    # Beschriftung an das Netz — damit er den Gesamtzustand nach einem
    # Neustart allein aus Docker rekonstruieren kann.
    netzprofil: dict = {}
    # Das Subnetz, das diesem Menschen an diesem Arbeitsplatz dauerhaft
    # gehoert. Leer heisst: der Agent sucht sich eines.
    subnetz: str = ""


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/host", dependencies=[Depends(require_token)])
def host_info() -> dict[str, Any]:
    """Was der Host gerade hergibt. Grundlage fuer den Kapazitaets-Preflight."""
    info = dc().info()
    total = int(info.get("MemTotal", 0))

    # MemAvailable aus /proc ist die ehrliche Zahl: Es beruecksichtigt
    # zurueckgewinnbaren Cache, anders als "MemFree".
    available = 0
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) * 1024
                    break
    except OSError:
        available = total

    usage = shutil.disk_usage("/")
    return {
        "cores": info.get("NCPU", 0),
        "memory_total": total,
        "memory_available": available,
        "disk_total": usage.total,
        "disk_free": usage.free,
        "architecture": info.get("Architecture", ""),
        "docker_version": info.get("ServerVersion", ""),
        "running_containers": info.get("ContainersRunning", 0),
        # Ob Root-Arbeitsplaetze moeglich sind. Die Oberflaeche graut die
        # Klasse sonst aus, statt einen Start scheitern zu lassen.
        "sysbox": "sysbox-runc" in (info.get("Runtimes") or {}),
    }


# --------------------------------------------------------------------------
# Gemeinsame Ablage (siehe shared.py)
# --------------------------------------------------------------------------

class SharedNameRequest(BaseModel):
    path: str = ""
    name: str


def _shared(fn, *args):
    try:
        return fn(*args)
    except shared_store.SharedError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@app.get("/shared", dependencies=[Depends(require_token)])
def shared_list(path: str = "") -> dict[str, Any]:
    return _shared(shared_store.listing, path)


@app.post("/shared/upload", dependencies=[Depends(require_token)])
async def shared_upload(path: str = Form(default=""),
                        file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    return _shared(shared_store.save, path, file.filename or "datei", data)


@app.post("/shared/dir", dependencies=[Depends(require_token)])
def shared_mkdir(req: SharedNameRequest) -> dict[str, Any]:
    return _shared(shared_store.make_dir, req.path, req.name)


@app.delete("/shared", dependencies=[Depends(require_token)])
def shared_remove(path: str) -> dict[str, Any]:
    return _shared(shared_store.remove, path)


@app.get("/shared/file", dependencies=[Depends(require_token)])
def shared_read(path: str) -> Response:
    name, data = _shared(shared_store.read, path)
    return Response(
        content=data, media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# --------------------------------------------------------------------------
# Eigene Ablage je Nutzer (siehe shared.py)
#
# Derselbe Code, andere Wurzel — und beschreibbar. Wem welche Ablage gehoert,
# entscheidet die API; hier steht nur der Name im Pfad. Er wird trotzdem
# geprueft: Der Agent ist die Stelle, an der aus einer Zeichenkette ein
# Verzeichnis wird, und die darf nichts durchlassen.
# --------------------------------------------------------------------------

class UserNameRequest(BaseModel):
    path: str = ""
    name: str


def _user_base(username: str):
    try:
        return shared_store.user_root(username)
    except shared_store.SharedError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@app.get("/userfiles/{username}", dependencies=[Depends(require_token)])
def user_list(username: str, path: str = "") -> dict[str, Any]:
    return _shared(shared_store.listing, path, _user_base(username))


@app.post("/userfiles/{username}/upload", dependencies=[Depends(require_token)])
async def user_upload(username: str, path: str = Form(default=""),
                      file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    return _shared(shared_store.save, path, file.filename or "datei", data,
                   _user_base(username))


@app.post("/userfiles/{username}/dir", dependencies=[Depends(require_token)])
def user_mkdir(username: str, req: UserNameRequest) -> dict[str, Any]:
    return _shared(shared_store.make_dir, req.path, req.name, _user_base(username))


@app.delete("/userfiles/{username}", dependencies=[Depends(require_token)])
def user_remove(username: str, path: str) -> dict[str, Any]:
    return _shared(shared_store.remove, path, _user_base(username))


@app.get("/userfiles/{username}/file", dependencies=[Depends(require_token)])
def user_read(username: str, path: str) -> Response:
    name, data = _shared(shared_store.read, path, _user_base(username))
    return Response(
        content=data, media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# --- Gruppenlaufwerke ----------------------------------------------------
#
# Dieselbe Mechanik wie bei der eigenen Ablage, nur mit einer anderen Wurzel.
# **Wer in eine Gruppe gehoert, entscheidet die API** — der Agent kennt keine
# Mitgliedschaften und soll auch keine kennen. Er bekommt eine Kennung und
# liefert das Verzeichnis dazu.

def _group_base(group_id: str):
    try:
        return shared_store.group_root(group_id)
    except shared_store.SharedError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@app.get("/groupfiles/{group_id}", dependencies=[Depends(require_token)])
def group_list(group_id: str, path: str = "") -> dict[str, Any]:
    return _shared(shared_store.listing, path, _group_base(group_id))


@app.post("/groupfiles/{group_id}/upload", dependencies=[Depends(require_token)])
async def group_upload(group_id: str, path: str = Form(default=""),
                       file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    return _shared(shared_store.save, path, file.filename or "datei", data,
                   _group_base(group_id))


@app.post("/groupfiles/{group_id}/dir", dependencies=[Depends(require_token)])
def group_mkdir(group_id: str, req: UserNameRequest) -> dict[str, Any]:
    return _shared(shared_store.make_dir, req.path, req.name, _group_base(group_id))


@app.delete("/groupfiles/{group_id}", dependencies=[Depends(require_token)])
def group_remove(group_id: str, path: str) -> dict[str, Any]:
    return _shared(shared_store.remove, path, _group_base(group_id))


@app.get("/groupfiles/{group_id}/file", dependencies=[Depends(require_token)])
def group_read(group_id: str, path: str) -> Response:
    name, data = _shared(shared_store.read, path, _group_base(group_id))
    return Response(
        content=data, media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# --- Geteilte Ordner (freigaben.py) --------------------------------------
#
# Wer welchen Ordner sehen und beschreiben darf, entscheidet die API. Der
# Agent bekommt Besitzer und Kennung und liefert das Verzeichnis dazu.

def _freigabe_basis(besitzer: str, kennung: str):
    try:
        return freigaben_ops.ordner(besitzer, kennung)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Keine gültige Kennung") from exc


@app.get("/freigaben/groessen", dependencies=[Depends(require_token)])
def freigaben_groessen() -> dict[str, int]:
    return freigaben_ops.groessen()


@app.delete("/freigaben/{besitzer}/{kennung}/ordner", dependencies=[Depends(require_token)])
def freigabe_loeschen(besitzer: str, kennung: str) -> dict[str, str]:
    try:
        freigaben_ops.loeschen(besitzer, kennung)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Keine gültige Kennung") from exc
    except OSError as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"Nicht gelöscht: {exc}") from exc
    return {"status": "geloescht"}


@app.get("/freigaben/{besitzer}/{kennung}", dependencies=[Depends(require_token)])
def freigabe_list(besitzer: str, kennung: str, path: str = "") -> dict[str, Any]:
    return _shared(shared_store.listing, path, _freigabe_basis(besitzer, kennung))


@app.post("/freigaben/{besitzer}/{kennung}/upload", dependencies=[Depends(require_token)])
async def freigabe_upload(besitzer: str, kennung: str, path: str = Form(default=""),
                          file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    return _shared(shared_store.save, path, file.filename or "datei", data,
                   _freigabe_basis(besitzer, kennung))


@app.post("/freigaben/{besitzer}/{kennung}/dir", dependencies=[Depends(require_token)])
def freigabe_mkdir(besitzer: str, kennung: str, req: UserNameRequest) -> dict[str, Any]:
    return _shared(shared_store.make_dir, req.path, req.name, _freigabe_basis(besitzer, kennung))


@app.delete("/freigaben/{besitzer}/{kennung}", dependencies=[Depends(require_token)])
def freigabe_remove(besitzer: str, kennung: str, path: str) -> dict[str, Any]:
    return _shared(shared_store.remove, path, _freigabe_basis(besitzer, kennung))


@app.get("/freigaben/{besitzer}/{kennung}/file", dependencies=[Depends(require_token)])
def freigabe_read(besitzer: str, kennung: str, path: str) -> Response:
    name, data = _shared(shared_store.read, path, _freigabe_basis(besitzer, kennung))
    return Response(
        content=data, media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


class FreigabenAbgleich(BaseModel):
    eintraege: list[dict[str, Any]] = []


@app.post("/containers/{cid}/freigaben", dependencies=[Depends(require_token)])
def container_freigaben(cid: str, req: FreigabenAbgleich) -> dict[str, str]:
    """Sofort: Ordner in einen laufenden oder pausierten Container hängen und
    entzogene aushängen. Ein angehaltener bekommt sie beim Fortsetzen."""
    client = dc()
    try:
        c = client.containers.get(cid)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")
    return {"ergebnis": freigaben_ops.abgleichen(client, c, req.eintraege)}


class RegistryRequest(BaseModel):
    url: str
    schema_version: str = "1.1"


@app.post("/registry/fetch", dependencies=[Depends(require_token)])
def registry_fetch(req: RegistryRequest) -> dict[str, Any]:
    """Liest den Katalog einer Kasm-Registry. Siehe registry.py."""
    try:
        return registry_reader.fetch(req.url, req.schema_version)
    except registry_reader.RegistryError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@app.get("/registry/icon", dependencies=[Depends(require_token)])
def registry_icon(url: str, base: str) -> Response:
    """Reicht ein Symbol der Registry durch. Siehe registry.icon."""
    try:
        raw, kind = registry_reader.icon(url, base)
    except registry_reader.RegistryError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return Response(content=raw, media_type=kind,
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/images/applications", dependencies=[Depends(require_token)])
def image_applications(ref: str) -> list[dict[str, Any]]:
    """Welche Anwendungen in diesem Image installiert sind.

    Gelesen aus den .desktop-Dateien des Images — siehe discover.py.
    """
    try:
        return discover.applications(ref)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@app.get("/images/packages", dependencies=[Depends(require_token)])
def image_packages(ref: str, names: str = "") -> list[dict[str, Any]]:
    """Kennt dieses Image diese Pakete? Siehe discover.check_packages."""
    wanted = [n.strip() for n in names.split(",") if n.strip()]
    try:
        return discover.check_packages(ref, wanted)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@app.get("/images/engine", dependencies=[Depends(require_token)])
def image_engine(ref: str) -> dict[str, str]:
    """Welche Streaming-Maschine bringt dieses Image mit?

    **Das Image sagt es selbst.** OTAs eigenes Basisimage setzt
    `SELKIES_HOME`; Images von Kasm tun das nicht. Gefragt wird nur die
    Konfiguration — kein Container, keine Sekunde Wartezeit.

    Warum ueberhaupt: Seit Selkies die Vorgabe ist, bekaeme ein Arbeitsplatz
    auf einem Kasm-Image sonst stillschweigend die falsche Maschine. Der
    Agent wartet dann neunzig Sekunden auf einen Port, den niemand oeffnet,
    und der Anwender sieht eine Sitzung, die nicht hochkommt — ohne einen
    Satz, der sagt warum.

    **Drei Antworten, nicht zwei.** Bis zum 2026-09-10 hiess es hier
    „Selkies oder sonst KasmVNC" — und damit meldete `coturn` KasmVNC, und
    `postgres` auch. Auf einer frischen Anlage liegen genau solche Abbilder,
    und die erste Meldung, die ein neuer Betreiber sah, war eine Unwahrheit
    ueber ein Abbild, das mit Arbeitsplaetzen nichts zu tun hat. Ein Abbild,
    das **keine** Maschine mitbringt, sagt das jetzt.
    """
    try:
        angaben = dc().images.get(ref).attrs
    except APIError:
        # Unbekanntes Image: Die Vorgabe entscheidet die API, nicht der Agent.
        return {"engine": ""}
    env = angaben.get("Config", {}).get("Env") or []
    namen = {e.split("=", 1)[0] for e in env}
    if "SELKIES_HOME" in namen:
        return {"engine": "selkies"}
    # Kasm-Images tragen ihren Weg in der Umgebung. Eines der drei genuegt:
    # `KASM_VNC_PATH` setzen die Workspace-Images, `KASMVNC_AUTO_RECOVER` und
    # `VNC_PORT` kommen aus dem Startskript ihres Basisimages.
    if namen & {"KASM_VNC_PATH", "KASMVNC_AUTO_RECOVER", "VNC_PORT"}:
        return {"engine": "kasmvnc"}
    return {"engine": "keine"}


_selkies_fassungen: dict[str, str] = {}


@app.get("/images/selkies", dependencies=[Depends(require_token)])
def image_selkies(ref: str) -> dict[str, str]:
    """Welches Selkies steckt in diesem Image? (Kapitel 20)

    `2.0.0-ota1` und so weiter, wenn das Paket ota-selkies installiert ist;
    `1.6.2` fuer ein von Hand eingerichtetes Selkies aus einem Basisimage vor
    dem 2026-10-07; leer, wenn keines da ist. Gefragt wird ein Wegwerf-Container
    ohne Netz, je Image nur einmal — ein Image aendert sich nicht.
    """
    client = dc()
    try:
        bild = client.images.get(ref)
    except APIError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Image {ref} gibt es hier nicht")
    if bild.id in _selkies_fassungen:
        return {"fassung": _selkies_fassungen[bild.id]}
    try:
        aus = client.containers.run(
            bild.id, entrypoint=["sh", "-c",
                "dpkg-query -W -f='${Version}' ota-selkies 2>/dev/null"
                " || { [ -x /opt/selkies/bin/selkies-gstreamer ] && echo 1.6.2; } || true"],
            user="0", network_disabled=True, remove=True, stdout=True, stderr=False)
        fassung = aus.decode(errors="replace").strip()
    except (APIError, docker.errors.ContainerError) as exc:
        log.warning("Selkies-Fassung von %s nicht lesbar: %s", ref, exc)
        return {"fassung": ""}
    _selkies_fassungen[bild.id] = fassung
    return {"fassung": fassung}


@app.get("/images", dependencies=[Depends(require_token)])
def list_images() -> list[dict[str, Any]]:
    out = []
    for img in dc().images.list():
        for tag in img.tags:
            out.append({"ref": tag, "size_bytes": img.attrs.get("Size", 0)})
    return sorted(out, key=lambda i: i["ref"])


def _daten_mounts(daten: dict[str, Any], profil: str, heimat: str) -> list:
    """Persistenz „daten": die Datenordner aus dem gemeinsamen Zuhause.

    Der Arbeitsplatz hat sein eigenes Zuhause (Einstellungen, Browser- und
    IDE-Profil, Sockets) und sieht darin `Desktop`, `Documents` … aus dem
    Zuhause, das alle seine Arbeitsplaetze teilen. So laufen mehrere
    gleichzeitig, ohne sich ueber Sperrdateien in die Quere zu kommen.

    **Beide Seiten werden vorher angelegt und gehoeren 1000.** Fehlt das Ziel
    im eigenen Zuhause, legt Docker es an — als root, und der Nutzer koennte
    in seinem eigenen Desktop nichts ablegen. Fehlt die Quelle, verweigert
    Docker den Start.

    Der Pfad kommt von der API, wird hier aber trotzdem geprueft: Er muss im
    Profilbaum liegen, und kein Ordner darf hinausfuehren — auch nicht ueber
    einen Verweis, den jemand im Zuhause angelegt hat.
    """
    if not daten or not profil:
        return []
    wurzel = os.path.realpath(os.environ.get("OTA_PROFILES_ROOT", "/srv/ota/profiles"))
    gemeinsam = os.path.realpath(str(daten.get("pfad") or ""))
    if not gemeinsam.startswith(wurzel + os.sep):
        log.warning("Datenordner: %s liegt nicht unter %s — nichts eingehaengt",
                    gemeinsam, wurzel)
        return []
    _ensure_profile(gemeinsam)
    profil = os.path.realpath(profil)
    mounts = []
    for name in daten.get("ordner") or []:
        rel = str(name).strip().strip("/")
        teile = rel.split("/")
        if not rel or ".." in teile or "." in teile or "" in teile:
            continue
        quelle = os.path.join(gemeinsam, rel)
        ziel = os.path.join(profil, rel)
        # Kein Verweis auf dem Weg: Er koennte aus dem Profilbaum fuehren.
        if os.path.realpath(quelle) != quelle or os.path.realpath(ziel) != ziel:
            log.warning("Datenordner %s: Verweis im Weg — uebersprungen", rel)
            continue
        try:
            for pfad, basis in ((quelle, gemeinsam), (ziel, profil)):
                os.makedirs(pfad, exist_ok=True)
                # Jede Stufe unterhalb der Basis, nicht nur die letzte.
                stufe = pfad
                while stufe != basis and stufe.startswith(basis):
                    os.chown(stufe, 1000, 1000)
                    stufe = os.path.dirname(stufe)
        except OSError as exc:
            log.warning("Datenordner %s nicht anlegbar: %s", rel, exc)
            continue
        mounts.append(docker.types.Mount(
            target=f"{heimat}/{rel}", source=quelle, type="bind",
        ))
    return mounts


def _ensure_profile(path: str) -> None:
    """Legt das Profilverzeichnis an, setzt UID/GID 1000 und haelt es eng.

    Die Images laufen als Nutzer 1000. Ohne den Eigentuemerwechsel kann der
    Container in sein eigenes Home nicht schreiben.

    **0700, nicht 0755.** Ein Zuhause enthaelt Browser-Profile samt
    Anmeldedaten, SSH- und GPG-Schluessel, Dokumente. Bis zum 2026-09-04
    standen manche davon auf 0755 und zwei sogar auf 0777 — auf dem Wirt fuer
    jeden lesbar, zwei davon fuer jeden beschreibbar (`security.md`, M2). Im
    Container aendert das nichts: Dort laeuft alles als 1000, und dem gehoert
    es.

    Die Wurzel darueber gehoert root und steht ebenfalls auf 0700; der
    Docker-Daemon haengt die Verzeichnisse als root ein und braucht das nicht.
    """
    if not path:
        return
    os.makedirs(path, exist_ok=True)
    try:
        os.chown(path, 1000, 1000)
        os.chmod(path, 0o700)
    except (PermissionError, OSError):
        pass
    try:
        wurzel = os.environ.get("OTA_PROFILES_ROOT", "/srv/ota/profiles")
        os.chmod(wurzel, 0o700)
    except (PermissionError, OSError, FileNotFoundError):
        pass


# Was die API zuletzt gesetzt hat.
#
# **Auf Platte, nicht nur im Speicher.** Gemessen am 2026-09-04: Nach einem
# Neustart des Agents war die Liste leer, der naechste Abgleich schickte einen
# Satz ohne Weiterleitungen, und eine bestehende Portfreigabe verschwand
# stillschweigend aus dem Router — waehrend sie in der Datenbank und in der
# Oberflaeche weiter stand. Dieselbe Falle wie bei der Anbindung des Routers:
# Was nur im Speicher steht, geht genau dann verloren, wenn es darauf ankommt.
VERWALTUNG_DATEI = os.path.join(RUNTIME_ROOT, "firewall-verwaltung.json")
_globale_freigaben: list[dict] = []
_weiterleitungen: list[dict] = []
# KI-Server, deren Verkehr der Durchgang abfängt (ota-ki). Leer: aus.
_ki_ziele: list[dict] = []


def _verwaltung_laden() -> None:
    global _globale_freigaben, _weiterleitungen, _ki_ziele
    try:
        with open(VERWALTUNG_DATEI, encoding="utf-8") as fh:
            daten = json.load(fh)
        _globale_freigaben = daten.get("freigaben", [])
        _weiterleitungen = daten.get("weiterleitungen", [])
        _ki_ziele = daten.get("ki_ziele", [])
        log.info("Firewall-Verwaltung gelesen: %d Freigaben, %d Weiterleitungen",
                 len(_globale_freigaben), len(_weiterleitungen))
    except (OSError, ValueError):
        pass


def _verwaltung_speichern() -> None:
    try:
        os.makedirs(RUNTIME_ROOT, exist_ok=True)
        with open(VERWALTUNG_DATEI, "w", encoding="utf-8") as fh:
            json.dump({"freigaben": _globale_freigaben,
                       "weiterleitungen": _weiterleitungen,
                       "ki_ziele": _ki_ziele}, fh)
    except OSError as exc:
        log.warning("Firewall-Verwaltung nicht speicherbar: %s", exc)


class GlobalIn(BaseModel):
    freigaben: list[dict] = []
    weiterleitungen: list[dict] = []
    ki_ziele: list[dict] = []


@app.put("/firewall/global", dependencies=[Depends(require_token)])
def firewall_global(body: GlobalIn) -> dict:
    """Globale Freigaben und Portweiterleitungen setzen — der ganze Satz."""
    global _globale_freigaben, _weiterleitungen, _ki_ziele
    _globale_freigaben = body.freigaben
    _weiterleitungen = body.weiterleitungen
    _ki_ziele = body.ki_ziele
    _verwaltung_speichern()
    return _firewall_abgleich()


def _weiterleitungen_aufloesen(client) -> list[dict]:
    """Aus `session_id` die Adresse machen, die gerade gilt."""
    nach_sitzung = {n["session_id"]: n for n in netz_ops.sitzungsnetze(client)}
    raus = []
    for w in _weiterleitungen:
        netz = nach_sitzung.get(w.get("session_id", ""))
        if not netz or not netz.get("adresse"):
            continue
        raus.append({"aussen": w["aussen"], "innen": w["innen"],
                     "ziel": netz["adresse"], "protokoll": w.get("protokoll", "tcp")})
    return raus


def _firewall_start() -> None:
    """Einmal abgleichen, was die API gesetzt hat (`_verwaltung_laden` lief
    schon beim Start). Im Hintergrund, siehe `_lifespan`."""
    beginn = time.monotonic()
    try:
        log.info("Firewall beim Start: %s (%.0f s)", _firewall_abgleich(), time.monotonic() - beginn)
    except Exception as exc:  # noqa: BLE001
        log.error("Firewall-Abgleich beim Start fehlgeschlagen: %s", exc)


@app.get("/firewall/grundregeln", dependencies=[Depends(require_token)])
def firewall_grundregeln() -> dict:
    """Was jede Sitzung erreichen darf, damit OTA funktioniert — fuer die Oberflaeche."""
    return {"regeln": _grundregeln()}


@app.get("/firewall/uebersicht", dependencies=[Depends(require_token)])
def firewall_uebersicht() -> dict:
    """Welche Sitzung unter welcher Adresse laeuft — samt Zaehlern."""
    client = dc()
    netze = [{"session_id": n["session_id"], "subnetz": n["subnetz"],
              "adresse": n["adresse"]} for n in netz_ops.sitzungsnetze(client)]
    zaehler = {}
    try:
        zaehler = fwclient.zaehler().get("sitzungen", {})
    except (OSError, RuntimeError):
        pass
    return {"netze": netze, "zaehler": zaehler}


def _firewall_abgleich(client=None) -> dict:
    """Den gewuenschten Gesamtzustand an den Firewall-Dienst schicken.

    **Gesamtzustand, nicht Einzelaenderung.** Ein verlorener Aufruf faellt bei
    Einzelbefehlen niemandem auf: Es geht nichts kaputt, es bleibt nur etwas
    offen. Hier heilt sich das beim naechsten Abgleich von selbst.

    Die Wahrheit steht dabei in Docker und nicht im Speicher dieses Prozesses —
    jedes Sitzungsnetz traegt sein Profil als Beschriftung. Ein Neustart des
    Agents verliert damit nichts.
    """
    client = client or dc()
    # Erst die Anbindung, dann die Regeln. Ein Router, der nicht im Netz
    # haengt, kann noch so gute Regeln haben.
    #
    # Und **vor** der Frage, ob der Router antwortet: Liegt er, weil ihm
    # jemand seine Adresse genommen hat, bringt ihn genau dieser Schritt
    # wieder hoch (`netz.router_wiederbeleben`). Stand sie dahinter, blieb er
    # liegen, weil er lag.
    netz_ops.anbindung_sichern(client)
    try:
        from . import ki as ki_ops
        ki_ops.durchgang_nachziehen(client)
    except Exception as exc:  # noqa: BLE001 — der Durchgang darf den Abgleich nicht kippen
        log.warning("KI-Durchgang nicht nachgezogen: %s", exc)
    try:
        git_dienst.anmeldeweg(client)
    except (APIError, NotFound) as exc:
        log.warning("OTA-Git: Anmeldeweg nicht nachgezogen: %s", exc)
    if not fwclient.erreichbar():
        log.warning("Firewall-Dienst nicht erreichbar (%s) — Regeln unveraendert",
                    fwclient.SOCKET)
        return {"status": "kein Dienst"}

    sitzungen = [{
        "subnetz": n["subnetz"],
        "gateway": n["gateway"],
        "sandbox": n["sandbox"],
        "stufe": n["stufe"],
        "freigaben": n["freigaben"],
        "namen": n["namen"],
        "session_id": n["session_id"],
    } for n in netz_ops.sitzungsnetze(client)]

    zustand = {
        "sitzungen": sitzungen,
        "grundfreigaben": _grundfreigaben(),
        # Was fuer **alle** Arbeitsplaetze gilt, an einer Stelle gepflegt.
        # Die API reicht es durch; der Agent haelt es nicht vor.
        "global_": _globale_freigaben,
        # Die API kennt die Sitzung, aber nicht ihre Adresse — die weiss nur
        # Docker. Hier wird aus „Sitzung X, Port 8080" ein Ziel.
        "weiterleitungen": _weiterleitungen_aufloesen(client),
        # Adressen, die der Router auf dem Weg nach draussen umbiegt —
        # hinter einer NAT die veroeffentlichte des TURN-Dienstes.
        "umleitungen": _umleitungen(),
        # Der KI-Durchgang (ota-ki): wessen Verkehr er abfängt.
        "ki_ziele": _ki_ziele,
    }
    try:
        return fwclient.regelwerk_setzen(zustand)
    except (OSError, RuntimeError) as exc:
        log.error("Firewall-Abgleich fehlgeschlagen: %s", exc)
        return {"status": "fehlgeschlagen", "fehler": str(exc)}


@app.put("/ki/konfig", dependencies=[Depends(require_token)])
def ki_konfig(body: dict) -> dict:
    """Die Konfiguration des KI-Durchgangs (ki.py)."""
    from . import ki
    return ki.konfig_setzen(body)


@app.get("/ki/spool", dependencies=[Depends(require_token)])
def ki_spool() -> dict:
    from . import ki
    return ki.spool_lesen()


@app.delete("/ki/spool/{name}", dependencies=[Depends(require_token)])
def ki_spool_weg(name: str) -> dict:
    from . import ki
    return ki.spool_loeschen(name)


@app.get("/ki/status", dependencies=[Depends(require_token)])
def ki_status() -> dict:
    """Wie es dem Durchgang geht — aus seiner eigenen Meldung und aus der
    Firewall (ob die Umleitung steht)."""
    from . import ki
    raus: dict = {"durchgang": ki.status()}
    try:
        raus["firewall"] = fwclient.zustand().get("ki", {})
    except (OSError, RuntimeError) as exc:
        raus["firewall"] = {"fehler": str(exc)}
    return raus


@app.get("/firewall", dependencies=[Depends(require_token)])
def firewall_zustand() -> dict:
    """Was die Firewall gerade durchsetzt — fuer die Oberflaeche und die Pruefreihe."""
    try:
        zustand = fwclient.zustand()
    except (OSError, RuntimeError) as exc:
        return {"erreichbar": False, "fehler": str(exc)}
    return {"erreichbar": True, **zustand}


@app.post("/firewall/abgleich", dependencies=[Depends(require_token)])
def firewall_abgleich() -> dict:
    return _firewall_abgleich()


# --------------------------------------------------------------------------
# Startprotokoll und Fortschritt
# --------------------------------------------------------------------------
#
# Anlass war der 2026-10-27: Root-Arbeitsplaetze starteten in der Produktion
# „recht lange", auf dem Testwirt aber in drei Sekunden. Wo die Zeit blieb,
# stand nirgends. Jetzt steht je Start eine Zeile im Protokoll:
#
#   Start ota-s-1c25cbce-e5e in 41.3 s: netz 0.3 · container 0.4 · … · desktop 3.1
#
# Und die API fragt waehrenddessen den laufenden Schritt ab, fuer den Balken
# auf der Startseite.

_fortschritt: dict[str, dict[str, Any]] = {}


class _Startlauf:
    """Die Schritte eines Starts oder Fortsetzens, mit ihrer Dauer."""

    def __init__(self, sid: str, art: str, name: str) -> None:
        jetzt = time.monotonic()
        # Liegengebliebene Eintraege (ein Start, der mit einer Ausnahme
        # endete) nach einer Viertelstunde weg.
        for alt in [k for k, v in _fortschritt.items() if jetzt - v["beginn"] > 900]:
            _fortschritt.pop(alt, None)
        self.sid, self.art, self.name = sid, art, name
        self.beginn = self.seit = jetzt
        self.schritte: list[tuple[str, float]] = []
        self.aktuell = ""

    def schritt(self, name: str) -> None:
        jetzt = time.monotonic()
        if self.aktuell:
            self.schritte.append((self.aktuell, jetzt - self.seit))
        self.aktuell, self.seit = name, jetzt
        if self.sid:
            _fortschritt[self.sid] = {"schritt": name, "seit": jetzt, "beginn": self.beginn}

    def ende(self) -> None:
        self.schritt("")
        _fortschritt.pop(self.sid, None)
        log.info("%s %s in %.1f s: %s", self.art, self.name,
                 time.monotonic() - self.beginn,
                 " · ".join(f"{n} {d:.1f}" for n, d in self.schritte))


@app.get("/fortschritt/{sid}", dependencies=[Depends(require_token)])
def fortschritt(sid: str) -> dict[str, Any]:
    """Der laufende Schritt eines Starts. Leer, wenn keiner laeuft."""
    eintrag = _fortschritt.get(sid)
    if not eintrag:
        return {"schritt": ""}
    return {"schritt": eintrag["schritt"],
            "sekunden": round(time.monotonic() - eintrag["seit"], 1)}


@app.post("/containers", dependencies=[Depends(require_token)])
def start_container(req: StartRequest) -> dict[str, Any]:
    client = dc_start()
    lauf = _Startlauf(req.session_id, "Start", f"ota-s-{req.session_id[:12]}")
    lauf.schritt("image")

    try:
        client.images.get(req.image)
    except ImageNotFound:
        # Aus der eigenen Registry nachholen, statt abzulehnen. Das ist der
        # Punkt, an dem sich die Registry auszahlt: Ein Host, der ein Golden
        # Image nie gebaut hat, kann es trotzdem starten.
        if not _fetch_from_registry(client, req.image):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Das Image {req.image} liegt nicht auf diesem Host und ist "
                "auch nicht in der Registry. Hole es unter Verwaltung → Images.",
            )

    env = dict(req.env)
    # Der Firmenproxy, falls es einen gibt. Leer heisst: keiner, und dann steht
    # auch nichts im Container.
    #
    # **Warum ueberhaupt in der Sitzung:** Dort installieren Anwender Software
    # nach — `apt`, `pip`, ein Browser, der eine Erweiterung holt. Ohne diese
    # Variablen scheitert das mit einem Zeitablauf, und der Grund steht
    # nirgends. Klein und gross geschrieben, weil sich die Werkzeuge nicht
    # einig sind: `curl` liest `http_proxy`, viele Java-Programme `HTTP_PROXY`.
    for name, wert in (("HTTP_PROXY", PROXY_HTTP), ("HTTPS_PROXY", PROXY_HTTPS),
                       ("NO_PROXY", PROXY_OHNE)):
        if wert:
            env.setdefault(name, wert)
            env.setdefault(name.lower(), wert)

    env.setdefault("VNC_PW", req.vnc_secret)
    # **Auch der Name, nicht nur das Passwort.** Aus `Template.vnc_user` baut
    # die API den Basic-Auth-Header, den Traefik der Sitzung voranstellt — im
    # Container kam der Name aber nie an. Solange dort `kasm_user`
    # festgeschrieben stand, fiel das nicht auf; ein Image, das einen anderen
    # Namen erwartet, antwortet mit 401, und in der Oberflaeche steht nur eine
    # leere Seite. Wer die Spalte umstellte, sperrte sich lautlos aus.
    env.setdefault("VNC_USER", req.vnc_user)
    # Der Anmeldename, nur damit der Container einen lesbaren Verweis auf das
    # Zuhause legen kann (`/home/<name>` -> `/home/ota`). Ueber den Pfad
    # entscheidet er nicht — der steht im Image. Aendert sich der Name, wandert
    # der Verweis und sonst nichts.
    if req.shelf_name:
        env.setdefault("OTA_LOGIN", req.shelf_name)
    # Die Betriebsart. Der Container richtet sich danach ein: Ein Arbeitsplatz
    # bekommt den ganzen Schreibtisch, eine einzelne Anwendung nur einen
    # Fenstermanager. Bisher wusste er es nicht und startete immer XFCE —
    # hinter einer einzelnen Anwendung ist das Ballast, den niemand bedient,
    # und auf einer Maschine ohne GPU kostet der Compositor Rechenzeit, die
    # der Kodierer besser gebrauchen kann.
    env.setdefault("OTA_MODE", req.mode)
    env.setdefault("VNC_VIEW_ONLY_PW", secrets.token_urlsafe(16))
    # Ohne Verzoegerung zwischen Zwischenablage-Aktionen (plan.md §10.1).
    env.setdefault("VNCOPTIONS", "-PreferBandwidth -DynamicQualityMin=4 "
                                 "-DynamicQualityMax=7 -DLP_ClipDelay=0")

    # Wohin das Zuhause gehoert, sagt das Image. Siehe _heimat_aus_env.
    heimat = _heimat_image(client, req.image)

    # LXCFS: free, htop und uptime zeigen den Arbeitsplatz, nicht den Wirt
    # (lxcfs.py). Nur, wenn es auf dem Wirt läuft.
    mounts = list(lxcfs_ops.docker_mounts())
    if req.mode == "workspace":
        # Siehe WORKSPACE_STARTUP: Das geerbte Startskript wuerde die
        # Anwendung des Basisimages im Drei-Sekunden-Takt neu starten.
        try:
            mounts.append(docker.types.Mount(
                target="/dockerstartup/custom_startup.sh",
                source=_workspace_startup_file(),
                type="bind", read_only=True,
            ))
        except OSError as exc:
            log.warning("Arbeitsplatz-Startskript nicht ablegbar: %s", exc)

    # **Vor** dem Start feststellen, ob das Zuhause noch unbenutzt ist.
    # Danach ist die Frage nicht mehr zu beantworten: Der Container schreibt
    # in den ersten Sekunden hinein.
    frisches_zuhause = skeleton_ops.is_empty(req.profile_path)

    if req.profile_path:
        _ensure_profile(req.profile_path)
        # Der Verweis unter dem Namen, damit im Dateisystem jemand etwas
        # findet. Er zeigt auf das Verzeichnis der Kennung und wandert beim
        # Umbenennen mit — das Verzeichnis bleibt, wo es ist.
        shared_store.verweis_setzen(Path(req.profile_path).parent, req.shelf_name)
        mounts.append(docker.types.Mount(
            target=heimat, source=req.profile_path, type="bind",
        ))
        # Nach dem Zuhause: Docker haengt in der Reihenfolge der Liste ein,
        # und ein Ordner darin muss auf dem schon eingehaengten Zuhause liegen.
        mounts.extend(_daten_mounts(req.daten, req.profile_path, heimat))

    # Die gemeinsame Ablage, nur lesbar. Sie haengt **nicht** im Home: Ein
    # Verzeichnis, das der Nutzer nicht beschreiben kann, mitten in seinem
    # eigenen Zuhause verwirrt mehr, als es hilft. Statt dessen ein eigener
    # Ort und ein Verweis darauf (siehe _link_shared).
    if os.path.isdir(SHARED_ROOT):
        mounts.append(docker.types.Mount(
            target=SHARED_MOUNT, source=SHARED_ROOT, type="bind", read_only=True,
        ))

    # Die eigene Ablage, beschreibbar. Sie liegt aus demselben Grund neben dem
    # Home und nicht darin: Was der Browser sieht und was der Container sieht,
    # soll derselbe Ort sein — und der soll sich beim Sichern des Profils
    # nicht doppelt wiederfinden.
    # Die Gruppenlaufwerke. Welche das sind, entscheidet die API beim Start —
    # der Agent kennt keine Mitgliedschaften. Wer waehrend einer laufenden
    # Session aus einer Gruppe faellt, behaelt sie bis zum naechsten Start;
    # das ist eine bewusste Entscheidung (auth-roadmap.md).
    for gruppe in req.group_shelves:
        kennung = str(gruppe.get("id", ""))
        name = str(gruppe.get("name", "")).strip()
        if not kennung or not name:
            continue
        try:
            ziel = shared_store.group_root(kennung)
        except shared_store.SharedError as exc:
            log.warning("Gruppenlaufwerk %s nicht einhaengbar: %s", name, exc)
            continue
        # Der Einhaengepunkt traegt den **Namen**, das Verzeichnis die
        # Kennung. Wird die Gruppe umbenannt, heisst der Ordner im Container
        # ab dem naechsten Start anders — die Daten bleiben, wo sie sind.
        sicher = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")[:64]
        if not sicher:
            continue
        mounts.append(docker.types.Mount(
            target=f"{GROUPFILES_MOUNT}/{sicher}", source=str(ziel), type="bind",
        ))
        shared_store.verweis_setzen(ziel, sicher)

    if req.shelf_user:
        try:
            ablage = shared_store.user_root(req.shelf_user)
            mounts.append(docker.types.Mount(
                target=USERFILES_MOUNT, source=str(ablage), type="bind",
            ))
            shared_store.verweis_setzen(ablage, req.shelf_name)
        except shared_store.SharedError as exc:
            log.warning("Eigene Ablage fuer %s nicht einhaengbar: %s",
                        req.shelf_user, exc)

    # --- Selkies 1.6.2: der Medienstrom geht nicht durch Traefik ----------
    #
    # **Nur noch fuer Golden Images auf dem alten Basisimage.** Selkies 2.0
    # (Basisimage ab 2026-10-07) uebertraegt alles ueber WebSockets durch
    # Traefik und liest keinen dieser Werte. Sie bleiben, solange Images mit
    # 1.6.2 im Umlauf sind; schaden tun sie dem neuen Weg nicht.
    #
    # KasmVNC schickt alles durch den einen HTTPS-Weg. Selkies 1.6.2 überträgt das
    # Bild als WebRTC über UDP, und dafür braucht es einen Weg vom Browser zum
    # Container, den Traefik nicht kennt. Vermittelt wird über den TURN-Dienst
    # **aus dem Stack** (`deploy/docker-compose.yml`, Dienst `turn`).
    #
    # Hier steht deshalb nichts mehr über Ports. Der erste Anlauf liess einen
    # eigenen TURN im Session-Container laufen und reichte dessen Ports nach
    # aussen durch — das kann nicht funktionieren: Hinter einer Docker-Bridge
    # meldet TURN die Adresse des Hosts als Relay, verschickt die Pakete aber
    # mit der Container-Adresse als Absender. Gemessen mit
    # `scripts/pruef-turn.py`; die Begründung steht beim Dienst `turn`.
    #
    # Dass die Portvergabe damit wegfällt, ist der Nebengewinn: Es laufen
    # jetzt beliebig viele Selkies-Sitzungen je Host statt genau einer.
    ports: dict[str, Any] = {}
    if req.engine == "selkies":
        turn_host = _wirt(os.environ.get("OTA_TURN_HOST", ""))
        turn_secret = os.environ.get("OTA_TURN_SECRET", "")
        if not turn_host or not turn_secret:
            log.info("OTA_TURN_HOST oder OTA_TURN_SECRET fehlt — Images mit "
                     "Selkies 1.6.2 bleiben damit schwarz, 2.0 braucht es nicht")
        # Fuer die Bildschirme je Anwendung, die das Skript aus `apps.py`
        # im Container aufmacht (`_tastatur_setzen`).
        if TASTATUR:
            env.setdefault("OTA_KEYBOARD_LAYOUT", TASTATUR)
        if TASTATUR_VARIANTE:
            env.setdefault("OTA_KEYBOARD_VARIANT", TASTATUR_VARIANTE)
        env.setdefault("SELKIES_TURN_HOST", turn_host)
        env.setdefault("SELKIES_TURN_PORT",
                       os.environ.get("OTA_TURN_PORT", "3478"))
        env.setdefault("SELKIES_TURN_SHARED_SECRET", turn_secret)
        # UDP oder TCP zwischen Browser und TURN.
        #
        # UDP ist der Normalfall und der schnellere Weg. TCP ist die Antwort
        # auf Netze mit kleiner Paketgroesse: Ein WebRTC-Strom rechnet mit
        # rund 1400 Byte je Paket, und wo weniger durchpasst — ein VPN mit
        # MTU 1000 etwa — wird jedes groessere Paket zerlegt. Fragmente
        # ueberleben eine NAT selten, und dann scheitert schon der
        # DTLS-Handschlag, ohne dass irgendwo ein Fehler steht. Ueber TCP
        # liegt alles in einem Strom, der sich der Pfadgroesse selbst anpasst.
        env.setdefault("SELKIES_TURN_PROTOCOL",
                       os.environ.get("OTA_TURN_PROTOCOL", "udp"))
        # Darf der Browser auch direkt, oder muss alles ueber TURN?
        #
        # "all" ist die Vorgabe und der schnellere Weg. "relay" ist die
        # Antwort auf Netze mit kleiner Paketgroesse: Chrome verschickt
        # seinen DTLS-Handschlag mit fest 1200 Byte und passt sich einer
        # kleineren Pfadgroesse nicht an — durch einen Tunnel mit MTU 1000
        # kommt er nie an, waehrend die kleinen ICE-Pakete durchgehen. Nur
        # ueber TURN (und dort ueber TCP) stellt sich die Frage nicht mehr.
        env.setdefault("SELKIES_ICE_TRANSPORT_POLICY",
                       os.environ.get("OTA_TURN_ICE_POLICY", "all"))
        # Auch STUN auf den eigenen Server. Selkies fragt sonst
        # `stun.l.google.com` — im Firmennetz ein Weg nach draussen, den
        # niemand bestellt hat, und ohne Internet bleibt die Sitzung hängen.
        env.setdefault("SELKIES_STUN_HOST", turn_host)
        env.setdefault("SELKIES_STUN_PORT",
                       os.environ.get("OTA_TURN_PORT", "3478"))

    # --- Root-Arbeitsplatz -------------------------------------------------
    #
    # Nur unter Sysbox. Dort ist root im Container auf dem Wirt ein
    # unprivilegierter Nutzer (gemessen am 2026-10-06: UID 0 -> 296608), und
    # `dockerd` laeuft ohne `--privileged`. Unter `runc` braeuchte derselbe
    # Container `--privileged` — deshalb wird hier abgelehnt statt
    # zurueckgefallen, wenn Sysbox fehlt.
    ist_root = req.klasse == "root"
    start_als = None
    if ist_root:
        _sysbox_pruefen(client)
        # **Als root starten, wenn das Image fuer diese Klasse gebaut ist.** Sein
        # Startskript startet `dockerd` und wechselt danach selbst auf 1000.
        # Ein Golden Image darauf trug bis zum 2026-10-07 `USER 1000` (der
        # Bildbauer schrieb es fest ans Ende) und starb nach 30 Sekunden mit
        # Exit 127. Das Kennzeichen erbt jedes Golden Image vom Root-Image;
        # andere Images (ohne Kennzeichen) behalten ihren Nutzer.
        try:
            kennzeichen = (client.images.get(req.image).attrs.get("Config") or {}).get("Labels") or {}
        except APIError:
            kennzeichen = {}
        if kennzeichen.get("ota.klasse") == "root":
            start_als = "0"
        env["OTA_DOCKER"] = "1"
        # Images und Container des Nutzers. Ein benanntes Volume und nicht die
        # Schicht des Containers: messbar, beim Einfrieren und Sichern von
        # selbst aussen vor, und beim Loeschen gezielt mit weg.
        mounts.append(docker.types.Mount(
            target="/var/lib/docker", source=_docker_volume(client, req.session_id),
            type="volume",
        ))
        # Die Anlagenwerte von jetzt — beim Fortsetzen neu geschrieben.
        mounts.append(docker.types.Mount(
            target="/etc/ota/umgebung.sh", source=_umgebung_schreiben(req.session_id),
            type="bind", read_only=True,
        ))

    # **Erst das Netz, dann die Regeln, dann der Container.** Die Reihenfolge
    # ist nicht beliebig: Die Grundsperre im Firewall-Dienst gilt fuer den
    # ganzen Bereich, ein neues Netz ist also von seiner ersten Sekunde an
    # dicht. Erst der Abgleich macht die Freigaben dieser Sitzung auf.
    # **Erst das Netz, dann der Router, dann der Arbeitsplatz.** Die
    # Reihenfolge ist nicht beliebig: Das Netz ist `internal`, ohne Router
    # gibt es darin keinen Weg — und ohne Regelwerk soll es auch keinen geben.
    lauf.schritt("netz")
    sitzungsnetz, subnetz = netz_ops.netz_anlegen(
        client, req.session_id, req.netzprofil, req.subnetz)
    router = netz_ops.router_verbinden(client, sitzungsnetz, subnetz)
    if ist_root:
        # Fuer den `dockerd` im Arbeitsplatz: Seine Container fragen den Router
        # als DNS (root_startup.sh). Die Standardroute, aus der er ihn sonst
        # laese, setzt der Router erst nach dem Start.
        env["OTA_ROUTER"] = router
    platz = netz_ops.platz_adresse(subnetz)
    log.info("Sitzungsnetz %s (%s): Router %s, Arbeitsplatz %s, Profil %s",
             sitzungsnetz, subnetz, router, platz,
             req.netzprofil.get("stufe", "internet"))

    # **Der eigene Resolver, nicht irgendeiner.** Er laeuft im Router; ein
    # anderer ist aus einem `internal`-Netz gar nicht erreichbar. Freigaben
    # nach Namen funktionieren nur, wenn Freigabe und Verbindung aus derselben
    # Auskunft stammen — deshalb beantwortet er sie.
    dns = [router] if fwclient.erreichbar() else None
    log.info("Sitzungsnetz %s (%s), Profil %s",
             sitzungsnetz, subnetz, req.netzprofil.get("stufe", "internet"))

    # Traefik muss wissen, ueber welches Netz er den Container erreicht — er
    # haengt in vielen und wuerde sonst irgendeines nehmen.
    beschriftung = dict(req.labels)
    beschriftung["traefik.docker.network"] = sitzungsnetz
    beschriftung["ota.klasse"] = req.klasse

    lauf.schritt("container")
    try:
        container = client.containers.run(
            req.image,
            detach=True,
            name=f"ota-s-{req.session_id[:12]}",
            environment=env,
            mounts=mounts,
            network=sitzungsnetz,
            networking_config=client.api.create_networking_config({
                sitzungsnetz: client.api.create_endpoint_config(ipv4_address=platz),
            }),
            ports=ports or None,
            labels=beschriftung,
            dns=dns,
            nano_cpus=_cpu_grenzen(req.cores)["NanoCpus"],
            cpu_shares=_cpu_grenzen(req.cores)["CpuShares"],
            mem_limit=req.memory_bytes,
            # Grosszuegig, weil Browser und Electron-Anwendungen sonst
            # unvermittelt abstuerzen.
            shm_size="1g",
            # Administratoren duerfen in ihrem Container root werden — sonst
            # koennten sie nichts nachinstallieren. Das kostet zwei Sperren:
            #
            #   no-new-privileges  verhindert *jede* Rechteerhoehung, auch die
            #       ueber setuid. Mit dieser Sperre laeuft `sudo` gar nicht an.
            #   cap_drop ALL       nimmt unter anderem SETUID und SETGID; ohne
            #       die kann sudo den Benutzer nicht wechseln.
            #
            # Fuer alle anderen bleibt beides scharf. Wer nicht administriert,
            # bekommt auch keinen Weg zu root.
            #
            # Kein SYS_ADMIN. Diese Faehigkeit stand hier vom ersten Tag an fuer
            # den Arbeitsplatz und war nie begruendet — sie erlaubt Mounts und
            # eigene Namespaces und ist damit praktisch gleichbedeutend mit
            # root. Sie neben `no-new-privileges` zu setzen und dann zu
            # behaupten, ein Nicht-Administrator komme nicht an root, war ein
            # Widerspruch. Der Verdacht war, dass Chrome und Electron sie fuer
            # ihre Sandbox brauchen; das stimmt nicht — die laufen ueber
            # `--no-sandbox`, erkannt an `chrome-sandbox` neben dem Programm.
            security_opt=[] if (req.elevated or ist_root) else ["no-new-privileges:true"],
            cap_drop=[] if (req.elevated or ist_root) else ["ALL"],
            # Root-Arbeitsplaetze unter Sysbox. Die Rechte oben gelten dort im
            # eigenen Benutzer-Namensraum, nicht auf dem Wirt.
            runtime="sysbox-runc" if ist_root else None,
            user=start_als,
            pids_limit=PIDS_GRENZE_ROOT if ist_root else PIDS_GRENZE,
            # Keine Speicherabbilder. dockerd vererbt `LimitCORE=infinity`,
            # und jedes abstuerzende Programm legte sonst ein `core.<pid>`
            # ins Zuhause — gemessen bis 4,3 GB, auf die Platzgrenze
            # angerechnet (siehe kerne.py).
            ulimits=[docker.types.Ulimit(name="core", soft=0, hard=0)],
            restart_policy={"Name": "no"},
            # Wie viel Protokoll dieser Container behalten darf.
            #
            # Ohne diese Zeilen schreibt Docker ohne jede Grenze. Ein
            # Arbeitsplatz ist dabei der gespraechigste Container ueberhaupt:
            # X-Server, Fenstermanager und jede Anwendung schreiben nach
            # stdout, eine einzige Anwendung in einer Absturzschleife fuellt
            # die Platte des Wirts — und trifft damit **alle** Arbeitsplaetze,
            # nicht nur den eigenen.
            #
            # Dieselben Werte wie im Stack (docker-compose.yml, `x-protokoll`).
            log_config={"Type": "json-file",
                        "Config": {"max-size": LOG_MAX_SIZE,
                                   "max-file": LOG_MAX_FILE}},
        )
    except APIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Docker meldet: {exc}") from exc

    # Traefik muss hinein, damit ein Bild ankommt — aber **nur** Traefik, und
    # nur in dieses eine Netz. Frueher hingen alle Sitzungen gemeinsam in
    # `ota_public`; genau das war Befund H2.
    lauf.schritt("einrichten")
    netz_ops.traefik_verbinden(client, sitzungsnetz, subnetz)
    # Jetzt erst: Regelwerk **und** Standardroute. Vorher hatte der
    # Arbeitsplatz keinen Weg — genau so soll es sein.
    _firewall_abgleich(client)

    if req.elevated:
        _elevate(container)

    # Der Proxy an die Stellen, die kein Programm aus der Umgebung liest.
    _proxy_einrichten(container)
    _repo_einrichten(container, req.repo)
    git_dienst.im_container(container, req.git, netz_ops.traefik_adresse(subnetz), _run_as_root)

    # Selkies hoert auf 8080, KasmVNC auf 6901.
    lauf.schritt("desktop")
    _wait_for_vnc(container, port=8080 if req.engine == "selkies" else 6901)
    lauf.schritt("ausstattung")
    if req.engine == "selkies":
        _tastatur_setzen(container)

    _grundausstattung(container, heimat)
    _werkzeuge(container)
    # Nach der Grundausstattung, vor dem Startskript: Continue findet seine
    # Konfiguration, sobald jemand den Editor oeffnet. Die Pakete kommen im
    # Hintergrund nach.
    ide_ai.im_container(container, req.ide_ai, heimat, _run_as_root)
    opencode_ops.im_container(container, req.opencode, heimat, netz_ops.traefik_adresse(subnetz),
                              _run_as_root)
    # Reihenfolge mit Absicht: erst das Skeleton, dann der Verweis auf die
    # Ablage, dann das Startskript. Das Skeleton legt den Grundstand; das
    # Skript darf ihn ueberschreiben, denn es ist das spezifischere Werkzeug.
    if req.template_slug:
        try:
            result = skeleton_ops.apply(
                container.id, req.template_slug, req.skeleton_enforce,
                fresh=frisches_zuhause, heim=heimat,
            )
            if result.get("kopiert"):
                log.info("Skeleton für %s angewandt (%s): %s", req.template_slug,
                         result.get("grund"), ", ".join(result["kopiert"]))
        except Exception as exc:  # noqa: BLE001 — nie den Start verhindern
            log.warning("Skeleton nicht angewandt: %s", exc)

    # Vor den Verweisen: ~/shares entsteht nur, wenn es /mnt/shares gibt.
    freigaben_ops.abgleichen(client, container, req.freigaben)
    _link_shared(container)
    # Einmal-Skripte zuerst: Sie richten ein, worauf das Startskript sich
    # danach verlassen darf.
    lauf.schritt("skripte")
    once = _run_once_scripts(container, req.once_scripts)
    if req.start_script.strip():
        _run_start_script(container, req.start_script)

    container.reload()
    lauf.ende()
    return {"container_id": container.id, "status": container.status, "once": once}


def _link_shared(container) -> None:
    """Legt Verweise auf die Ablagen ins Home.

    Die eigentlichen Einhaengepunkte liegen ausserhalb des Home: Ein
    unbeschreibbares Verzeichnis mitten in den eigenen Dateien verwirrt mehr,
    als es hilft — und die eigene Ablage soll beim Sichern des Profils nicht
    ein zweites Mal auftauchen. Findbar sollen beide trotzdem sein, deshalb
    die Verweise: „Gemeinsam", „Austausch" und — falls es welche gibt —
    „Gruppen".

    Nur wenn dort noch nichts liegt: Wer einen eigenen Ordner dieses Namens
    angelegt hat, behaelt ihn.
    """
    # Der zweite Teil raeumt auf. Wird die eigene Ablage in der Vorlage
    # abgeschaltet, bleibt sonst der Verweis von einem frueheren Start im
    # Zuhause stehen und zeigt ins Leere — das Zuhause ueberdauert ja. Entfernt
    # wird nur ein Symlink, der genau auf den Einhaengepunkt zeigt: Ein echter
    # Ordner dieses Namens gehoert dem Nutzer und wird nicht angefasst.
    script = (
        f'[ -d {SHARED_MOUNT} ] && [ ! -e "$HOME/Gemeinsam" ] '
        f'&& ln -s {SHARED_MOUNT} "$HOME/Gemeinsam"; '
        f'if [ -d {USERFILES_MOUNT} ]; then '
        f'  [ -e "$HOME/Austausch" ] || ln -s {USERFILES_MOUNT} "$HOME/Austausch"; '
        f'elif [ -L "$HOME/Austausch" ] '
        f'  && [ "$(readlink "$HOME/Austausch")" = "{USERFILES_MOUNT}" ]; then '
        f'  rm -f "$HOME/Austausch"; '
        f'fi; '
        # Dasselbe fuer die Gruppenlaufwerke, aber als **ein** Verweis auf das
        # Elternverzeichnis: Ein Verweis je Gruppe im Zuhause waere nach der
        # dritten Gruppe unuebersichtlich, und beim Verlassen einer Gruppe
        # bliebe er stehen und zeigte ins Leere.
        f'if [ -d {GROUPFILES_MOUNT} ] '
        f'  && [ -n "$(ls -A {GROUPFILES_MOUNT} 2>/dev/null)" ]; then '
        f'  [ -e "$HOME/Gruppen" ] || ln -s {GROUPFILES_MOUNT} "$HOME/Gruppen"; '
        f'elif [ -L "$HOME/Gruppen" ] '
        f'  && [ "$(readlink "$HOME/Gruppen")" = "{GROUPFILES_MOUNT}" ]; then '
        f'  rm -f "$HOME/Gruppen"; '
        f'fi; '
        # Die geteilten Ordner (freigaben.py). Der Verweis steht, solange die
        # Vorlage sie erlaubt, auch ohne Ordner: Sie können jederzeit kommen.
        f'if [ -d {freigaben_ops.MOUNT} ]; then '
        f'  [ -e "$HOME/shares" ] || ln -s {freigaben_ops.MOUNT} "$HOME/shares"; '
        f'elif [ -L "$HOME/shares" ] '
        f'  && [ "$(readlink "$HOME/shares")" = "{freigaben_ops.MOUNT}" ]; then '
        f'  rm -f "$HOME/shares"; '
        f'fi; '
        'exit 0'
    )
    try:
        container.exec_run(["bash", "-lc", script], user="1000")
    except APIError as exc:
        log.warning("Verweis auf die Ablage nicht angelegt: %s", exc)


def _run_once_scripts(container, scripts: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Fuehrt die Einmal-Skripte aus und berichtet, was dabei herauskam.

    Der Unterschied zum Startskript ist nicht die Technik, sondern die
    Buchfuehrung: Ein Startskript laeuft bei jedem Start, ein Einmal-Skript
    genau einmal je Nutzer. Wer das weiss, ist die API — hier steht nur die
    Ausfuehrung.

    Berichtet wird **jeder** Lauf, auch der misslungene, samt Rueckgabewert
    und den letzten Zeilen der Ausgabe. Ohne diesen Bericht koennte die API
    nicht unterscheiden zwischen „ist gelaufen" und „konnte nicht laufen" —
    und genau diese Unterscheidung entscheidet, ob es beim naechsten Start
    noch einmal versucht wird.
    """
    ergebnisse: list[dict[str, Any]] = []
    for eintrag in scripts:
        kennung = str(eintrag.get("id", ""))
        text = str(eintrag.get("body", ""))
        if not kennung or not text.strip():
            continue

        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        datei = f"/tmp/ota-einmal-{kennung[:12]}"
        runner = (
            f'echo {payload} | base64 -d > {datei}.sh && '
            f'chmod +x {datei}.sh && '
            f'bash {datei}.sh > {datei}.log 2>&1; '
            f'rc=$?; tail -c 4000 {datei}.log; exit $rc'
        )
        try:
            res = container.exec_run(
                ["bash", "-lc", runner], user="1000",
                environment={"HOME": _heimat_container(container),
                             "OTA_SHARED": SHARED_MOUNT,
                             "OTA_FILES": USERFILES_MOUNT},
            )
            ausgabe = (res.output or b"").decode("utf-8", "replace")
            ergebnisse.append({"id": kennung, "exit_code": res.exit_code,
                               "output": ausgabe[-4000:]})
            if res.exit_code != 0:
                log.warning("Einmal-Skript %s in %s endete mit %s: %s",
                            eintrag.get("name", kennung), container.name,
                            res.exit_code, ausgabe[-400:])
        except APIError as exc:
            # Kein Ergebnis heisst fuer die API: nicht gelaufen. Beim naechsten
            # Start wird es wieder versucht — und das ist richtig, denn hier
            # ist nicht das Skript gescheitert, sondern der Weg dorthin.
            log.warning("Einmal-Skript %s nicht ausfuehrbar: %s",
                        eintrag.get("name", kennung), exc)
    return ergebnisse


def _run_start_script(container, script: str) -> None:
    """Fuehrt das Startskript der Vorlage als Nutzer aus.

    Als Nutzer und nicht als root: Es geht um das Home, und was dort entsteht,
    soll dem Nutzer gehoeren. Ein Skript, das mit root-Rechten in ein
    Nutzerverzeichnis schreibt, hinterlaesst Dateien, die der Nutzer nicht
    mehr aendern kann — ein Fehler, der erst Wochen spaeter auffaellt.

    Scheitert es, wird der Start **nicht** abgebrochen. Der Arbeitsplatz laeuft
    ja; ihn wegen einer misslungenen Einrichtung ganz zu verweigern waere die
    schlechtere Antwort. Die Ausgabe steht im Container unter
    /tmp/ota-start.log und im Agent-Protokoll.
    """
    payload = base64.b64encode(script.encode("utf-8")).decode("ascii")
    # Ueber base64 statt direkt: Das Skript kommt aus einem Textfeld und
    # enthaelt Anfuehrungszeichen, Zeilenumbrueche und Dollarzeichen. Alles
    # davon wuerde beim Einbetten in eine Kommandozeile etwas anderes tun.
    runner = (
        f'echo {payload} | base64 -d > /tmp/ota-start.sh && '
        'chmod +x /tmp/ota-start.sh && '
        'exec bash /tmp/ota-start.sh > /tmp/ota-start.log 2>&1'
    )
    try:
        res = container.exec_run(
            ["bash", "-lc", runner], user="1000",
            environment={"HOME": _heimat_container(container),
                         "OTA_SHARED": SHARED_MOUNT},
        )
        if res.exit_code != 0:
            out = (res.output or b"").decode("utf-8", "replace")
            log.warning("Startskript in %s endete mit %s: %s",
                        container.name, res.exit_code, out[-400:])
    except APIError as exc:
        log.warning("Startskript nicht ausfuehrbar: %s", exc)


def _fetch_from_registry(client: docker.DockerClient, ref: str) -> bool:
    """Holt ein fehlendes Image, wenn es in der eigenen Registry liegt.

    Nur fuer Adressen, die auf genau diese Registry zeigen. Ein beliebiges
    Image aus dem Netz nachzuladen, weil beim Start eines auffiel, waere ein
    stiller Griff nach draussen — das gehoert in eine bewusste Handlung
    (Verwaltung → Images), nicht in einen Sessionstart.
    """
    if not REGISTRY or not ref.startswith(f"{REGISTRY}/"):
        return False
    try:
        log.info("Hole %s aus der Registry", ref)
        client.images.pull(ref)
        client.images.get(ref)
        return True
    except (APIError, ImageNotFound) as exc:
        log.warning("Registry-Abruf fuer %s gescheitert: %s", ref, exc)
        return False


# Wie lange auf KasmVNC gewartet wird. 40 Sekunden waren zu knapp: Auf einem
# Rechner, auf dem noch anderes laeuft — und im Testlauf startet OTA mehrere
# Container kurz hintereinander —, braucht ein Arbeitsplatz mit grossem Zuhause
# laenger. Das Ergebnis war eine Session, die als „nicht bereit" galt, obwohl
# sie Sekunden spaeter stand. Laenger zu warten kostet nur im Fehlerfall.
# **CPU: Gewicht statt Deckel.** Bis zum 2026-10-27 war `cores` eine harte
# Grenze (`NanoCpus`). Mit fuenf Leuten ruckelte die Anlage, waehrend der Wirt
# halb leer stand: Software-H.264 mit 30 Bildern, Xvfb und ein `vitest`
# brauchten in einem Container mehr als zwei Kerne, und der Kernel hielt ihn
# in jedem 100-ms-Fenster an, sobald das Kontingent weg war.
#
# Jetzt ist `cores` das Gewicht (`CpuShares`, 1024 je Kern): Ist die Maschine
# voll, teilt der Kernel im Verhaeltnis der Kerne auf. Ist sie es nicht, darf
# ein Container bis `cores * OTA_CPU_BURST` hinauf, nie ueber die Kerne des
# Wirts. `OTA_CPU_BURST=1` stellt das alte Verhalten wieder her.
CPU_SPIELRAUM = max(1.0, float(os.environ.get("OTA_CPU_BURST", "4") or 4))


def _cpu_grenzen(kerne: float) -> dict[str, int]:
    deckel = min(float(os.cpu_count() or 1), kerne * CPU_SPIELRAUM)
    return {"NanoCpus": int(deckel * 1_000_000_000),
            "CpuShares": max(2, int(kerne * 1024))}


VNC_BEREIT_SEKUNDEN = int(os.environ.get("OTA_VNC_READY_SECONDS", "90"))


def _wait_for_vnc(container, seconds: int = VNC_BEREIT_SEKUNDEN,
                  port: int = 6901) -> bool:
    """Wartet, bis KasmVNC im Container Verbindungen annimmt.

    Ohne das meldet die API die Session als bereit, sobald Docker den Container
    gestartet hat — der Webserver darin braucht danach aber noch ein paar
    Sekunden. Wer sofort hinschaut, bekommt 502 und denkt, es sei kaputt.

    Geprueft wird von innen mit Bordmitteln: Bash kann ueber /dev/tcp eine
    Verbindung aufbauen. Das braucht kein zusaetzliches Werkzeug im Image und
    keinen Netzwerkweg vom Agent zum Container.
    """
    probe = (
        f"for i in $(seq 1 {seconds * 2}); do "
        f"(exec 3<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null && exit 0; "
        "sleep 0.5; done; exit 1"
    )
    try:
        code, _out = _run_as_root(container, ["bash", "-lc", probe])
        if code != 0:
            log.warning("KasmVNC in %s war nach %ss noch nicht bereit",
                        container.name, seconds)
        return code == 0
    except APIError as exc:
        # Der haeufigste Grund ist nicht „nicht pruefbar", sondern „der
        # Container ist waehrenddessen gestorben". Ohne diesen Zweig standen
        # danach drei raetselhafte 409er im Protokoll — Einmal-Skript,
        # Ablagenverweis, Startskript —, und der eigentliche Satz fehlte.
        try:
            container.reload()
            zustand = container.attrs.get("State", {})
            if zustand.get("Status") != "running":
                log.warning(
                    "%s ist waehrend des Wartens gestorben (Code %s%s). "
                    "Das Protokoll des Containers sagt, warum: docker logs %s",
                    container.name, zustand.get("ExitCode"),
                    ", OOM" if zustand.get("OOMKilled") else "", container.name,
                )
                return False
        except APIError:
            pass
        log.warning("Bereitschaft nicht pruefbar: %s", exc)
        return False


# Das Tastaturlayout der Selkies-Bildschirme. Leer heisst: nicht anfassen.
TASTATUR = os.environ.get("OTA_KEYBOARD_LAYOUT", "de").strip()
TASTATUR_VARIANTE = os.environ.get("OTA_KEYBOARD_VARIANT", "").strip()


# Setzt das Layout auf dem Hauptbildschirm und startet dessen Selkies neu —
# aber nur, wenn das Layout nicht schon stimmt. Der Neustart ist noetig, weil
# pynput die Belegung einmal einliest, und Selkies loest das schon beim
# eigenen Start aus ("Resetting keyboard modifiers"). Ein spaeter gesetztes
# Layout saehe es nie: Gemessen am 2026-09-28 kam mit `de`, aber ohne
# Neustart `a_²yß` an — aus `z` wurde `y`, uebersetzt mit der alten
# US-Belegung und ausgegeben auf der deutschen.
#
# Der Prozess wird ueber /proc gesucht und nicht mit `pgrep -f`: Das faende
# auch dieses Skript, dessen Text den Namen enthaelt. Neu gestartet wird mit
# genau der Kommandozeile und Umgebung des alten — beides kommt aus dem Image,
# und so muss hier niemand wissen, wie es Selkies aufruft.
_TASTATUR_SKRIPT = r"""
set -u
export DISPLAY=${DISPLAY:-:1}
LAYOUT=@LAYOUT@
VARIANTE=@VARIANTE@
JETZT=$(setxkbmap -query 2>/dev/null | awk '$1=="layout:"{print $2}')
JETZT_V=$(setxkbmap -query 2>/dev/null | awk '$1=="variant:"{print $2}')
if [ "$JETZT" = "$LAYOUT" ] && [ "$JETZT_V" = "$VARIANTE" ]; then
  echo "tastatur-stimmt"; exit 0
fi
setxkbmap -layout "$LAYOUT" ${VARIANTE:+-variant "$VARIANTE"} || exit 1

PID=""
for p in /proc/[0-9]*; do
  n=${p#/proc/}
  [ "$n" = "$$" ] && continue
  c=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null) || continue
  case "$c" in
    *selkies-gstreamer\ *--port=8080\ *) PID=$n ;;
    # Selkies 2.0 setzt das Layout schon im Startskript, vor dem eigenen
    # Start; hier landet es nur, wenn sich die Einstellung seither geaendert hat.
    *bin/selkies\ --addr=*--port=8080*) PID=$n ;;
  esac
done
if [ -z "$PID" ]; then echo "tastatur-gesetzt-ohne-selkies"; exit 0; fi

mapfile -d '' ARGS < /proc/$PID/cmdline
mapfile -d '' UMGEBUNG < /proc/$PID/environ
kill "$PID"
for i in $(seq 1 40); do kill -0 "$PID" 2>/dev/null || break; sleep 0.25; done
env -i "${UMGEBUNG[@]}" nohup "${ARGS[@]}" >> /tmp/selkies.log 2>&1 < /dev/null &
for i in $(seq 1 60); do
  (exec 3<>/dev/tcp/127.0.0.1/8080) 2>/dev/null && { echo "tastatur-neu"; exit 0; }
  sleep 0.5
done
echo "selkies-kam-nicht-wieder"; exit 1
"""


def _tastatur_setzen(container) -> None:
    """Das Tastaturlayout auf dem Hauptbildschirm setzen — nur fuer Selkies.

    **Warum das noetig ist.** Selkies schickt keine Tastennummern, sondern
    Zeichen (Keysyms), und uebersetzt sie im Container ueber die Belegung des
    X-Servers zurueck in Tasten. Xvfb startet mit `us`. Gemessen am
    2026-09-28 mit einer deutschen Tastatur im Browser: getippt `aäöüß/Ä@z-`,
    angekommen `a?2z-`. Umlaute gibt es auf `us` nicht, sie verschwinden
    **ohne jede Meldung**; `/` (Shift+7) wird zu `?`, weil Shift gedrueckt
    bleibt und `/` auf `us` eine eigene Taste hat; `@` (AltGr+Q) wird zu `2`.

    KasmVNC hat das Problem nicht — es legt fehlende Zeichen selbst an. Auf
    dieser Anlage fiel es deshalb lange nicht auf: Die benutzten Arbeitsplaetze
    liefen ueber KasmVNC, Selkies nur in Versuchen ohne Umlaute.

    Das Layout muss zu der Tastatur passen, an der die Menschen sitzen, nicht
    zum Container — deshalb eine Einstellung der Anlage (`OTA_KEYBOARD_LAYOUT`)
    und nicht fest im Image. Gesetzt wird es hier von aussen, damit auch schon
    gebaute Images es bekommen, ohne dass jemand neu baut. Laeuft vor der
    ersten Verbindung; der Neustart von Selkies (`_TASTATUR_SKRIPT`) trifft
    also niemanden.
    """
    if not TASTATUR:
        return
    skript = (_TASTATUR_SKRIPT
              .replace("@LAYOUT@", shlex.quote(TASTATUR))
              .replace("@VARIANTE@", shlex.quote(TASTATUR_VARIANTE)))
    try:
        code, out = _run(container, ["bash", "-c", skript])
        ergebnis = out.strip().splitlines()[-1:] or [""]
        if code != 0:
            log.warning("Tastaturlayout %s in %s nicht gesetzt: %s",
                        TASTATUR, container.name, out.strip()[-300:])
        else:
            log.info("Tastaturlayout %s in %s: %s", TASTATUR, container.name, ergebnis[0])
    except APIError as exc:
        log.warning("Tastaturlayout nicht gesetzt: %s", exc)


# --------------------------------------------------------------------------
# Root-Arbeitsplatz (Handbuch Kapitel 25, ADR-007)
# --------------------------------------------------------------------------

def _sysbox_pruefen(client) -> None:
    """Ohne Sysbox kein Root-Arbeitsplatz — und kein Rueckfall auf `runc`.

    Unter `runc` braeuchte `dockerd` im Container `--privileged`, und root im
    Container waere root auf dem Wirt. Lieber eine klare Ablehnung als ein
    stiller Rueckfall auf genau das, was diese Klasse vermeiden soll.
    """
    try:
        laufzeiten = (client.info() or {}).get("Runtimes") or {}
    except APIError:
        laufzeiten = {}
    if "sysbox-runc" not in laufzeiten:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Root-Arbeitsplätze brauchen Sysbox auf diesem Host, und es ist nicht "
            "eingerichtet. Siehe Handbuch, Kapitel 25 („Sysbox einrichten“).",
        )


def docker_volume_name(session_id: str) -> str:
    return f"ota-platz-docker-{session_id}"


# Wo die Docker-Daten der Root-Arbeitsplaetze liegen (Handbuch Kapitel 40).
# Leer: im Docker-Verzeichnis des Wirts, wie bis zum 2026-11-02. Gesetzt: je
# Platz ein Unterverzeichnis `<Wurzel>/<Volume-Name>`. Das Volume behaelt in
# beiden Faellen seinen Namen; neue binden das Verzeichnis ein, umgezogene
# (scripts/daten-umziehen.sh) zeigen per Verweis dorthin.
PLATZ_DOCKER_ROOT = os.environ.get("OTA_PLATZ_DOCKER_ROOT", "").strip().rstrip("/")


# **Prozesse je Arbeitsplatz** (Threads zählen mit). Ist die Grenze voll,
# scheitert jedes fork mit EAGAIN: kein Terminal, keine neue Verbindung, kein
# Healthcheck, opencode stürzt ab — es sieht aus wie „kein Netz". Gefunden am
# 2026-11-04 in einem Root-Arbeitsplatz mit Compose-Stack (Postgres, Celery,
# Grafana) und Playwright-Läufen, an den damals festen 4096.
def _zahl_env(name: str, vorgabe: int) -> int:
    try:
        return max(256, int(os.environ.get(name, "") or vorgabe))
    except ValueError:
        log.warning("%s ist keine Zahl — %d gilt", name, vorgabe)
        return vorgabe


PIDS_GRENZE = _zahl_env("OTA_PIDS_LIMIT", 4096)
PIDS_GRENZE_ROOT = _zahl_env("OTA_ROOT_PIDS_LIMIT", 32768)


def _pids_nachziehen(client, c) -> None:
    """Einem bestehenden Root-Arbeitsplatz die aktuelle Grenze geben.

    Er behält seinen Container und damit die Grenze vom Tag seiner Erzeugung.
    docker-py kennt `PidsLimit` beim Ändern nicht, die Docker-API schon.
    """
    ist = (c.attrs.get("HostConfig") or {}).get("PidsLimit") or 0
    if ist == PIDS_GRENZE_ROOT:
        return
    try:
        antwort = client.api._post_json(client.api._url("/containers/{0}/update", c.id),
                                        data={"PidsLimit": PIDS_GRENZE_ROOT})
        client.api._raise_for_status(antwort)
        log.info("%s: Prozessgrenze %s → %d", c.name, ist or "keine", PIDS_GRENZE_ROOT)
    except APIError as exc:
        log.warning("%s: Prozessgrenze nicht geändert: %s", c.name, exc)


def _platz_docker_ort(name: str) -> str:
    """Das Verzeichnis eines Volumes unter PLATZ_DOCKER_ROOT, wenn es eines gibt."""
    if not PLATZ_DOCKER_ROOT:
        return ""
    ort = os.path.join(PLATZ_DOCKER_ROOT, name)
    return ort if os.path.isdir(ort) else ""


# Den Umzug zu Ende fuehren, den scripts/daten-umziehen.sh fuer einen
# laufenden Platz nur vorkopieren konnte. Laeuft auf dem Wirt (chroot), weil
# nur dort der Pfad des Volumes sichtbar ist, und mit dessen rsync — das
# Skript braucht es ohnehin. Nachkopiert wird alles, was sich seit dem Start
# der Vorkopie geaendert hat: am ctime, nicht an Groesse und Zeit wie bei
# rsync ueblich, die fuer gleich grosse, in derselben Sekunde
# ueberschriebene Dateien nichts merken.
_NACHZIEHEN = r"""
set -eu
A=$1 Z=$2 M=$2.ota-umzug
[ -f "$M" ] || exit 0
[ "$(readlink -f "$A")" = "$(readlink -f "$Z")" ] && { rm -f "$M"; exit 0; }
Q=$(readlink -f "$A")
rsync -aHAXS --numeric-ids --delete "$Q"/ "$Z"/
(cd "$Q" && find . -newercm "$M" \( -type f -o -type l \) -print0) \
  | rsync -aHAXS --numeric-ids -I --from0 --files-from=- "$Q"/ "$Z"/
if [ -L "$A" ]; then rm "$A"; else mv "$A" "$A.vor-umzug"; fi
ln -s "$Z" "$A"
[ "$Q" != "$A" ] && [ -d "$Q" ] && mv "$Q" "$Q.vor-umzug"
rm -f "$M"
"""


def _platz_nachziehen(client, name: str) -> None:
    """Vor dem Start eines angehaltenen Platzes: eine offene Vorkopie umschalten."""
    if not PLATZ_DOCKER_ROOT:
        return
    ziel = os.path.join(PLATZ_DOCKER_ROOT, name)
    if not os.path.exists(ziel + ".ota-umzug"):
        return
    try:
        v = client.volumes.get(name)
        anker = (v.attrs.get("Options") or {}).get("device") or v.attrs["Mountpoint"]
        bild = client.containers.get(os.environ.get("HOSTNAME", "ota-agent")).image.id
        beginn = time.monotonic()
        client.containers.run(
            bild, entrypoint=["chroot", "/host", "sh", "-c", _NACHZIEHEN, "nachziehen", anker, ziel],
            remove=True, network_disabled=True, privileged=True, user="0",
            volumes={"/": {"bind": "/host", "mode": "rw"}})
        log.info("Docker-Daten von %s nach %s umgezogen (%.0f s)", name, ziel, time.monotonic() - beginn)
    except (APIError, docker.errors.ContainerError, KeyError) as exc:
        # Kein Grund, den Start zu verhindern: Er laeuft vom alten Ort.
        log.warning("Umzug der Docker-Daten von %s nicht abgeschlossen: %s", name, exc)


def _docker_volume(client, session_id: str) -> str:
    """Das Volume fuer `/var/lib/docker` — einmal je Platz, mit Kennzeichnung."""
    name = docker_volume_name(session_id)
    try:
        client.volumes.get(name)
        _platz_nachziehen(client, name)
    except NotFound:
        optionen: dict[str, str] = {}
        if PLATZ_DOCKER_ROOT:
            ort = os.path.join(PLATZ_DOCKER_ROOT, name)
            os.makedirs(ort, mode=0o711, exist_ok=True)
            optionen = {"type": "none", "o": "bind", "device": ort}
        client.volumes.create(name=name, driver="local", driver_opts=optionen or None,
                              labels={"ota.session_id": session_id, "ota.zweck": "docker"})
    return name


def _docker_volume_entfernen(client, name: str) -> None:
    """Das Docker-Volume eines Platzes samt Daten, wo immer sie liegen.

    Ein eingebundenes Verzeichnis laesst Docker beim Entfernen stehen; das
    raeumt der Agent danach selbst. Ein umgezogenes Volume (Verweis nach
    PLATZ_DOCKER_ROOT) entfernt Docker gar nicht, solange das Ziel besteht
    („outside of the local volume root“) — erst ohne Ziel faellt es auf das
    eigene Verzeichnis zurueck und loescht es ganz.
    """
    ort = _platz_docker_ort(name)
    try:
        client.volumes.get(name).remove(force=True)
    except NotFound:
        pass
    except APIError as exc:
        if not (ort and "outside of the local volume root" in str(exc)):
            raise
        shutil.rmtree(ort, ignore_errors=True)
        client.volumes.get(name).remove(force=True)
    if ort:
        shutil.rmtree(ort, ignore_errors=True)


def _anlagen_umgebung() -> dict[str, str]:
    """Was sich an der Anlage aendern kann, waehrend ein Platz angehalten ist.

    Ein Root-Arbeitsplatz wird nicht neu erzeugt, sondern fortgesetzt — seine
    Umgebung stammt vom ersten Start. Diese Werte bekommt er bei jedem Start
    frisch (`root_startup.sh` liest sie), damit eine neue TURN-Adresse, ein
    neuer Proxy oder ein anderes Tastaturlayout auch dort ankommen.
    """
    werte: dict[str, str] = {}
    for name, wert in (("HTTP_PROXY", PROXY_HTTP), ("HTTPS_PROXY", PROXY_HTTPS),
                       ("NO_PROXY", PROXY_OHNE)):
        werte[name] = wert
        werte[name.lower()] = wert
    turn = _wirt(os.environ.get("OTA_TURN_HOST", ""))
    port = os.environ.get("OTA_TURN_PORT", "3478")
    werte.update({
        "SELKIES_TURN_HOST": turn,
        "SELKIES_TURN_PORT": port,
        "SELKIES_TURN_SHARED_SECRET": os.environ.get("OTA_TURN_SECRET", ""),
        "SELKIES_TURN_PROTOCOL": os.environ.get("OTA_TURN_PROTOCOL", "udp"),
        "SELKIES_ICE_TRANSPORT_POLICY": os.environ.get("OTA_TURN_ICE_POLICY", "all"),
        "SELKIES_STUN_HOST": turn,
        "SELKIES_STUN_PORT": port,
        "OTA_KEYBOARD_LAYOUT": TASTATUR,
        "OTA_KEYBOARD_VARIANT": TASTATUR_VARIANTE,
    })
    return werte


# Woher `dockerd` **im** Root-Arbeitsplatz die Netze seiner Compose-Projekte
# nimmt. Ohne Vorgabe greift Docker nach `172.17`–`172.31` zu `192.168.0.0/20`
# — und das überdeckt im Arbeitsplatz das LAN: Alles an 192.168.1.x landete
# auf einer leeren inneren Bridge („Keine Route zum Zielrechner"). Gefunden am
# 2026-10-30, ein Arbeitsplatz mit sechzehn Compose-Projekten, und opencode
# erreichte den KI-Server im LAN nicht mehr.
DOCKER_NETZE_VORGABE = "172.16.0.0/12:24"
_TABU = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4")]


def _docker_netze(roh: str | None = None) -> list[dict[str, Any]]:
    """`OTA_ROOT_DOCKER_NETZE` als `default-address-pools`. Leer = Docker entscheidet.

    Format `Bereich:Grösse`, mehrere mit Komma. Was sich mit den Sitzungsnetzen
    von OTA überschneidet, fliegt raus: Dann hätte der Arbeitsplatz seinen
    eigenen Router überdeckt.
    """
    roh = os.environ.get("OTA_ROOT_DOCKER_NETZE", DOCKER_NETZE_VORGABE) if roh is None else roh
    sitzungen = ipaddress.ip_network(netz_ops.POOL, strict=False)
    netze: list[dict[str, Any]] = []
    for teil in filter(None, (t.strip() for t in roh.split(","))):
        try:
            bereich, _, groesse = teil.partition(":")
            netz = ipaddress.ip_network(bereich.strip(), strict=False)
            groesse_n = int(groesse or 24)
        except ValueError:
            log.warning("OTA_ROOT_DOCKER_NETZE: %r ist kein Bereich:Grösse — übergangen", teil)
            continue
        if netz.version != 4 or not netz.prefixlen <= groesse_n <= 28:
            log.warning("OTA_ROOT_DOCKER_NETZE: %r passt nicht (IPv4, Grösse zwischen /%d und /28)",
                        teil, netz.prefixlen)
            continue
        if netz.overlaps(sitzungen) or any(netz.overlaps(t) for t in _TABU):
            log.warning("OTA_ROOT_DOCKER_NETZE: %s überschneidet sich mit %s — übergangen",
                        netz, sitzungen if netz.overlaps(sitzungen) else "einem reservierten Bereich")
            continue
        netze.append({"base": str(netz), "size": groesse_n})
    return netze


# Läuft beim Start des Arbeitsplatzes in `root_startup.sh`, als root und vor
# `dockerd` — deshalb hier und nicht in einem Paket: Ein Paket käme erst nach
# dem Start an, wenn `dockerd` seine Bereiche längst gelesen hat. Und so
# erreicht es auch Arbeitsplätze, deren Image älter ist als diese Zeilen.
#
# **Eigenes bleibt.** OTA merkt sich in `/etc/docker/.ota-netze`, was es
# zuletzt eingetragen hat. Steht in `daemon.json` etwas anderes, hat es der
# Nutzer gesetzt, und dann fasst OTA den Eintrag nicht an.
_DOCKER_NETZE_SKRIPT = r"""
if [ "$(id -u)" = 0 ] && [ "${OTA_DOCKER:-0}" = 1 ] && command -v python3 >/dev/null; then
  python3 - @NETZE@ <<'OTA_NETZE' || echo "root_startup: Docker-Netze nicht eingetragen" >&2
import json, os, sys
soll = json.loads(sys.argv[1])
datei, merk = "/etc/docker/daemon.json", "/etc/docker/.ota-netze"
try:
    conf = json.load(open(datei))
except FileNotFoundError:
    conf = {}
except ValueError:
    sys.exit("root_startup: /etc/docker/daemon.json ist kein JSON — Docker-Netze unverändert")
try:
    zuletzt = json.load(open(merk))
except (OSError, ValueError):
    zuletzt = None
ist = conf.get("default-address-pools")
if ist is not None and ist != zuletzt:
    sys.exit(0)
if ist == (soll or None):
    sys.exit(0)
if soll:
    conf["default-address-pools"] = soll
else:
    conf.pop("default-address-pools", None)
os.makedirs("/etc/docker", exist_ok=True)
with open(datei + ".ota", "w") as fh:
    json.dump(conf, fh, indent=2)
    fh.write("\n")
os.replace(datei + ".ota", datei)
if soll:
    json.dump(soll, open(merk, "w"))
elif os.path.exists(merk):
    os.remove(merk)
OTA_NETZE
fi"""


def _umgebung_datei(session_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f-]{36}", session_id or ""):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ungültige Kennung")
    return Path(RUNTIME_ROOT) / "plaetze" / session_id / "umgebung.sh"


# **Alte PID-Dateien weg, bevor `dockerd` startet.** `/run` liegt im Root-
# Arbeitsplatz in der Schicht des Containers und überlebt Anhalten und
# Fortsetzen. Endet `dockerd` nicht geordnet, bleibt die PID-Datei von
# containerd liegen; beim nächsten Start trägt oft schon ein anderer Prozess
# dieselbe Nummer, und `dockerd` gibt auf („failed to save containerd pid to
# disk: process with PID 117 is still running"). Gefunden am 2026-11-04 nach
# einem Anhalten, bei dem containerd nicht in der Frist fertig wurde.
# Nur wenn root_startup.sh liest (PID 1): Dann läuft noch kein `dockerd`.
_DOCKER_PIDS_SKRIPT = r"""
if [ "$$" = 1 ] && [ "$(id -u)" = 0 ] && [ "${OTA_DOCKER:-0}" = 1 ]; then
  rm -f /var/run/docker.pid /var/run/docker/containerd/containerd.pid
fi"""


def _umgebung_schreiben(session_id: str) -> str:
    """Die Anlagenwerte als Shell-Datei, eingehaengt nach /etc/ota/umgebung.sh.

    **An Ort und Stelle ueberschreiben**, nicht ersetzen: Ein Bind-Mount haengt
    an der Datei (dem Inode). Eine neue Datei unter demselben Namen saehe der
    Container nie.
    """
    datei = _umgebung_datei(session_id)
    datei.parent.mkdir(parents=True, exist_ok=True)
    zeilen = ["# Erzeugt vom OTA-Agent bei jedem Start. Nicht von Hand aendern."]
    for name, wert in _anlagen_umgebung().items():
        if wert:
            zeilen.append(f"export {name}={shlex.quote(wert)}")
        else:
            zeilen.append(f"unset {name}")
    zeilen.append(_DOCKER_NETZE_SKRIPT.replace("@NETZE@", shlex.quote(json.dumps(_docker_netze()))))
    zeilen.append(_DOCKER_PIDS_SKRIPT)
    with open(datei, "w", encoding="utf-8") as fh:
        fh.write("\n".join(zeilen) + "\n")
    # Der Container liest sie als root und als 1000; der Wirt sieht sie nur
    # unter OTA_RUNTIME_ROOT, das 0700 ist.
    os.chmod(datei, 0o644)
    return str(datei)



class FortsetzenRequest(BaseModel):
    repo: dict[str, Any] = {}
    git: dict[str, Any] = {}
    ide_ai: dict[str, Any] = {}
    opencode: dict[str, Any] = {}
    # Einmal-Skripte, die dieser Nutzer noch nicht hatte — wie beim Start.
    once_scripts: list[dict[str, str]] = []
    # Geteilte Ordner, wie beim Start. Fehlt die Angabe (ältere API), gilt
    # der zuletzt verlangte Stand.
    freigaben: list[dict[str, Any]] | None = None
    freigaben_an: bool = False


def _repo_einrichten(container, repo: dict[str, Any]) -> None:
    """Das eigene Paket-Repository eintragen (Kapitel 26) — als root, nur bei
    Debian 13. Ein leeres `repo` heisst: Modul aus; dann bleibt der Container,
    wie das Image ihn mitbringt. Scheitert es, startet der Arbeitsplatz
    trotzdem — dann eben mit den Quellen des Images."""
    if not repo:
        log.info("Paketquelle in %s: nichts eingetragen — die API gab keine Angaben mit "
                 "(Repo-Dienst nicht erreichbar? Protokoll von ota-api)", container.name)
        return
    from . import paketquelle

    try:
        code, out = _run_as_root(container, ["sh", "-c", paketquelle.einrichten_skript(repo)])
        if code != 0:
            log.warning("Paketquelle in %s nicht eingetragen: %s", container.name,
                        out.strip()[-300:])
        else:
            log.info("Paketquelle in %s: %s", container.name, out.strip().splitlines()[-1:])
    except APIError as exc:
        log.warning("Paketquelle nicht eingetragen: %s", exc)


# Was `useradd -m` beim Bau ins Zuhause gelegt hat (`.bashrc`, `.profile`,
# `.bash_logout`), sieht der Nutzer nie: Sein Zuhause ist das Profil, das
# beim Start darueber gehaengt wird, und das ist am Anfang leer. Ohne
# `.bashrc` fehlen Prompt, Farben, Aliase und alles, was Programme beim
# Einrichten dort anhaengen. Deshalb legt der Agent bei jedem Start nach, was
# aus `/etc/skel` des Images **fehlt** — Vorhandenes bleibt unberuehrt, und
# ein Skeleton des Workspace hat danach das letzte Wort.
_GRUNDAUSSTATTUNG = r"""
H="$1"
[ -d /etc/skel ] && [ -d "$H" ] || exit 0
for f in /etc/skel/.[!.]* /etc/skel/*; do
  [ -e "$f" ] || continue
  n=${f##*/}
  [ -e "$H/$n" ] || [ -L "$H/$n" ] && continue
  cp -a "$f" "$H/$n" && chown -R 1000:1000 "$H/$n" && echo "$n"
done
"""


_WERKZEUGE = Path(__file__).resolve().parent / "werkzeuge"


def _werkzeuge(container) -> None:
    """Kleine Werkzeuge nach /usr/local/bin, bei jedem Start frisch —
    zurzeit `ota-top` (die Auslastung des Arbeitsplatzes aus seiner
    cgroup, Handbuch Kapitel 11). Über `exec`, nicht `put_archive`: Das
    lehnt Docker bei Root-Arbeitsplätzen ab (siehe ide_ai._hinein).
    Scheitert es, startet der Arbeitsplatz trotzdem."""
    for datei in sorted(p for p in _WERKZEUGE.iterdir() if p.is_file()):
        inhalt = base64.b64encode(datei.read_bytes()).decode()
        ziel = f"/usr/local/bin/{datei.name}"
        try:
            code, aus = _run_as_root(container, [
                "sh", "-c", 'mkdir -p /usr/local/bin && printf %s "$1" | base64 -d > "$2.neu" '
                '&& chmod 755 "$2.neu" && mv -f "$2.neu" "$2"', "sh", inhalt, ziel])
            if code != 0:
                log.warning("%s nicht in %s: %s", datei.name, container.name, aus.strip()[-200:])
        except APIError as exc:
            log.warning("%s nicht in %s: %s", datei.name, container.name, exc)


def _grundausstattung(container, heim: str) -> None:
    """Fehlende Dateien aus /etc/skel ins Zuhause. Scheitert es, startet der
    Arbeitsplatz trotzdem."""
    try:
        code, out = _run_as_root(container, ["sh", "-c", _GRUNDAUSSTATTUNG, "sh", heim])
        if code != 0:
            log.warning("Grundausstattung in %s: %s", container.name, out.strip()[-300:])
        elif out.strip():
            log.info("Grundausstattung in %s: %s", container.name, " ".join(out.split()))
    except APIError as exc:
        log.warning("Grundausstattung nicht angelegt: %s", exc)


# Hebt Selkies in einem Container auf die Fassung der eigenen Paketquelle —
# auch ein Selkies 1.6.2, das ein altes Basisimage von Hand eingerichtet hat;
# das ersetzt das Paket selbst (packaging/ota-selkies/preinst). Nur in
# Debian 13 und nur, wo ueberhaupt ein Selkies liegt: Ein Image von Kasm
# bekommt keins untergeschoben.
_SELKIES_HEBEN = r"""
SOLL=@SOLL@
[ -d /opt/selkies ] || { echo "kein-selkies"; exit 0; }
grep -q '^VERSION_CODENAME=trixie' /etc/os-release 2>/dev/null || { echo "kein-debian13"; exit 0; }
IST=$(dpkg-query -W -f='${Version}' ota-selkies 2>/dev/null || true)
[ "$IST" = "$SOLL" ] && { echo "selkies-aktuell $IST"; exit 0; }
if [ -n "$IST" ] && dpkg --compare-versions "$IST" gt "$SOLL"; then
  echo "selkies-neuer $IST"; exit 0
fi
# Schon einmal an genau dieser Fassung gescheitert: nicht bei jedem Fortsetzen
# wieder `apt-get update` und einen Fehlversuch abwarten. Eine neue Fassung
# in der Paketquelle versucht es wieder.
MERK=/var/lib/ota/selkies-fehlgeschlagen
[ "$(cat "$MERK" 2>/dev/null)" = "$SOLL" ] && { echo "selkies-fehlversuch $SOLL"; exit 0; }
export DEBIAN_FRONTEND=noninteractive
apt-get update -q > /tmp/ota-selkies-heben.log 2>&1 || true
if apt-get install -y -q --no-install-recommends "ota-selkies=$SOLL" >> /tmp/ota-selkies-heben.log 2>&1; then
  rm -f "$MERK"
  echo "selkies-gehoben ${IST:-1.6.2} -> $SOLL"
else
  mkdir -p /var/lib/ota && echo "$SOLL" > "$MERK"
  echo "selkies-fehlgeschlagen"; tail -5 /tmp/ota-selkies-heben.log
fi
"""


def _selkies_heben(container, repo: dict[str, Any]) -> bool:
    """True, wenn Selkies gerade angehoben wurde und der Container neu starten muss.

    Die Fassung kommt von der API (`repo["selkies"]`, aus der Paketquelle).
    Fehlt sie oder ist die Paketquelle fuer diesen Container aus, passiert
    nichts. Scheitert die Installation, laeuft der Arbeitsplatz mit dem
    bisherigen Selkies weiter — lieber alt als gar nicht.
    """
    soll = str(repo.get("selkies") or "")
    if not soll or repo.get("modus") == "aus" or not re.fullmatch(r"[0-9A-Za-z.+~:-]+", soll):
        log.info("Selkies in %s nicht angehoben: %s", container.name,
                 "Betriebsart Aus" if repo.get("modus") == "aus"
                 else "keine Fassung von ota-selkies in der Paketquelle gemeldet")
        return False
    try:
        code, out = _run_as_root(container, ["sh", "-c", _SELKIES_HEBEN.replace("@SOLL@", soll)])
    except APIError as exc:
        log.warning("Selkies in %s nicht gehoben: %s", container.name, exc)
        return False
    zeile = (out.strip().splitlines() or [""])[0]
    if zeile.startswith("selkies-gehoben"):
        log.info("%s: %s", container.name, zeile)
        return True
    if zeile.startswith("selkies-fehlversuch"):
        log.info("Selkies in %s nicht erneut versucht: %s scheiterte schon einmal "
                 "(/var/lib/ota/selkies-fehlgeschlagen)", container.name, soll)
    if zeile.startswith("selkies-fehlgeschlagen"):
        log.warning("Selkies in %s nicht gehoben: %s", container.name, out.strip()[-400:])
    return False


def _proxy_einrichten(container) -> None:
    """Den Firmenproxy auch dort hinterlegen, wo keine Umgebungsvariable hinreicht.

    Die Variablen stehen bereits im Container — das deckt alles ab, was sie
    liest: `curl`, `wget`, `pip`, `git`, und ueber GLibs Aufloeser auch Firefox
    und Chrome. Zwei verbreitete Faelle liest sie aber **nicht**:

    * **`apt`** kennt keine Umgebungsvariablen, sondern nur seine eigene
      Konfiguration. Ohne diese Datei scheitert jedes `apt install` in der
      Sitzung an einem Zeitablauf — und genau das tun Anwender staendig.
    * **Anmeldungen, die nicht vom Startskript abstammen.** Wer sich per
      `docker exec` oder ueber einen Terminal-Emulator eine Login-Shell holt,
      bekommt die Umgebung des Containers nicht zwingend mit.
      `/etc/profile.d/ota-proxy.sh` schliesst die Luecke.
    * **Browser mit eigener Einstellung.** Firefox und Chrome fragen ab Werk
      das System, aber wer das einmal umgestellt hat, behaelt es — im Zuhause,
      ueber jeden Neustart hinweg. Eine Unternehmensrichtlinie stellt es
      zurueck, ohne das Profil des Anwenders anzufassen.

    **Bewusst nicht `/etc/environment`.** Dorthin liesse sich nur anhaengen,
    und beim Einfrieren eines Containers waere die Zeile nicht mehr sauber
    herauszuloesen — das Image truege dann eine Proxy-Adresse mit sich herum,
    die anderswo falsch ist. Die beiden Dateien, die hier entstehen, stehen
    dagegen in `freeze.STRIP` und verschwinden vor dem Einfrieren.

    **Absichtlich blind.** Gesetzt wird in jedem Session-Container, gleich aus
    welchem Image er stammt — auch in fremden. Eine Datei, die dort niemand
    liest, schadet nicht; eine fehlende Einstellung kostet den Anwender eine
    Stunde. Fehlschlaege sind deshalb kein Grund, den Start abzubrechen: Der
    Arbeitsplatz laeuft, nur eben ohne diese Bequemlichkeit.

    Ohne konfigurierten Proxy passiert nichts.
    """
    if not (PROXY_HTTP or PROXY_HTTPS):
        return

    zeilen = []
    for name, wert in (("HTTP_PROXY", PROXY_HTTP), ("HTTPS_PROXY", PROXY_HTTPS),
                       ("NO_PROXY", PROXY_OHNE)):
        if wert:
            zeilen += [f"{name}={wert}", f"{name.lower()}={wert}"]
    umgebung = "\n".join(zeilen)

    apt = ""
    if PROXY_HTTP:
        apt += f'Acquire::http::Proxy "{PROXY_HTTP}";\n'
    if PROXY_HTTPS:
        apt += f'Acquire::https::Proxy "{PROXY_HTTPS}";\n'
    # Was ohne Proxy erreichbar ist, soll auch ohne ihn geholt werden — die
    # eigene Registry etwa. apt will das je Rechner einzeln wissen und kennt
    # keine Bereiche.
    for ziel in (PROXY_OHNE or "").split(","):
        ziel = ziel.strip()
        if ziel and "/" not in ziel and ":" not in ziel:
            apt += f'Acquire::http::Proxy::{ziel} "DIRECT";\n'

    payload = base64.b64encode(
        (umgebung + "\n").encode("utf-8")).decode("ascii")
    apt_payload = base64.b64encode(apt.encode("utf-8")).decode("ascii")
    # Firefox und Chrome haben eine **eigene** Proxy-Einstellung in ihrer
    # Oberflaeche. Ab Werk steht sie auf "Systemeinstellungen" und ist damit
    # versorgt — wer sie einmal von Hand umgestellt hat, nicht mehr, und das
    # ueberdauert im Zuhause jeden Neustart. Eine Unternehmensrichtlinie stellt
    # sie zurueck, und zwar ohne das Profil des Anwenders anzufassen: Beide
    # Programme lesen diese Dateien vor ihren eigenen Einstellungen.
    richtlinie_ff = '{"policies":{"Proxy":{"Mode":"system","Locked":false}}}'
    richtlinie_cr = '{"ProxyMode":"system"}'
    ff = base64.b64encode(richtlinie_ff.encode("utf-8")).decode("ascii")
    cr = base64.b64encode(richtlinie_cr.encode("utf-8")).decode("ascii")

    skript = (
        f"echo {payload} | base64 -d | sed 's/^/export /' "
        "> /etc/profile.d/ota-proxy.sh && "
        "chmod 0644 /etc/profile.d/ota-proxy.sh && "
        f"echo {apt_payload} | base64 -d > /etc/apt/apt.conf.d/99ota-proxy && "
        # Die Verzeichnisse gibt es nur, wenn das Programm da ist — angelegt
        # werden sie trotzdem. Eine Richtlinie fuer einen Browser, der fehlt,
        # kostet nichts; eine fehlende Richtlinie kostet eine Stunde.
        "install -d /etc/firefox/policies "
        "/etc/opt/chrome/policies/managed "
        "/etc/chromium/policies/managed && "
        f"echo {ff} | base64 -d > /etc/firefox/policies/policies.json && "
        f"echo {cr} | base64 -d > /etc/opt/chrome/policies/managed/ota-proxy.json && "
        f"echo {cr} | base64 -d > /etc/chromium/policies/managed/ota-proxy.json"
    )
    try:
        code, out = _run_as_root(container, ["bash", "-lc", skript])
        if code != 0:
            log.warning("Proxy nicht im Container hinterlegt: %s", out[:200])
    except APIError as exc:
        log.warning("Proxy nicht im Container hinterlegt: %s", exc)


def _elevate(container) -> None:
    """Gibt dem Anwender im Container passwortloses sudo.

    Als Datei unter /etc/sudoers.d und nicht per `usermod -aG sudo`: Die
    Kasm-Images legen die Gruppe nicht in jedem Fall an, und eine eigene Datei
    ist beim Nachsehen sofort als von OTA gesetzt zu erkennen.

    Scheitert das, ist es kein Grund, den Start abzubrechen — dann hat jemand
    eben kein sudo und merkt das beim ersten Versuch. Ein Container, der gar
    nicht erst hochkommt, waere das schlechtere Ergebnis.
    """
    # Der Kontoname kommt aus dem Container, nicht aus einer Annahme: In
    # Kasm-Images heisst 1000 `kasm-user`, in OTAs eigenen `ota`. Ein
    # festgeschriebener Name schriebe hier eine sudo-Regel fuer jemanden, den
    # es nicht gibt — und der Administrator merkte es erst beim ersten Versuch.
    script = (
        "printf '%s ALL=(ALL) NOPASSWD:ALL\\n' \"$(id -un 1000)\" "
        "> /etc/sudoers.d/ota-admin && chmod 0440 /etc/sudoers.d/ota-admin"
    )
    try:
        code, out = _run_as_root(container, ["bash", "-lc", script])
        if code != 0:
            log.warning("sudo konnte nicht eingerichtet werden: %s", out[:200])
    except APIError as exc:
        log.warning("sudo konnte nicht eingerichtet werden: %s", exc)


def _run_as_root(container, cmd: list[str]) -> tuple[int, str]:
    res = container.exec_run(cmd, user="root", demux=False)
    return res.exit_code, (res.output or b"").decode("utf-8", "replace")


@app.get("/containers/{cid}", dependencies=[Depends(require_token)])
def container_status(cid: str) -> dict[str, Any]:
    try:
        c = dc().containers.get(cid)
    except NotFound:
        return {"status": "gone"}
    c.reload()
    state = c.attrs.get("State", {})
    return {
        "status": c.status,
        "exit_code": state.get("ExitCode"),
        "started_at": state.get("StartedAt"),
        "oom_killed": state.get("OOMKilled", False),
    }


# Eigener Pfadabschnitt statt eines freien Platzhalters. Ein
# "/containers/{cid}/{action}" wuerde jede weitere Unterroute verdecken —
# etwa /containers/{cid}/apps, die dann als Aktion "apps" ankaeme.
class RessourcenIn(BaseModel):
    cores: float = Field(gt=0)
    memory_bytes: int = Field(gt=0)


@app.post("/containers/{cid}/ressourcen", dependencies=[Depends(require_token)])
def ressourcen_setzen(cid: str, req: RessourcenIn) -> dict[str, Any]:
    """CPU und RAM eines vorhandenen Containers aendern — laufend, pausiert
    oder angehalten (`docker update`).

    Bis zum 2026-10-08 kamen die Grenzen nur beim **Anlegen** in den
    Container. Wer einen Workspace grosszuegiger stellte, sah davon nichts,
    solange der Container lebte — und ein Root-Arbeitsplatz lebt lange.

    Eine Ausnahme: weniger RAM, als ein laufender Container gerade belegt.
    Das hiesse, ihn dem OOM-Killer vorzulegen. Dann `spaeter` — die API setzt
    es beim naechsten Fortsetzen, wenn der Container steht.

    Ueber die Docker-API und nicht `Container.update()`: Die kennt `NanoCpus`
    nicht, und `CpuQuota` neben dem beim Anlegen gesetzten `NanoCpus` lehnt
    Docker ab.
    """
    try:
        c = dc().containers.get(cid)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")
    hc = c.attrs.get("HostConfig") or {}
    werte: dict[str, int] = _cpu_grenzen(req.cores)
    zu_eng = False
    if c.status in ("running", "paused") and req.memory_bytes < int(hc.get("Memory") or 0):
        try:
            belegt = int(((c.stats(stream=False) or {}).get("memory_stats") or {}).get("usage") or 0)
        except APIError:
            belegt = 0
        zu_eng = belegt > req.memory_bytes * 0.9
    if not zu_eng:
        # Swap wie beim Anlegen: Docker setzt ohne Angabe das Doppelte des
        # RAM. Bliebe der alte Wert stehen, waere eine Erhoehung ueber ihn
        # hinaus ungueltig („Memory limit should be smaller than memoryswap").
        werte["Memory"] = req.memory_bytes
        werte["MemorySwap"] = -1 if int(hc.get("MemorySwap") or 0) == -1 else 2 * req.memory_bytes
    api = dc().api
    try:
        antwort = api._post_json(api._url("/containers/{0}/update", c.id), data=werte)
        api._raise_for_status(antwort)
    except APIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    log.info("%s: %.2g Kerne%s", c.name, req.cores,
             "" if zu_eng else f", {req.memory_bytes // 2**20} MiB")
    # Die CPU gilt auch dann sofort, wenn der RAM warten muss.
    return {"status": "spaeter" if zu_eng else "gesetzt"}


@app.post("/containers/{cid}/action/{action}", dependencies=[Depends(require_token)])
def container_action(cid: str, action: str) -> dict[str, str]:
    if action not in {"pause", "unpause", "stop", "start", "restart"}:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unbekannte Aktion")
    try:
        c = dc().containers.get(cid)
        if action == "stop" and (c.labels or {}).get("ota.klasse") == "root":
            # Ein Root-Arbeitsplatz faehrt beim Anhalten seinen eigenen
            # `dockerd` samt innerer Container herunter. Zehn Sekunden (Dockers
            # Vorgabe) reichen dafuer nicht — danach kaeme SIGKILL, und die
            # inneren Container staenden mitten im Schreiben still.
            c.stop(timeout=45)
            # Jetzt ist der Platz endgueltig: Gemessen im Hintergrund, steht
            # der Wert beim Fortsetzen schon bereit (siehe `platz`). Der alte
            # Wert gilt dafuer nicht mehr, auch wenn er juenger als
            # `_PLATZ_FRISCH` ist: Wer gerade aufgeraeumt hat, soll beim
            # Fortsetzen nicht an der Grenze von vorher scheitern.
            _platz_zeit.pop(c.id, None)
            threading.Thread(target=platz, args=(cid, True), daemon=True).start()
        else:
            getattr(c, action)()
            if action in ("start", "restart"):
                lxcfs_ops.einhaengen(dc(), c)
                freigaben_ops.wieder(dc(), c)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")
    except APIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return {"status": action}


@app.delete("/containers/{cid}", dependencies=[Depends(require_token)])
def remove_container(cid: str, daten: bool = False) -> dict[str, str]:
    """Container entfernen. Mit `daten` auch das Docker-Volume eines
    Root-Arbeitsplatzes — sonst bleibt es fuer den naechsten Aufbau stehen
    („Neu aufsetzen" behaelt die Images des Nutzers)."""
    client = dc()
    session_id = ""
    try:
        c = client.containers.get(cid)
        session_id = (c.labels or {}).get("ota.session_id", "")
        c.remove(force=True)
        freigaben_ops.vergessen(c.id)
    except NotFound:
        pass
    except APIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    if daten and session_id:
        try:
            _docker_volume_entfernen(client, docker_volume_name(session_id))
        except APIError as exc:
            log.warning("Docker-Volume von %s bleibt: %s", session_id, exc)
        try:
            datei = _umgebung_datei(session_id)
            datei.unlink(missing_ok=True)
            datei.parent.rmdir()
        except (OSError, HTTPException):
            pass

    # Das Netz geht mit. Bleibt es stehen, bleibt sein Subnetz vergeben — und
    # nach genug Waisen ist der Bereich voll, mit einer Fehlermeldung, die nach
    # einem Docker-Problem aussieht und keines ist.
    if session_id:
        netz_ops.traefik_trennen(client, netz_ops.netzname(session_id))
        netz_ops.netz_entfernen(client, session_id)
    else:
        netz_ops.waisen_aufraeumen(client)
    _firewall_abgleich(client)
    return {"status": "removed"}


# --------------------------------------------------------------------------
# Root-Arbeitsplatz: fortsetzen, messen
# --------------------------------------------------------------------------

def _root_container(client, cid: str):
    try:
        c = client.containers.get(cid)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")
    if (c.labels or {}).get("ota.klasse") != "root":
        raise HTTPException(status.HTTP_409_CONFLICT, "Kein Root-Arbeitsplatz")
    return c


class IdeAiNeuIn(BaseModel):
    ide_ai: dict[str, Any] = {}


@app.post("/containers/{cid}/ide-ai/neu", dependencies=[Depends(require_token)])
def ide_ai_neu(cid: str, body: IdeAiNeuIn) -> dict[str, Any]:
    """IDE-AI in einem laufenden Arbeitsplatz neu einrichten (Dashboard).

    Für jede Klasse: Auch im Standard-Arbeitsplatz kann eine Continue-Kopie
    aus dem Marketplace im Zuhause unsere verdrängen."""
    try:
        c = dc().containers.get(cid)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")
    if not (c.labels or {}).get("ota.session_id"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")
    if c.status != "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "Der Arbeitsplatz läuft nicht.")
    try:
        return ide_ai.neu_einrichten(c, body.ide_ai, _heimat_container(c), _run_as_root)
    except ide_ai.Beschaeftigt:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "IDE-AI wird in diesem Arbeitsplatz gerade eingerichtet. "
                            "Versuch es in einer Minute noch einmal.")


@app.post("/containers/{cid}/fortsetzen", dependencies=[Depends(require_token)])
def fortsetzen(cid: str, body: "FortsetzenRequest | None" = None) -> dict[str, Any]:
    """Einen angehaltenen Root-Arbeitsplatz wieder starten.

    Derselbe Container, dieselbe Kennung, dasselbe Netz — nur die
    Anlagenwerte werden vorher frisch geschrieben. Ein neu gestartetes Netz
    eines Containers ist dabei nicht garantiert dasselbe wie vorher: Router
    und Traefik werden nachgezogen, die Regeln danach gesetzt.
    """
    client = dc_start()
    _sysbox_pruefen(client)
    c = _root_container(client, cid)
    sid = (c.labels or {}).get("ota.session_id", "")
    lauf = _Startlauf(sid, "Fortsetzen", c.name)
    lauf.schritt("netz")
    _umgebung_schreiben(sid)
    try:
        client.networks.get(netz_ops.netzname(sid))
    except NotFound:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Das Netz dieses Arbeitsplatzes gibt es nicht mehr. „Neu aufsetzen“ "
            "baut ihn mit neuem Netz auf; das Zuhause bleibt.",
        )
    netz_ops.anbindung_sichern(client)
    lauf.schritt("container")
    _pids_nachziehen(client, c)
    if c.status not in ("running", "paused"):
        _platz_nachziehen(client, docker_volume_name(sid))
    try:
        if c.status == "paused":
            c.unpause()
        elif c.status != "running":
            c.start()
    except APIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Docker meldet: {exc}") from exc
    # Ein Root-Arbeitsplatz von vor LXCFS hat die Dateien nicht von Docker:
    # nach jedem Start in den neuen Namensraum hängen (lxcfs.py).
    lxcfs_ops.einhaengen(client, c)
    # Ein neuer Start ist ein neuer Namensraum: die geteilten Ordner neu.
    if body is not None and body.freigaben_an:
        freigaben_ops.abgleichen(client, c, body.freigaben or [])
    elif body is not None and body.freigaben is None:
        freigaben_ops.abgleichen(client, c, None)
    _link_shared(c)
    # Erst der Container, dann die Regeln und die Standardroute: Den
    # Namensraum, in den die Route gehoert, gibt es erst jetzt.
    lauf.schritt("einrichten")
    _firewall_abgleich(client)
    _proxy_einrichten(c)
    # Auch beim Fortsetzen: Der Modus der Paketquellen kann sich geaendert
    # haben, waehrend der Platz angehalten war.
    repo = body.repo if body else {}
    _repo_einrichten(c, repo)
    # Mit frischem Token; die Subdomain kann sich geändert haben.
    try:
        traefik_ip = netz_ops.traefik_adresse(netz_ops._subnetz(client, netz_ops.netzname(sid)))
    except ValueError:
        traefik_ip = ""
    git_dienst.im_container(c, (body.git if body else {}) if traefik_ip else {}, traefik_ip,
                            _run_as_root)
    # Auch hier: Ein Root-Arbeitsplatz von vor dieser Aenderung bekommt die
    # fehlende `.bashrc` beim naechsten Fortsetzen.
    _grundausstattung(c, _heimat_container(c))
    _werkzeuge(c)
    # IDE-AI: Konfiguration und, im Hintergrund, die neueste Fassung der Pakete.
    ide_ai.im_container(c, body.ide_ai if body else {}, _heimat_container(c), _run_as_root)
    # opencode: Konfiguration, frische Tokens der Erweiterungen, Paket.
    opencode_ops.im_container(c, (body.opencode if body else {}) if traefik_ip else {},
                              _heimat_container(c), traefik_ip, _run_as_root)
    # Und Selkies auf den Stand der Paketquelle heben (Kapitel 20). Hat sich
    # etwas geaendert, einmal neu starten: Das laufende Selkies ist noch das
    # alte, und das Startskript liest die neuen Dateien nur beim Start. Der
    # Namensraum entsteht dabei neu — Regeln und Route also noch einmal.
    lauf.schritt("selkies")
    if _selkies_heben(c, repo):
        try:
            c.restart(timeout=30)
        except APIError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Docker meldet: {exc}") from exc
        lxcfs_ops.einhaengen(client, c)
        freigaben_ops.wieder(client, c)
        _link_shared(c)
        _firewall_abgleich(client)
    lauf.schritt("desktop")
    _wait_for_vnc(c, port=8080)
    lauf.schritt("ausstattung")
    _tastatur_setzen(c)
    # **Auch beim Fortsetzen.** Bis zum 2026-10-27 liefen Einmal-Skripte nur,
    # wenn ein Container neu entstand. Ein Root-Arbeitsplatz wird aber fast
    # immer fortgesetzt — ein Skript, das die Verwaltung ihm zuwies, kam dort
    # nie an, und in der Oberflaeche stand „0× gelaufen" ohne Grund.
    lauf.schritt("skripte")
    once = _run_once_scripts(c, body.once_scripts if body else [])
    c.reload()
    lauf.ende()
    return {"container_id": c.id, "status": c.status, "once": once}


_df_zwischen: dict[str, Any] = {"zeit": 0.0, "volumes": {}}


def _volume_groessen(client) -> dict[str, int]:
    """Groesse aller Volumes — `docker system df`, so lange zwischengespeichert
    wie ein Messwert frisch bleibt (`OTA_PLATZ_MESSEN_MINUTEN`, Vorgabe 60).

    Die Abfrage rechnet ueber **alle** Volumes des Wirts, auch fremde, und
    sperrt solange die Volumes: Jeder Start, der sein Volume nachsieht, wartet.
    Bis zum 2026-11-20 galt das Ergebnis eine Minute. Nach einem Neustart des
    Agents misst er alle Root-Plaetze nacheinander nach, und jede Messung
    rechnete `df` neu — auf der Produktion mit 36 Plaetzen lief es damit
    praktisch ununterbrochen, und Starts scheiterten. Eine Rechnung liefert
    die Groessen aller Volumes; sie reicht fuer alle Messungen der Stunde.
    """
    if time.time() - _df_zwischen["zeit"] > _PLATZ_FRISCH:
        try:
            daten = client.api.df()
            _df_zwischen["volumes"] = {
                v["Name"]: int((v.get("UsageData") or {}).get("Size") or 0)
                for v in daten.get("Volumes") or []
            }
            _df_zwischen["zeit"] = time.time()
        except APIError as exc:
            log.warning("Volume-Groessen nicht ermittelbar: %s", exc)
    return _df_zwischen["volumes"]


# Der letzte gemessene Platz je Container, und wann.
_platz_zwischen: dict[str, dict[str, int]] = {}
_platz_zeit: dict[str, float] = {}
_platz_misst: set[str] = set()
# **Höchstens eine Messung zur Zeit, und je Platz einmal in der Stunde**
# (`OTA_PLATZ_MESSEN_MINUTEN`).
# Betrieb → Arbeitsplätze fragt alle 15 Sekunden für jeden Root-Platz. Jede
# Messung lässt Docker die Schicht des Containers durchgehen (`ps --size`)
# und `du` über die Docker-Daten laufen — bei grossen Plätzen über eine
# Million Dateien. Am 2026-11-05 stauten sich so zwei Dutzend Messungen,
# Docker antwortete selbst auf `inspect` nicht mehr in 60 s, und neue
# Arbeitsplätze scheiterten mit „Läuft ota-agent?“.
_PLATZ_FRISCH = max(5, int(os.environ.get("OTA_PLATZ_MESSEN_MINUTEN", "") or 60)) * 60
_platz_eine = threading.Semaphore(1)


@app.get("/containers/{cid}/platz", dependencies=[Depends(require_token)])
def platz(cid: str, schnell: bool = False) -> dict[str, int]:
    """Was ein Root-Arbeitsplatz belegt: Schicht des Containers + Docker-Daten.

    **`schnell` fuer den Start.** Die Messung rechnet ueber `docker system df`
    und damit ueber alle Volumes des Wirts — auf dem Testwirt 3 s, auf einem
    Wirt mit vielen Root-Arbeitsplaetzen und fremden Diensten ein Vielfaches.
    Bis zum 2026-10-27 wartete jedes Fortsetzen darauf. Ein angehaltener
    Platz waechst nicht, also genuegt beim Start der letzte Wert; gemessen
    wird im Hintergrund neu. Gibt es noch keinen (erster Start nach einem
    Neustart des Agents), meldet `schnell` 0 — eine Messung darf keinen Start
    verhindern, und beim naechsten Mal gilt der Wert.

    Seit dem 2026-11-05 gilt das immer, nicht nur mit `schnell`: Die Antwort
    ist der letzte Wert, und ist er älter als `_PLATZ_FRISCH`, wird im
    Hintergrund neu gemessen — einer nach dem anderen.
    """
    client = dc()
    c = _root_container(client, cid)
    frisch = time.time() - _platz_zeit.get(c.id, 0) < _PLATZ_FRISCH
    if not frisch and c.id not in _platz_misst:
        _platz_misst.add(c.id)

        def nachmessen() -> None:
            try:
                with _platz_eine:
                    _platz_messen(client, c)
            except Exception as exc:  # noqa: BLE001 — nur ein Messwert
                log.warning("Platz von %s nicht gemessen: %s", c.name, exc)
            finally:
                _platz_misst.discard(c.id)

        threading.Thread(target=nachmessen, daemon=True).start()
    return _platz_zwischen.get(c.id) or {"schicht": 0, "docker": 0, "gesamt": 0}


def _platz_messen(client, c) -> dict[str, int]:
    # Die Groesse der Schicht liefert nur die Liste (`docker ps --size`); das
    # SDK reicht `size` an `inspect_container` nicht durch.
    try:
        eintraege = client.api.containers(all=True, size=True, filters={"id": c.id})
        schicht = int((eintraege[0] if eintraege else {}).get("SizeRw") or 0)
    except APIError:
        schicht = 0
    sid = (c.labels or {}).get("ota.session_id", "")
    # Liegt das Volume unter PLATZ_DOCKER_ROOT, kennt `docker system df` seine
    # Groesse nicht (eingebunden: keine Angabe, umgezogen: die des Verweises).
    ort = _platz_docker_ort(docker_volume_name(sid))
    docker_bytes = _du(ort) if ort else _volume_groessen(client).get(docker_volume_name(sid), 0)
    wert = {"schicht": schicht, "docker": docker_bytes, "gesamt": schicht + docker_bytes}
    _platz_zwischen[c.id] = wert
    _platz_zeit[c.id] = time.time()
    return wert


# --------------------------------------------------------------------------
# Live-Auslastung fuer Betrieb → Arbeitsplaetze
# --------------------------------------------------------------------------
#
# Was jeder laufende Arbeitsplatz **gerade** braucht, und ob ihn seine
# CPU-Grenze bremst. Anlass war der 2026-10-27: Fuenf Leute, die Bilder
# ruckelten, und weder Proxmox noch htop zeigten etwas — die Drosselung sah
# man nur in `cpu.stat` des einzelnen Containers.
#
# `one_shot` statt des ueblichen `docker stats`: Ohne das wartet Docker je
# Container eine Sekunde auf eine zweite Messung. Die Differenz bildet der
# Agent selbst, gegen die letzte Abfrage; die Seite fragt alle paar Sekunden.
# Die erste Abfrage nach dem Start hat deshalb noch keine CPU-Werte.

_auslastung_vorher: dict[str, dict[str, float]] = {}
_wirt_vorher: dict[str, float] = {}
_auslastung_sperre = threading.Lock()


def _wirt_cpu() -> float | None:
    """Auslastung des Wirts in Kernen seit der letzten Abfrage (`/proc/stat`
    ist nicht namensraumgebunden: Der Agent sieht den Wirt)."""
    try:
        with open("/proc/stat", encoding="ascii") as fh:
            werte = [int(x) for x in fh.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    leer = werte[3] + (werte[4] if len(werte) > 4 else 0)
    gesamt = sum(werte[:8])
    vorher = dict(_wirt_vorher)
    _wirt_vorher.update(leer=leer, gesamt=gesamt)
    if not vorher or gesamt <= vorher["gesamt"]:
        return None
    belegt = 1 - (leer - vorher["leer"]) / (gesamt - vorher["gesamt"])
    return round(belegt * (os.cpu_count() or 1), 2)


def _eine_auslastung(client, eintrag: dict[str, Any], jetzt: float) -> dict[str, Any] | None:
    cid = eintrag["Id"]
    try:
        st = client.api.stats(cid, stream=False, one_shot=True)
        hc = client.api.inspect_container(cid).get("HostConfig") or {}
    except (APIError, NotFound):
        return None
    cpu = (st.get("cpu_stats") or {})
    drossel = cpu.get("throttling_data") or {}
    mem = st.get("memory_stats") or {}
    # Wie `docker stats`: ohne den Seitencache, den der Kernel jederzeit
    # zurueckholen kann. Sonst stuende jeder Container nach etwas Plattenarbeit
    # scheinbar an seiner Grenze.
    belegt = int(mem.get("usage") or 0) - int((mem.get("stats") or {}).get("inactive_file") or 0)
    netz = st.get("networks") or {}
    rx = sum(int(n.get("rx_bytes") or 0) for n in netz.values())
    tx = sum(int(n.get("tx_bytes") or 0) for n in netz.values())
    nun = {
        "zeit": jetzt,
        "cpu": float((cpu.get("cpu_usage") or {}).get("total_usage") or 0),
        "perioden": float(drossel.get("periods") or 0),
        "gedrosselt": float(drossel.get("throttled_periods") or 0),
        "rx": float(rx), "tx": float(tx),
    }
    vorher = _auslastung_vorher.get(cid)
    _auslastung_vorher[cid] = nun
    kerne = drossel_anteil = rx_rate = tx_rate = None
    if vorher and nun["zeit"] > vorher["zeit"] and nun["cpu"] >= vorher["cpu"]:
        dauer = nun["zeit"] - vorher["zeit"]
        kerne = round((nun["cpu"] - vorher["cpu"]) / 1e9 / dauer, 2)
        perioden = nun["perioden"] - vorher["perioden"]
        drossel_anteil = round((nun["gedrosselt"] - vorher["gedrosselt"]) / perioden, 3) if perioden > 0 else 0.0
        rx_rate = max(0, int((nun["rx"] - vorher["rx"]) / dauer))
        tx_rate = max(0, int((nun["tx"] - vorher["tx"]) / dauer))
    return {
        "container_id": cid,
        "session_id": (eintrag.get("Labels") or {}).get("ota.session_id", ""),
        "kerne": kerne,
        "kerne_deckel": round(int(hc.get("NanoCpus") or 0) / 1e9, 2) or None,
        "kerne_gewicht": round(int(hc.get("CpuShares") or 0) / 1024, 2) or None,
        "gedrosselt": drossel_anteil,
        "speicher": max(0, belegt),
        "speicher_grenze": int(hc.get("Memory") or 0) or None,
        "prozesse": int((st.get("pids_stats") or {}).get("current") or 0),
        "rx": rx_rate, "tx": tx_rate,
    }


@app.get("/auslastung", dependencies=[Depends(require_token)])
def auslastung() -> dict[str, Any]:
    """Live-Werte aller laufenden Arbeitsplaetze und des Wirts."""
    client = dc()
    eintraege = client.api.containers(filters={"label": "ota.session_id", "status": "running"})
    jetzt = time.monotonic()
    with _auslastung_sperre:
        # Parallel: Jede Abfrage ist ein Weg zum Docker-Daemon, und mit
        # zwanzig Arbeitsplaetzen summierte sich das sonst.
        with ThreadPoolExecutor(max_workers=8) as pool:
            werte = [w for w in pool.map(lambda e: _eine_auslastung(client, e, jetzt), eintraege) if w]
        lebend = {e["Id"] for e in eintraege}
        for alt in [k for k in _auslastung_vorher if k not in lebend]:
            del _auslastung_vorher[alt]
        wirt_kerne = _wirt_cpu()
    gesamt = verfuegbar = 0
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for zeile in fh:
                if zeile.startswith("MemTotal:"):
                    gesamt = int(zeile.split()[1]) * 1024
                elif zeile.startswith("MemAvailable:"):
                    verfuegbar = int(zeile.split()[1]) * 1024
    except OSError:
        pass
    try:
        last = float(open("/proc/loadavg", encoding="ascii").read().split()[0])
    except (OSError, ValueError, IndexError):
        last = None
    return {
        "wirt": {"kerne": os.cpu_count() or 1, "kerne_belegt": wirt_kerne, "last": last,
                 "speicher": gesamt, "speicher_frei": verfuegbar},
        "container": werte,
    }


# --------------------------------------------------------------------------
# Webterminal fuer Administratoren
# --------------------------------------------------------------------------
#
# Eine root-Shell in einem **Arbeitsplatz** — nie in einem Dienst des Stacks.
# Der Agent ist der einzige mit dem Docker-Socket; ein Terminal, das jeden
# Container nimmt, waere ein Weg zu root auf dem Wirt ueber genau diesen
# Dienst. Angenommen werden deshalb nur Container mit `ota.session_id`.
#
# Protokolliert wird **nicht hier**, sondern in der API: Dort ist bekannt,
# wer am anderen Ende sitzt.

@app.websocket("/containers/{cid}/terminal")
async def terminal(ws: WebSocket, cid: str) -> None:
    if not AGENT_TOKEN or not secrets.compare_digest(ws.headers.get("x-agent-token", ""), AGENT_TOKEN):
        await ws.close(code=4403)
        return
    client = dc()
    try:
        c = client.containers.get(cid)
    except NotFound:
        await ws.close(code=4404)
        return
    if "ota.session_id" not in (c.labels or {}) or c.status != "running":
        await ws.close(code=4409)
        return
    await ws.accept()

    exec_id = client.api.exec_create(
        c.id,
        # **Ohne `2>/dev/null` hinter bash**: Bash schreibt seinen Prompt auf
        # stderr. Mit der Umleitung stand im Terminal kein einziger Prompt
        # (gemessen 2026-10-06), und man tippte ins Leere.
        ["/bin/sh", "-c", "cd /root 2>/dev/null || cd /; "
                          "if command -v bash >/dev/null; then exec bash -l; fi; exec sh -l"],
        tty=True, stdin=True, user="0",
        environment={"TERM": "xterm-256color", "LANG": "C.UTF-8"},
    )["Id"]
    stream = client.api.exec_start(exec_id, tty=True, socket=True)
    roh = getattr(stream, "_sock", stream)
    loop = asyncio.get_running_loop()

    async def ausgabe() -> None:
        while True:
            try:
                daten = await loop.run_in_executor(None, roh.recv, 65536)
            except OSError:
                break
            if not daten:
                break
            try:
                await ws.send_bytes(daten)
            except Exception:  # noqa: BLE001 — Gegenseite weg
                break

    leser = asyncio.create_task(ausgabe())
    try:
        while not leser.done():
            empfang = asyncio.create_task(ws.receive())
            fertig, _ = await asyncio.wait({empfang, leser},
                                           return_when=asyncio.FIRST_COMPLETED)
            if empfang not in fertig:
                empfang.cancel()
                break
            nachricht = empfang.result()
            if nachricht.get("type") == "websocket.disconnect":
                break
            if nachricht.get("bytes"):
                await loop.run_in_executor(None, roh.sendall, nachricht["bytes"])
            elif nachricht.get("text"):
                try:
                    groesse = json.loads(nachricht["text"]).get("r")
                    if groesse:
                        client.api.exec_resize(exec_id, height=int(groesse[1]),
                                               width=int(groesse[0]))
                except (ValueError, TypeError, APIError):
                    pass
    finally:
        leser.cancel()
        try:
            import socket as _socket
            roh.shutdown(_socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            roh.close()
        except OSError:
            pass
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------
# Erweiterungen (erweiterungen.py, Handbuch Kapitel 39)
# --------------------------------------------------------------------------

class RoutenIn(BaseModel):
    routen: list[dict[str, Any]] = []


@app.put("/erweiterungen/routen", dependencies=[Depends(require_token)])
def erweiterungen_routen(body: RoutenIn) -> dict[str, Any]:
    return erweiterungen_ops.schreiben(body.routen)


# --------------------------------------------------------------------------
# OTA-Git (git_dienst.py, Handbuch Kapitel 27)
# --------------------------------------------------------------------------

class GitAnRequest(BaseModel):
    domain: str
    umgebung: dict[str, str] = {}
    ota_url: str = ""


class GitEinrichtenRequest(BaseModel):
    oauth: dict[str, str]


@app.get("/git", dependencies=[Depends(require_token)])
def git_status() -> dict[str, Any]:
    client = dc()
    # Nebenbei der Weg zu Keycloak: Ein neu erzeugtes Traefik hat ihn verloren.
    try:
        git_dienst.anmeldeweg(client)
    except (APIError, NotFound) as exc:
        log.warning("OTA-Git: Anmeldeweg nicht nachgezogen: %s", exc)
    return git_dienst.status(client)


@app.post("/git/an", dependencies=[Depends(require_token)])
def git_an(req: GitAnRequest) -> dict[str, Any]:
    client = dc()
    try:
        ergebnis = git_dienst.an(client, req.domain, req.umgebung, req.ota_url)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    except APIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Docker meldet: {exc}") from exc
    if not git_dienst.warten(client):
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT,
                            "Forgejo meldet sich nicht gesund. Protokoll: docker logs ota-git")
    return {**ergebnis, **git_dienst.status(client)}


@app.post("/git/aus", dependencies=[Depends(require_token)])
def git_aus() -> dict[str, Any]:
    return git_dienst.aus(dc())


@app.post("/git/einrichten", dependencies=[Depends(require_token)])
def git_einrichten(req: GitEinrichtenRequest) -> dict[str, Any]:
    try:
        return git_dienst.einrichten(dc(), os.environ.get("OTA_GIT_ADMIN_PW", ""), req.oauth)
    except (RuntimeError, NotFound, APIError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc


class GitGeheimnisseRequest(BaseModel):
    an: bool = False
    modus: str = "warnen"
    uebergehen: bool = True


@app.post("/git/geheimnisse", dependencies=[Depends(require_token)])
def git_geheimnisse(req: GitGeheimnisseRequest) -> dict[str, Any]:
    """Prüfung auf Geheimnisse beim Push abgleichen, Zähler abholen."""
    try:
        return git_dienst.geheimnisse(dc(), req.an, req.modus, req.uebergehen)
    except (RuntimeError, APIError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc


@app.get("/software", dependencies=[Depends(require_token)])
def software() -> list[dict[str, Any]]:
    """Die Anwendungen in jedem **laufenden** Arbeitsplatz (software.py).

    Ein angehaltener Container wird nicht gelesen; die API behält, was sie
    zuletzt von ihm wusste. Scheitert einer, steht der Fehler bei ihm, und
    die anderen kommen trotzdem.
    """
    out = []
    for c in dc().containers.list(filters={"label": "ota.session_id", "status": "running"}):
        eintrag: dict[str, Any] = {"session_id": c.labels.get("ota.session_id", ""),
                                   "container_id": c.id}
        try:
            eintrag["anwendungen"] = software_ops.inventar(c)
        except Exception as exc:  # noqa: BLE001 — ein Container darf die Runde nicht anhalten
            log.warning("Software in %s nicht lesbar: %s", c.name, exc)
            eintrag["fehler"] = str(exc)[:200]
        out.append(eintrag)
    return out


@app.get("/orphans", dependencies=[Depends(require_token)])
def orphans() -> list[dict[str, str]]:
    """Container mit OTA-Kennzeichnung. Die API vergleicht sie mit der Datenbank."""
    out = []
    for c in dc().containers.list(all=True, filters={"label": "ota.session_id"}):
        out.append({
            "container_id": c.id,
            "session_id": c.labels.get("ota.session_id", ""),
            "status": c.status,
        })
    return out


# Hier stand bis zum 2026-09-04 ein Endpunkt `POST /containers/{cid}/exec`, der
# einen **beliebigen Befehl in einem beliebigen Container** ausgefuehrt hat.
# Aufgerufen hat ihn niemand: Anwendungen startet `app_start` weiter unten, und
# das mit einem Befehl aus dem Katalog, nicht aus der Anfrage.
#
# Entfernt statt abgesichert. Ein Endpunkt, der alles kann und den niemand
# braucht, ist die grosszuegigste Zeile im ganzen Dienst — und der Agent ist der
# einzige mit schreibendem Docker-Socket. Wer ihn spaeter wirklich braucht,
# schreibt ihn mit der Einschraenkung, die er dann braucht.


# --------------------------------------------------------------------------
# Arbeitsplatz: Anwendungen auf eigenen Displays (plan.md §9.2)
# --------------------------------------------------------------------------

class AppStartRequest(BaseModel):
    slug: str
    command: str
    # Der Workspace, zu dem diese Anwendung gehoert. Nur dafuer da, ihren
    # Skeleton-Teilbaum zu finden — leer heisst: keinen suchen.
    template_slug: str = ""
    # Ab 1, nicht ab 2: Einzelinstanz-Anwendungen gehoeren auf den
    # Hauptbildschirm des Containers. Das Startskript legt auf einem bereits
    # offenen Display kein zweites an.
    display: int = Field(ge=1, le=9)
    geometry: str = "1280x720"
    title: str = "OTA"
    send_primary: bool = False
    # Welche Streaming-Maschine den Bildschirm bedient. Sie entscheidet, ob
    # ein `Xvnc` aufgemacht wird oder ein `Xvfb` mit eigener Selkies-Instanz —
    # und ueber den Port, auf dem der Strom liegt.
    engine: str = "kasmvnc"


def _run(container, cmd: list[str]) -> tuple[int, str]:
    result = container.exec_run(cmd, user="1000", demux=False)
    return result.exit_code, (result.output or b"").decode("utf-8", "replace")


@app.post("/containers/{cid}/apps", dependencies=[Depends(require_token)])
def start_app(cid: str, req: AppStartRequest) -> dict[str, Any]:
    """Startet ein Display und darauf die Anwendung.

    Beides bei Bedarf: Ein Arbeitsplatz ohne geoeffnete Anwendung haelt kein
    einziges Display offen und kostet damit fast nichts.
    """
    try:
        container = dc().containers.get(cid)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")

    # Ein Port je Bildschirm, getrennt nach Maschine. Traefik legt die Routen
    # dafuer beim Start des Containers auf Vorrat an (siehe _traefik_labels).
    port = (8080 + req.display) if req.engine == "selkies" else (6900 + req.display)

    # Der Teilbaum dieser Anwendung, bevor sie startet — sonst legt sie ihre
    # Voreinstellungen an und der Teilbaum kaeme zu spaet. Er wird nur beim
    # ersten Mal je Zuhause kopiert; die Buchfuehrung steht im Zuhause selbst.
    if req.template_slug:
        try:
            ergebnis = skeleton_ops.apply_app(
                container.id, req.template_slug, req.slug,
                heim=_heimat_container(container))
            if ergebnis.get("kopiert"):
                log.info("Teilbaum von %s ins Zuhause gelegt: %s",
                         req.slug, ", ".join(ergebnis["kopiert"])[:200])
        except Exception as exc:      # noqa: BLE001 — ein Start scheitert daran nicht
            log.warning("Teilbaum von %s nicht kopierbar: %s", req.slug, exc)

    code, out = _run(container, app_scripts.display_script(
        req.display, port, req.geometry, req.title, req.send_primary,
        engine=req.engine,
    ))
    if code != 0 or "display-failed" in out:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Der Bildschirm für {req.slug} liess sich nicht starten: {out[-300:]}",
        )

    code, out = _run(container, app_scripts.app_script(req.display, req.slug, req.command))
    if code != 0:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"{req.slug} liess sich nicht starten: {out[-300:]}",
        )

    return {"display": req.display, "port": port, "result": out.strip().splitlines()[-1:] or ["ok"]}


@app.delete("/containers/{cid}/apps/{display}", dependencies=[Depends(require_token)])
def stop_app(cid: str, display: int, engine: str = "kasmvnc") -> dict[str, str]:
    try:
        container = dc().containers.get(cid)
    except NotFound:
        return {"status": "gone"}
    if engine == "selkies":
        _run(container, app_scripts.stop_selkies_script(display))
    else:
        _run(container, app_scripts.stop_script(display))
    return {"status": "stopped"}


@app.get("/containers/{cid}/apps", dependencies=[Depends(require_token)])
def list_displays(cid: str) -> list[int]:
    """Welche Displays im Container gerade offen sind."""
    try:
        container = dc().containers.get(cid)
    except NotFound:
        return []
    _, out = _run(container, ["bash", "-lc", "ls /tmp/.X11-unix/ 2>/dev/null || true"])
    return sorted(int(x[1:]) for x in out.split() if x.startswith("X") and x[1:].isdigit())


# --------------------------------------------------------------------------
# Zwischenablage-Bruecke (plan.md §10.4)
# --------------------------------------------------------------------------

class BridgeRequest(BaseModel):
    enabled: bool = True
    interval: float = Field(default=0.5, ge=0.2, le=5.0)


@app.post("/containers/{cid}/clipboard-bridge", dependencies=[Depends(require_token)])
def clipboard_bridge(cid: str, req: BridgeRequest) -> dict[str, str]:
    """Startet oder stoppt die Spiegelung der Zwischenablage.

    Sie folgt den Rechten des Workspace: Ist das Kopieren dort abgeschaltet,
    laeuft die Bruecke bewusst nicht.
    """
    try:
        container = dc().containers.get(cid)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")

    if not req.enabled:
        _run(container, clip_scripts.stop_script())
        return {"status": "gestoppt"}

    code, out = _run(container, clip_scripts.install_script(req.interval))
    if code != 0 or "bridge-failed" in out:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Die Zwischenablage-Brücke liess sich nicht starten: {out[-200:]}",
        )
    return {"status": "läuft"}


# --------------------------------------------------------------------------
# Golden Images bauen (plan.md §8)
# --------------------------------------------------------------------------

class BuildRequest(BaseModel):
    tag: str
    base_image: str
    apt_packages: list[str] = []
    vscode_extensions: list[str] = []
    setup_script: str = ""
    # Womit ein Einzelanwendungs-Image seine Anwendung startet. Leer laesst das
    # Startskript des Basisimages stehen.
    start_command: str = ""
    # Arbeitsplatz oder Einzelanwendung. Entscheidet, ob das Startskript des
    # Basisimages ueberschrieben wird — siehe builder.render_dockerfile.
    mode: str = "workspace"
    # Container, die waehrend des Builds angehalten werden. Siehe builder._pause.
    pause_containers: list[str] = []
    # Das eigene Paket-Repository fuer den Bau (Kapitel 26), samt Snapshot,
    # gegen den gebaut wird. Leer heisst: Quellen des Basisimages.
    repo: dict[str, Any] = {}
    repo_snapshot: str = ""


@app.post("/builds", dependencies=[Depends(require_token)])
def start_build(req: BuildRequest) -> dict[str, Any]:
    if builder.busy():
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Es läuft bereits ein Build. Sie laufen bewusst nacheinander, damit "
            "der Host die Sessions weiter bedienen kann.",
        )
    try:
        dc().images.get(req.base_image)
    except ImageNotFound:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Das Basisimage {req.base_image} liegt nicht auf diesem Host.",
        )
    return builder.start(
        req.tag, req.base_image, req.apt_packages,
        req.vscode_extensions, req.setup_script, req.pause_containers, req.mode,
        req.start_command, req.repo, req.repo_snapshot,
    )


class FreezeRequest(BaseModel):
    container_id: str
    tag: str
    comment: str = ""


class SkeletonDirRequest(BaseModel):
    pfad: str = ""
    name: str
    # Leer heisst: im Skeleton des Workspace. Sonst im Teilbaum dieser
    # Anwendung.
    app_slug: str = ""


@app.get("/skeleton/{slug}", dependencies=[Depends(require_token)])
def skeleton_list(slug: str, pfad: str = "", app_slug: str = "") -> dict[str, Any]:
    try:
        return skeleton_ops.listing(slug, pfad, app_slug or None)
    except skeleton_ops.SkeletonError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@app.post("/skeleton/{slug}/upload", dependencies=[Depends(require_token)])
async def skeleton_upload(slug: str, pfad: str = Form(default=""),
                          app_slug: str = Form(default=""),
                          files: list[UploadFile] = File(...)) -> dict[str, Any]:
    raus = []
    for f in files:
        try:
            raus.append(skeleton_ops.save(slug, pfad, f.filename or "",
                                          await f.read(), app_slug or None))
        except skeleton_ops.SkeletonError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return {"dateien": raus}


@app.post("/skeleton/{slug}/dir", dependencies=[Depends(require_token)])
def skeleton_mkdir(slug: str, req: SkeletonDirRequest) -> dict[str, Any]:
    try:
        return skeleton_ops.make_dir(slug, req.pfad, req.name, req.app_slug or None)
    except skeleton_ops.SkeletonError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


class SkeletonKopieRequest(BaseModel):
    nach: str


@app.post("/skeleton/{slug}/kopie", dependencies=[Depends(require_token)])
def skeleton_kopie(slug: str, req: SkeletonKopieRequest) -> dict[str, Any]:
    try:
        return skeleton_ops.kopieren(slug, req.nach)
    except skeleton_ops.SkeletonError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@app.delete("/skeleton/{slug}", dependencies=[Depends(require_token)])
def skeleton_remove(slug: str, pfad: str, app_slug: str = "") -> dict[str, str]:
    try:
        return skeleton_ops.remove(slug, pfad, app_slug or None)
    except skeleton_ops.SkeletonError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@app.get("/freeze/{container_id}/preview", dependencies=[Depends(require_token)])
def freeze_preview(container_id: str) -> dict[str, Any]:
    """Was ein Einfrieren mitnehmen wuerde — bevor es passiert."""
    try:
        return freeze_ops.preview(container_id)
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@app.post("/freeze", dependencies=[Depends(require_token)])
def freeze_commit(req: FreezeRequest) -> dict[str, Any]:
    try:
        result = freeze_ops.commit(req.container_id, req.tag, req.comment)
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc

    # Wie beim Bauen: erst in die eigene Registry, dann gilt es als fertig.
    # Ohne das liegt das Image nur auf diesem Host.
    if builder.REGISTRY:
        state: dict[str, Any] = {"log": ""}
        pushed = builder._push(state, dc(), req.tag)  # noqa: SLF001
        result["push_log"] = state["log"]
        if pushed:
            result["image_ref"] = pushed
    try:
        result["size_bytes"] = dc().images.get(result["image_ref"]).attrs.get("Size", 0)
    except (ImageNotFound, APIError):
        result["size_bytes"] = 0
    return result


@app.get("/builds/{build_id}", dependencies=[Depends(require_token)])
def build_status(build_id: str) -> dict[str, Any]:
    state = builder.status(build_id)
    if state is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Build nicht gefunden")
    return state


# Laufende und abgeschlossene Ladevorgaenge. Ein Kasm-Image bringt ein bis
# drei Gigabyte mit; das dauert Minuten, und solange darf die Oberflaeche
# nicht auf eine Antwort warten.
_pulls: dict[str, dict[str, Any]] = {}


class PullRequest(BaseModel):
    ref: str


def _pull_worker(job_id: str, ref: str) -> None:
    state = _pulls[job_id]
    try:
        # low-level API statt images.pull(): Nur die liefert den Fortschritt
        # schichtweise, und ohne den steht die Oberflaeche minutenlang still.
        for chunk in dc().api.pull(ref, stream=True, decode=True):
            if "error" in chunk:
                state.update(status="failed", detail=str(chunk["error"]))
                return
            note = chunk.get("status") or ""
            layer = chunk.get("id")
            state["detail"] = f"{note} {layer}".strip() if layer else note
        image = dc().images.get(ref)
        state.update(status="ok", detail="geladen",
                     size_bytes=image.attrs.get("Size", 0))
    except (APIError, ImageNotFound) as exc:
        state.update(status="failed", detail=str(exc))
    except Exception as exc:  # noqa: BLE001 — der Arbeiter darf nie sterben
        state.update(status="failed", detail=str(exc))


@app.post("/images/pull", dependencies=[Depends(require_token)])
def pull_image(req: PullRequest) -> dict[str, Any]:
    """Holt ein Image aus seiner Registry auf diesen Host."""
    ref = req.ref.strip()
    if not ref:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Keine Adresse angegeben.")

    job_id = secrets.token_hex(8)
    _pulls[job_id] = {"id": job_id, "ref": ref, "status": "running",
                      "detail": "wird begonnen", "size_bytes": 0}
    threading.Thread(target=_pull_worker, args=(job_id, ref), daemon=True).start()
    return _pulls[job_id]


@app.get("/images/pull/{job_id}", dependencies=[Depends(require_token)])
def pull_status(job_id: str) -> dict[str, Any]:
    state = _pulls.get(job_id)
    if state is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ladevorgang nicht gefunden")
    return state


@app.delete("/images/{ref:path}", dependencies=[Depends(require_token)])
def remove_image(ref: str) -> dict[str, str]:
    """Entfernt eine alte Golden-Image-Version."""
    try:
        dc().images.remove(ref, force=False)
    except ImageNotFound:
        return {"status": "war nicht vorhanden"}
    except APIError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Image nicht entfernbar: {exc}")
    return {"status": "entfernt"}


@app.get("/images/exists/{ref:path}", dependencies=[Depends(require_token)])
def image_exists(ref: str) -> dict[str, Any]:
    """Liegt dieses Image im Image-Store?

    Gebraucht fuer die Nachpruefung nach einem Build: Auf einem Host, auf dem
    ein anderes System Images aufraeumt, kann ein erfolgreich gebautes Image
    Sekunden spaeter wieder verschwunden sein.
    """
    try:
        image = dc().images.get(ref)
    except ImageNotFound:
        return {"exists": False}
    return {"exists": True, "size_bytes": image.attrs.get("Size", 0)}


# --------------------------------------------------------------------------
# Sicherung und Wiederherstellung (plan.md §11.2)
# --------------------------------------------------------------------------

class ProfileBackupRequest(BaseModel):
    username: str
    scope: str = "user"


class ProfileRestoreRequest(BaseModel):
    username: str
    archive: str
    scope: str = "user"


class ContainerBackupRequest(BaseModel):
    container_id: str
    username: str
    template_slug: str


class ContainerRestoreRequest(BaseModel):
    container_id: str
    archive: str


@app.get("/backups/root", dependencies=[Depends(require_token)])
def backup_root() -> dict[str, Any]:
    return backup_ops.root_info()


@app.get("/backups/files", dependencies=[Depends(require_token)])
def backup_files() -> list[dict[str, Any]]:
    return backup_ops.list_files()


@app.post("/backups/profile", dependencies=[Depends(require_token)])
def backup_profile(req: ProfileBackupRequest) -> dict[str, Any]:
    try:
        return backup_ops.backup_profile(req.username, req.scope)
    except FileNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Sicherung fehlgeschlagen: {exc}") from exc


@app.post("/backups/profile/restore", dependencies=[Depends(require_token)])
def restore_profile(req: ProfileRestoreRequest) -> dict[str, Any]:
    try:
        return backup_ops.restore_profile(req.username, req.archive, req.scope)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Wiederherstellung fehlgeschlagen: {exc}") from exc


@app.post("/backups/container", dependencies=[Depends(require_token)])
def backup_container(req: ContainerBackupRequest) -> dict[str, Any]:
    try:
        container = dc().containers.get(req.container_id)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")
    try:
        return backup_ops.backup_container(container, req.username, req.template_slug)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Sicherung fehlgeschlagen: {exc}") from exc


@app.post("/backups/container/restore", dependencies=[Depends(require_token)])
def restore_container(req: ContainerRestoreRequest) -> dict[str, Any]:
    try:
        container = dc().containers.get(req.container_id)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Container nicht gefunden")
    try:
        return backup_ops.restore_container(container, req.archive)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Wiederherstellung fehlgeschlagen: {exc}") from exc


class DatabaseBackupRequest(BaseModel):
    db_container: str
    db_user: str
    db_name: str


@app.post("/backups/git", dependencies=[Depends(require_token)])
def backup_git(req: DatabaseBackupRequest) -> dict[str, Any]:
    try:
        return backup_ops.backup_git(dc(), req.db_container, req.db_user)
    except NotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"OTA-Git: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Sicherung von OTA-Git fehlgeschlagen: {exc}") from exc


@app.put("/backups/erweiterung/{slug}", dependencies=[Depends(require_token)])
async def backup_erweiterung(slug: str, request: Request) -> dict[str, Any]:
    if not re.fullmatch(r"[a-z][a-z0-9]{1,30}", slug):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ungültige Kennung")
    teile: list[bytes] = []
    async for stueck in request.stream():
        teile.append(stueck)
    try:
        return await asyncio.to_thread(backup_ops.backup_erweiterung, slug, teile)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Sicherung der Erweiterung {slug} fehlgeschlagen: {exc}") from exc


@app.post("/backups/database", dependencies=[Depends(require_token)])
def backup_database(req: DatabaseBackupRequest) -> dict[str, Any]:
    try:
        container = dc().containers.get(req.db_container)
    except NotFound:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Der Datenbank-Container {req.db_container} läuft nicht.",
        )
    try:
        return backup_ops.backup_database(container, req.db_user, req.db_name)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Datenbanksicherung fehlgeschlagen: {exc}") from exc


@app.delete("/backups/file", dependencies=[Depends(require_token)])
def delete_backup(path: str) -> dict[str, str]:
    try:
        return backup_ops.delete_file(path)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


# --------------------------------------------------------------------------
# Platz im Zuhause
# --------------------------------------------------------------------------

# `du` ueber ein gewachsenes Profil dauert. Nicht lange — aber lange genug,
# dass es beim Start einer Session auffiele, und der Wert aendert sich
# waehrend einer Sitzung kaum. Deshalb ein Puffer je Nutzer.
_USAGE_TTL = 600.0
_usage: dict[str, tuple[float, int]] = {}


def _du(path: str) -> int:
    """Belegter Platz in Bytes, oder 0, wenn es den Pfad nicht gibt.

    `du` statt eines Spaziergangs in Python: Es zaehlt Hardlinks nur einmal
    und ist bei zehntausenden kleinen Dateien um Groessenordnungen schneller.

    Gezaehlt werden **belegte Bloecke**, nicht die scheinbare Groesse
    (`--apparent-size`). Der Unterschied ist bei einer duennen Datei erheblich,
    und die Frage lautet hier: Wie viel Platz auf der Platte ist weg?
    """
    if not os.path.isdir(path):
        return 0
    try:
        out = subprocess.run(
            ["du", "-s", "--block-size=1", "--", path],
            capture_output=True, text=True, timeout=120,
        )
    except (subprocess.SubprocessError, OSError):
        return 0
    head = (out.stdout or "").split("\t", 1)[0].strip()
    try:
        return int(head)
    except ValueError:
        return 0


@app.post("/profiles/kerne-raeumen", dependencies=[Depends(require_token)])
def kerne_raeumen() -> dict[str, int]:
    """Speicherabbilder aus allen Zuhausen. Ruft die API einmal am Tag."""
    ergebnis = kerne.raeumen(PROFILES_ROOT)
    if ergebnis["dateien"]:
        _usage.clear()
    return ergebnis


class KontoDatenRequest(BaseModel):
    name: str = ""
    sofort: bool = False


@app.post("/konten/{kennung}/daten-entfernen", dependencies=[Depends(require_token)])
def konto_daten_entfernen(kennung: str, req: KontoDatenRequest) -> dict[str, Any]:
    """Zuhause und Ablage eines gelöschten Kontos in den Papierkorb
    (konto_daten.py). Ruft die API beim Löschen, wenn die Verwaltung es so
    eingestellt hat."""
    try:
        ergebnis = konto_daten.entfernen(kennung, req.name, req.sofort)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Keine gültige Kennung") from exc
    except OSError as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Daten nicht verschoben: {exc}") from exc
    _usage.clear()
    return ergebnis


@app.post("/konten/papierkorb-leeren", dependencies=[Depends(require_token)])
def konten_papierkorb_leeren(tage: int) -> dict[str, Any]:
    """Was länger als `tage` im Papierkorb liegt, endgültig löschen. Ruft die
    API einmal am Tag."""
    return konto_daten.leeren(tage)


@app.get("/konten/papierkorb", dependencies=[Depends(require_token)])
def konten_papierkorb() -> list[dict[str, Any]]:
    return konto_daten.inhalt()


@app.get("/konten/{kennung}/verzeichnis", dependencies=[Depends(require_token)])
def konto_verzeichnis(kennung: str) -> dict[str, Any]:
    """Dateiliste von Zuhause und Ablage, für die Auskunft nach Art. 15."""
    try:
        return konto_daten.verzeichnis(kennung)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Keine gültige Kennung") from exc


@app.get("/profiles/{username}/usage", dependencies=[Depends(require_token)])
def profile_usage(username: str, fresh: bool = False) -> dict[str, Any]:
    """Wie viel Platz das Zuhause eines Nutzers belegt.

    `fresh=true` umgeht den Puffer — fuer die Anzeige in der Verwaltung, wo
    jemand ausdruecklich nachsieht und auf eine Sekunde warten kann.
    """
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", username or ""):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Kein gültiger Benutzername")

    root = os.path.join(PROFILES_ROOT, username)
    now = time.monotonic()
    hit = _usage.get(username)
    if not fresh and hit is not None and now - hit[0] < _USAGE_TTL:
        return {"username": username, "bytes": hit[1], "gemessen": "gepuffert"}

    # Erst die Speicherabbilder weg — sie hat niemand angelegt, und sie
    # sollen niemanden aussperren (kerne.py).
    kerne.raeumen(root)
    size = _du(root)
    _usage[username] = (now, size)
    return {"username": username, "bytes": size, "gemessen": "jetzt"}
