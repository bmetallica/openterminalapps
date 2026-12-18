from __future__ import annotations

import base64
import contextlib
import json
import logging
import math
import os
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession, object_session

from .. import (agent_client, audit, erweiterungen, git, ide_ai, opencode, paketquellen, ressourcen,
               settings_store)
from . import freigaben as geteilte_ordner
from .firewall import schieben as firewall_schieben
from ..config import settings
from ..db import get_db
from ..deps import current_user
from ..models import (
    AppStream, EigenerName, NetLease, NetProfile, OnceScriptRun, Session as SessionModel,
    Template, TemplateApp, User,
)
from ..schemas import SessionOut, SessionStartIn, StreamOut
from ..security import (
    daten_freigabe, darf_root, effective_resources, needs_totp, owns_session, profile_path,
    user_can_see_app, user_can_see_template, vnc_secret,
)

router = APIRouter(prefix="/api/sessions", tags=["sessions"])
log = logging.getLogger("ota.sessions")

LIVE = ("starting", "running", "paused")
# Ein Root-Arbeitsplatz, der nicht laeuft, aber mit allem, was darin
# installiert wurde, auf den naechsten Start wartet (Kapitel 25). Zaehlt nicht
# als „live": Er belegt weder Speicher noch eine der Sitzungen je Nutzer.
ANGEHALTEN = "angehalten"

# Wie viele Anwendungen ein Arbeitsplatz gleichzeitig offen haben darf.
# Jede belegt ein eigenes Display und einen eigenen Websocket-Port.
MAX_APP_DISPLAYS = 6

# Der KasmVNC-Client stellt sich anders ein, sobald er in einem iframe laeuft
# (ui.js: `window.self !== window.top`). Er schaltet dann drei Dinge ab, die
# fuer OTA nicht verhandelbar sind:
#
#   clipboard_up / clipboard_down   `rfb.clipboardDown` bleibt false, und
#       `clipboardReceive()` verwirft alles, was der Server schickt. Der Weg
#       aus der Session heraus ist tot, ohne dass irgendwo ein Fehler steht.
#   resize                          faellt von "remote" auf "off". Der ferne
#       Bildschirm behaelt dann seine Startgroesse und sitzt mit schwarzem
#       Rand mitten im Fenster. Genau das hat sich beim Arbeiten falsch
#       angefuehlt: eine Anwendung, die nicht mitwaechst.
#
# Alle drei lassen sich per URL ueberschreiben, denn `initSetting()` liest
# zuerst die Adresse und erst danach den gespeicherten Vorgabewert.
# `clipboard_seamless` bleibt bewusst aus: den Abgleich mit der System-
# zwischenablage macht die Bruecke im Elternfenster, das dafuer auch die
# Rechte hat.
#
# `idle_disconnect` ist der vierte — und der teuerste. KasmVNC trennt von
# sich aus nach 20 Minuten **ohne Eingabe**:
#
#     const s = (Date.now() - rfb.lastActiveAt) / 1000
#     let l = 1200
#     if (Number.isFinite(parseFloat(rfb.idleDisconnect)))
#         l = parseFloat(rfb.idleDisconnect) * 60
#     if (s > l) window.location.replace("disconnect…")
#
# Gezaehlt werden nur Maus und Tastatur. Wer einem langen Build zusieht, ohne
# das Fenster anzufassen, fliegt heraus — und weil `reconnect` im Client aus
# ist, bleibt das Bild danach einfach weg. Fuer den Benutzer sah das aus, als
# haette OTA die Session beendet, lange vor der eingestellten Grenze.
#
# Ueber die Laufzeit einer Session entscheidet OTA, nicht der Client: Solange
# ein Fenster offen ist, kommt alle 30 Sekunden ein Herzschlag, und erst wenn
# der ausbleibt, greift `idle_minutes` der Vorlage (api/ota/main.py).
#
# Ueber die Adresse laesst sich die Uhr nur bis 60 Minuten stellen: Das Feld
# ist im Client ein `<select>` mit genau vier Werten (10, 20, 30, 60). Ein
# Wert, den es dort nicht gibt, wird nicht etwa uebernommen, sondern faellt
# auf den **ersten** Eintrag zurueck — aus einem gut gemeinten `525600` wurden
# gemessene 10 Minuten, also die Halbierung dessen, was ohne den Parameter da
# gestanden haette. Eine `0` waere noch schlimmer: `parseFloat("0")` ist
# endlich, die Grenze damit null Sekunden, die Verbindung faellt sofort.
#
# 60 Minuten sind deshalb nur die Untergrenze. Ganz aus macht sie der Viewer,
# sobald das Bild steht — er schickt dem Client eine Nachricht, die an dem
# `<select>` vorbeigeht (siehe web/src/screens/SessionViewer.tsx).
STREAM_ARGS = (
    "&clipboard_up=1&clipboard_down=1&clipboard_seamless=0"
    "&resize=remote&idle_disconnect=60"
)


# Wohin die API schaut, um zu erfahren, ob eine Route schon steht.
TRAEFIK_API = os.environ.get("OTA_TRAEFIK_API", "http://traefik:8081")
ROUTE_TIMEOUT = 25.0


def _wait_for_route(sess_id: uuid.UUID, timeout: float = ROUTE_TIMEOUT) -> bool:
    """Wartet, bis Traefik die Route dieser Session kennt.

    Warum das noetig ist: Der Docker-Provider bemerkt einen neuen Container
    erst beim naechsten Durchlauf. In der Luecke dazwischen passt kein
    Session-Router, und der Schutzwall aus `session-guard.yml` antwortet mit
    "Diese Sitzung läuft nicht mehr" — fuer den Anwender sieht das aus, als
    waere die Session sofort wieder gestorben. Genau das ist passiert.

    Die API meldet die Session deshalb erst als `running`, wenn sie auch
    erreichbar ist. Scheitert das Warten, wird der Start trotzdem nicht
    abgebrochen: Der Container laeuft ja. Die Session bleibt dann auf
    `starting`, und das Dashboard versucht es weiter.
    """
    name = f"s-{sess_id.hex}@docker"
    deadline = time.monotonic() + timeout
    url = f"{TRAEFIK_API}/api/http/routers/{name}"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as res:
                if res.status == 200:
                    data = json.load(res)
                    if data.get("status") == "enabled":
                        return True
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(0.5)
    return False


def _stream_out(s: SessionModel, st: AppStream) -> StreamOut:
    data = StreamOut.model_validate(st)
    # Selkies liefert seine eigene Oberfläche unter der Wurzel der Route aus
    # und findet seinen Signalisierungsweg selbst. Die KasmVNC-Parameter
    # dorthin zu hängen wäre nicht nur nutzlos, sondern irreführend.
    if s.template.stream_engine == "selkies":
        data.url = (f"/s/{s.id}/" if st.display_num <= 1
                    else f"/s/{s.id}/a/{st.display_num}/")
        return data
    if st.display_num <= 1:
        # Display 1 ist der Hauptbildschirm des Containers und hat bereits
        # eine eigene Route.
        data.url = f"/s/{s.id}/?path=s/{s.id}/websockify{STREAM_ARGS}"
    else:
        data.url = (f"/s/{s.id}/a/{st.display_num}/"
                    f"?path=s/{s.id}/a/{st.display_num}/websockify{STREAM_ARGS}")
    return data


def _eigener_name(s: SessionModel) -> str | None:
    """Wie der Besitzer der Sitzung diesen Arbeitsplatz für sich nennt."""
    db = object_session(s)
    eintrag = db.get(EigenerName, (s.user_id, s.template_id)) if db else None
    return eintrag.name if eintrag else None


def _out(s: SessionModel) -> SessionOut:
    return SessionOut(
        eigener_name=_eigener_name(s),
        id=s.id,
        template_id=s.template_id,
        template_name=s.template.friendly_name,
        template_icon=s.template.icon,
        template_mode=s.template.mode,
        username=s.user.username,
        status=s.status,
        cores=s.cores,
        memory_bytes=s.memory_bytes,
        started_at=s.started_at,
        last_seen_at=s.last_seen_at,
        error=s.error,
        # Damit im Dashboard steht, was gilt. Ohne Profil ist es die Vorgabe:
        # Internet ja, Firmennetz nein.
        netzprofil=(s.template.net_profile.name
                    if s.template and s.template.net_profile else "Vorgabe"),
        netzstufe=(s.template.net_profile.stufe
                   if s.template and s.template.net_profile else "internet"),
        # Der KasmVNC-Client haengt seinen Websocket-Pfad an die Wurzel der
        # Seite, nicht an den aktuellen Pfad. Ohne diesen Parameter versucht er
        # wss://host/websockify — das landet bei der Weboberflaeche, die mit
        # 200 statt mit einem Upgrade antwortet, und es fliesst kein Bild.
        #
        # Selkies braucht nichts davon: Es liefert seine eigene Oberflaeche
        # unter der Wurzel aus und findet seinen Signalisierungsweg selbst.
        # Die KasmVNC-Parameter dort anzuhaengen waere nicht nur nutzlos,
        # sondern irrefuehrend — sie wuerden aussehen, als taeten sie etwas.
        url=(f"/s/{s.id}/" if s.template.stream_engine == "selkies"
             else f"/s/{s.id}/?path=s/{s.id}/websockify{STREAM_ARGS}"),
        # **Nur laufende.** Beendete Eintraege bleiben in der Tabelle stehen,
        # damit ein erneuter Start Display und Port wiederfindet — nach aussen
        # sind sie keine offene Anwendung. Bei einem normalen Arbeitsplatz
        # fiel das nie auf, weil jede Sitzung leer anfaengt. Ein
        # Root-Arbeitsplatz behaelt seine Sitzung ueber das Anhalten hinweg:
        # Nach dem Fortsetzen stand VS Code deshalb als „laeuft" da, sein
        # Bildschirm existierte aber nicht mehr — schwarze Seite (gemessen
        # 2026-10-07).
        streams=[_stream_out(s, x) for x in s.streams if x.status == "running"],
        stream_engine=s.template.stream_engine,
        klasse=s.template.klasse,
    )


def _offene_einmal_skripte(db: DbSession, tpl, user) -> list[dict[str, str]]:
    """Welche Einmal-Skripte dieser Nutzer noch nicht hatte.

    Gebucht wird je Nutzer und Skript, nicht je Session: Wer drei
    Arbeitsplätze derselben Vorlage nacheinander startet, bekommt es einmal.
    Ein neues Skript ist ein neuer Eintrag und läuft wieder für alle — genau
    dafür gibt es sie.
    """
    if not tpl.once_scripts:
        return []

    erledigt = set(db.scalars(
        select(OnceScriptRun.script_id).where(OnceScriptRun.user_id == user.id)
    ).all())
    return [
        {"id": str(x.id), "name": x.name, "body": x.body}
        for x in tpl.once_scripts
        if x.is_enabled and x.body.strip() and x.id not in erledigt
    ]


def _buche_einmal_skripte(db: DbSession, user, ergebnisse: list[dict]) -> None:
    """Hält fest, was gelaufen ist — auch das, was schiefging.

    Ein gescheitertes Skript wird trotzdem gebucht. Sonst liefe ein kaputtes
    bei **jedem** Start jedes Nutzers erneut, und aus einem Fehler würde eine
    Dauerbelastung. Sichtbar bleibt er: Die Verwaltung sieht Rückgabewert und
    Ausgabe und kann ausdrücklich „nochmal" sagen.

    Nicht gebucht wird, was gar nicht zustande kam — der Agent berichtet dann
    kein Ergebnis, und der nächste Start versucht es wieder.
    """
    for eintrag in ergebnisse:
        try:
            script_id = uuid.UUID(str(eintrag.get("id")))
        except (ValueError, TypeError):
            continue
        db.add(OnceScriptRun(
            script_id=script_id, user_id=user.id,
            exit_code=int(eintrag.get("exit_code") or 0),
            output=str(eintrag.get("output") or "")[:8000],
        ))
    if ergebnisse:
        try:
            db.commit()
        except IntegrityError:
            # Zwei Starts gleichzeitig — die Eindeutigkeit hat entschieden.
            # Das Skript ist dann trotzdem gelaufen, und mehr als einmal
            # gebucht muss es nicht sein.
            db.rollback()


def _traefik_labels(sess_id: uuid.UUID, user_id: uuid.UUID, vnc_user: str,
                    secret: str, engine: str = "kasmvnc") -> dict[str, str]:
    """Routing-Regeln fuer diese eine Session.

    Der Authorization-Header wird von Traefik gesetzt, nicht vom Browser.
    Das Passwort der Streaming-Maschine verlaesst den Server damit nie.

    `engine` entscheidet ueber Ziel-Port und -Schema:

    * **kasmvnc** — 6901, HTTPS (KasmVNC beendet TLS selbst und laesst sich
      nicht davon abbringen).
    * **selkies** — 8080, HTTP. Traefik beendet TLS; Selkies laeuft dahinter
      im Klartext (`--enable_https=false`). Es gibt dort auch keine
      zusaetzlichen Displays: Selkies uebertraegt genau einen Bildschirm.
    """
    sid = str(sess_id)
    name = f"s-{sess_id.hex}"
    basic = base64.b64encode(f"{vnc_user}:{secret}".encode()).decode()
    port, schema = ("8080", "http") if engine == "selkies" else ("6901", "https")

    labels = {
        "traefik.enable": "true",
        "traefik.docker.network": "ota_public",

        f"traefik.http.routers.{name}.rule": f"PathPrefix(`/s/{sid}`)",
        f"traefik.http.routers.{name}.entrypoints": "websecure",
        f"traefik.http.routers.{name}.tls": "true",
        # Hoeher als die Web-App, die auf "/" liegt.
        f"traefik.http.routers.{name}.priority": "100",
        # Pflicht, sobald der Container mehr als einen Dienst definiert.
        # Ohne diese Zeile verweigert Traefik die Zuordnung und verwirft
        # ALLE Router dieses Containers — auch diesen hier.
        f"traefik.http.routers.{name}.service": name,
        f"traefik.http.routers.{name}.middlewares":
            f"ota-authz@file,{name}-strip@docker,{name}-basic@docker",

        f"traefik.http.middlewares.{name}-strip.stripprefix.prefixes": f"/s/{sid}",
        f"traefik.http.middlewares.{name}-basic.headers."
        f"customrequestheaders.Authorization": f"Basic {basic}",

        f"traefik.http.services.{name}.loadbalancer.server.port": port,
        f"traefik.http.services.{name}.loadbalancer.server.scheme": schema,
        f"traefik.http.services.{name}.loadbalancer.serverstransport": "ota-insecure@file",

        "ota.session_id": sid,
        "ota.user_id": str(user_id),
        "ota.engine": engine,
    }

    # Routen für die App-Displays gleich mitgeben. Labels lassen sich an einem
    # laufenden Container nicht mehr ändern, deshalb werden sie hier auf Vorrat
    # angelegt — sie kosten nichts, solange kein Display dahinter läuft.
    #
    # **Auch bei Selkies.** Hier stand einmal, Selkies übertrage genau einen
    # Bildschirm und weitere Routen zeigten ins Leere. Das stimmt für *eine*
    # Selkies-Instanz — aber das Arbeitsplatzmodell von OTA ist ein Bildschirm
    # je Anwendung, formatfüllend und mehrere gleichzeitig. Also läuft je
    # Anwendung eine eigene Instanz auf einem eigenen Port, und die Route
    # dahin wird hier angelegt wie bei KasmVNC auch.
    app_port, app_schema = ((8080, "http") if engine == "selkies"
                            else (6900, "https"))
    for display in range(2, 2 + MAX_APP_DISPLAYS):
        an = f"{name}-a{display}"
        labels.update({
            f"traefik.http.routers.{an}.rule": f"PathPrefix(`/s/{sid}/a/{display}`)",
            f"traefik.http.routers.{an}.entrypoints": "websecure",
            f"traefik.http.routers.{an}.tls": "true",
            # Höher als die Session-Wurzel, sonst gewinnt deren PathPrefix.
            f"traefik.http.routers.{an}.priority": "200",
            f"traefik.http.routers.{an}.service": an,
            f"traefik.http.routers.{an}.middlewares":
                f"ota-authz@file,{an}-strip@docker,{name}-basic@docker",
            f"traefik.http.middlewares.{an}-strip.stripprefix.prefixes": f"/s/{sid}/a/{display}",
            f"traefik.http.services.{an}.loadbalancer.server.port": str(app_port + display),
            f"traefik.http.services.{an}.loadbalancer.server.scheme": app_schema,
            f"traefik.http.services.{an}.loadbalancer.serverstransport": "ota-insecure@file",
        })

    return labels


def _subnetz(db: DbSession, user: User, tpl: Template) -> str:
    """Das Subnetz, das diesem Menschen an diesem Arbeitsplatz gehoert.

    **Dauerhaft.** Ohne das bekaeme jede Sitzung irgendein freies Stueck, und
    die Adresse waere nach jedem Feierabend eine andere — unbrauchbar fuer
    eine vorgelagerte Firewall und verwirrend in der Uebersicht.

    Vergeben wird die kleinste freie Nummer. Ist der Bereich voll, gibt es
    keine feste Nummer mehr und der Agent sucht sich selbst eine — lieber eine
    wechselnde Adresse als kein Arbeitsplatz.
    """
    lease = db.scalar(select(NetLease).where(
        NetLease.user_id == user.id, NetLease.template_id == tpl.id))
    if lease is None:
        belegt = {n for (n,) in db.execute(select(NetLease.idx)).all()}
        frei = next((i for i in range(0, 256) if i not in belegt), None)
        if frei is None:
            return ""
        lease = NetLease(user_id=user.id, template_id=tpl.id, idx=frei)
        db.add(lease)
        db.flush()
    pool = os.environ.get("OTA_SESSION_POOL", "10.99.0.0/16").split("/")[0]
    a, b, _c, _d = pool.split(".")
    return f"{a}.{b}.{lease.idx}.0/24"


def _netzprofil(tpl: Template) -> dict:
    """Was diese Sitzung im Netz darf — aufgeloest fuer den Agent.

    Ohne zugewiesenes Profil gilt die Vorgabe der Anlage: **internet** —
    Internet ja, Firmennetz nein, Nachbarsitzung nein, Wirt nein. Das ist die
    strengere der beiden naheliegenden Vorgaben, und sie ist die richtige:
    Eine Anlage, die im Auslieferungszustand offen steht, wird nie geschlossen.

    Namen und Adressen werden getrennt uebergeben. Adressen werden zu Regeln,
    Namen gehen an den eigenen Resolver — er traegt sie beim Beantworten in
    eine Menge ein, mit der Lebensdauer der Antwort. Eine Aufloesung auf
    Vorrat waere bei jedem Ziel hinter einem Lastverteiler falsch.
    """
    profil: NetProfile | None = tpl.net_profile
    if profil is None:
        return {"stufe": "internet", "freigaben": [], "namen": []}

    freigaben, namen = [], []
    for regel in profil.regeln or []:
        ziel = str(regel.get("ziel", "")).strip()
        if not ziel:
            continue
        if any(c.isalpha() for c in ziel.replace(":", "")):
            namen.append(ziel)
        else:
            freigaben.append({
                "ziel": ziel,
                "ports": regel.get("ports", "*"),
                "protokoll": regel.get("protokoll", "beide"),
            })
    return {"stufe": profil.stufe, "freigaben": freigaben, "namen": namen}


# --------------------------------------------------------------------------
# Fortschritt eines Starts (der Balken auf der Startseite)
# --------------------------------------------------------------------------
#
# Ein Start ist ein einziger, langer Aufruf. Waehrenddessen fragt die Seite
# hier nach, wie weit er ist. Den Schluessel kennt sie vorher schon: Mensch und
# Vorlage — die Kennung der Session entsteht erst unterwegs. Eine API, ein
# Prozess (api/Dockerfile): Der Speicher dieses Moduls genuegt.
#
# Die Schritte im Agent heissen wie dort (`_Startlauf`); davor prueft die API,
# danach wartet sie auf die Route.

SCHRITTE_NEU = ["pruefen", "image", "netz", "container", "einrichten",
                "desktop", "ausstattung", "skripte", "route"]
SCHRITTE_FORTSETZEN = ["pruefen", "netz", "container", "einrichten", "selkies",
                       "desktop", "ausstattung", "skripte", "route"]
# Wie lange ein Schritt ungefaehr dauert, in Sekunden. Nur fuer den Balken:
# Innerhalb eines Schritts naehert er sich seinem Ende, ohne es zu erreichen.
_ERWARTET = {"pruefen": 1, "image": 1, "netz": 1, "container": 2,
             "einrichten": 2, "selkies": 1, "desktop": 6, "ausstattung": 3,
             "skripte": 2, "route": 2}

_starts: dict[tuple[str, str], dict] = {}


@contextlib.contextmanager
def _startlauf(user_id, template_id, art: str):
    """Meldet einen Start an und am Ende wieder ab — mit Zeile im Protokoll."""
    key = (str(user_id), str(template_id))
    eigen = key not in _starts
    jetzt = time.monotonic()
    if eigen:
        _starts[key] = {"art": art, "phase": "pruefen", "sid": "", "beginn": jetzt,
                        "seit": jetzt, "dauer": {}}
    else:
        _starts[key]["art"] = art
    try:
        yield
    finally:
        if eigen:
            eintrag = _starts.pop(key, None) or {}
            _phase_schliessen(eintrag)
            if eintrag.get("sid"):
                log.info("%s %s in %.1f s: %s",
                         "Fortsetzen" if eintrag["art"] == "fortsetzen" else "Start",
                         eintrag["sid"][:8], time.monotonic() - eintrag["beginn"],
                         " · ".join(f"{k} {v:.1f}" for k, v in eintrag["dauer"].items()))


def _phase_schliessen(eintrag: dict) -> None:
    if eintrag.get("phase"):
        eintrag["dauer"][eintrag["phase"]] = time.monotonic() - eintrag["seit"]


def _phase(user_id, template_id, phase: str, sid=None) -> None:
    eintrag = _starts.get((str(user_id), str(template_id)))
    if eintrag is None:
        return
    _phase_schliessen(eintrag)
    eintrag["phase"], eintrag["seit"] = phase, time.monotonic()
    if sid:
        eintrag["sid"] = str(sid)


@router.get("/fortschritt")
def start_fortschritt(template_id: uuid.UUID,
                      user: User = Depends(current_user)) -> dict:
    """Wie weit der laufende Start dieser Vorlage ist. `aktiv: false`, wenn
    gerade keiner laeuft."""
    eintrag = _starts.get((str(user.id), str(template_id)))
    if eintrag is None:
        return {"aktiv": False}
    schritte = SCHRITTE_FORTSETZEN if eintrag["art"] == "fortsetzen" else SCHRITTE_NEU
    schritt, sekunden = eintrag["phase"], time.monotonic() - eintrag["seit"]
    if schritt == "agent":
        # Im Agent: dessen Schritt. Antwortet er nicht, bleibt der Balken
        # beim ersten Schritt des Agents stehen — kein Grund fuer einen Fehler.
        try:
            antwort = agent_client.fortschritt(eintrag["sid"])
            schritt = antwort.get("schritt") or ""
            sekunden = float(antwort.get("sekunden") or 0)
        except HTTPException:
            schritt = ""
        if schritt in schritte:
            eintrag["zuletzt"] = schritt
        else:
            # Noch nicht angefangen, oder im Agent schon fertig, waehrend die
            # API ihre Antwort verbucht: Der Balken bleibt, wo er war, statt
            # zurueckzuspringen.
            schritt, sekunden = eintrag.get("zuletzt") or schritte[1], 0.0
    index = schritte.index(schritt) if schritt in schritte else 0
    gesamt = sum(_ERWARTET[s] for s in schritte)
    erwartet = _ERWARTET[schritte[index]]
    fertig = sum(_ERWARTET[s] for s in schritte[:index]) \
        + erwartet * (1 - math.exp(-sekunden / erwartet))
    return {"aktiv": True, "art": eintrag["art"], "schritte": schritte,
            "schritt": schritte[index], "anteil": round(min(fertig / gesamt, 0.99), 3),
            "sekunden": round(time.monotonic() - eintrag["beginn"], 1)}


@router.get("")
def list_sessions(
    all_users: bool = False,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> list[SessionOut]:
    # Angehaltene Root-Arbeitsplaetze gehoeren dazu: Sie stehen im Dashboard,
    # damit man sieht, dass dort etwas auf einen wartet, und es fortsetzen kann.
    query = select(SessionModel).where(SessionModel.status.in_(LIVE + (ANGEHALTEN,)))
    if not (all_users and (user.is_admin or "sessions.view_all" in user.permissions)):
        # Einschraenkung in der Abfrage, nicht im Frontend.
        query = query.where(SessionModel.user_id == user.id)
    sessions = db.scalars(query.order_by(SessionModel.started_at.desc())).all()
    return [_out(s) for s in sessions]


@router.post("", status_code=status.HTTP_201_CREATED)
def start_session(
    body: SessionStartIn,
    request: Request,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> SessionOut:
    with _startlauf(user.id, body.template_id, "neu"):
        return _starten(body, request, user, db)


def _starten(body: SessionStartIn, request: Request, user: User,
             db: DbSession, verwaltung: User | None = None,
             platz_vorgabe: SessionModel | None = None) -> SessionOut:
    """Einen Arbeitsplatz für `user` starten.

    `verwaltung`: Ein Administrator startet ihn im Namen des Nutzers
    (Betrieb → Arbeitsplätze). Dann entfällt nur die Pflicht zum zweiten
    Faktor — sie gilt der Anmeldung des Nutzers, nicht diesem Start. Alles
    andere (Zuhause, Rechte, Grenzen) ist das des Nutzers.

    `platz_vorgabe`: genau dieser angehaltene Root-Arbeitsplatz, nicht der
    zuletzt benutzte. Hat jemand zwei derselben Vorlage (aus der Zeit vor dem
    2026-10-07, siehe `platz_ohne_lauf`), baute die Verwaltung sonst immer
    den neueren auf — der ältere ließ sich nie mehr öffnen.
    """
    if verwaltung is None and needs_totp(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Für deine Gruppe ist der zweite Faktor Pflicht. Richte ihn unter "
            "„Mein Konto“ ein — danach lassen sich Arbeitsplätze wieder starten.",
        )

    tpl = db.get(Template, body.template_id)
    # Startet die Verwaltung einen vorhandenen Platz, zählt nicht, ob der
    # Nutzer ihn heute noch sehen dürfte: Einem abgeschalteten Konto nimmt der
    # Verzeichnisabgleich die Gruppen, und gerade dessen Platz will man öffnen.
    if not tpl or (verwaltung is None and not user_can_see_template(tpl, user)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace nicht gefunden")
    if not tpl.is_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Dieser Workspace ist derzeit abgeschaltet.")
    ist_root = tpl.klasse == "root"
    if ist_root and verwaltung is None and not darf_root(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Das ist ein Root-Arbeitsplatz. Dafür braucht es das Recht "
            "„Root-Arbeitsplatz nutzen“ — die Verwaltung vergibt es je Gruppe.",
        )

    # Laeuft schon eine? Dann diese zurueckgeben statt eine zweite zu starten.
    #
    # Aber nur, wenn sie auch wirklich laeuft. Eine Session, deren Container
    # nicht mehr da ist, steht sonst fuer immer im Weg: Sie zaehlt als „live",
    # wird hier zurueckgegeben, und der naechste Startversuch bekommt wieder
    # dieselbe Leiche. Gemessen am 2026-08-28 — ein Arbeitsplatz liess sich
    # stundenlang nicht mehr starten, und die Oberflaeche sagte nur
    # „starting".
    existing = db.scalar(select(SessionModel).where(
        SessionModel.user_id == user.id,
        SessionModel.template_id == tpl.id,
        SessionModel.status.in_(LIVE),
    ))
    if existing is not None and not _really_alive(existing):
        log.info("Session %s zeigt ins Leere — wird geschlossen und neu gestartet",
                 existing.id)
        if tpl.klasse == "root":
            # Wird unten als angehaltener Platz fortgesetzt, nicht ersetzt.
            platz_ohne_lauf(existing, "container_beendet")
        else:
            existing.status = "stopped"
            existing.ended_at = datetime.now(timezone.utc)
            existing.end_reason = "container_weg"
        db.commit()
        existing = None
    if existing:
        return _out(existing)

    running = db.scalars(select(SessionModel).where(
        SessionModel.user_id == user.id, SessionModel.status.in_(LIVE)
    )).all()
    if len(running) >= settings().session_limit_per_user:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Du hast bereits {len(running)} Sessions offen. "
            "Beende eine davon, bevor du eine neue startest.",
        )

    cores, memory, _, _ = effective_resources(tpl, user)

    # Kapazitaets-Preflight: lieber eine verstaendliche Ablehnung als ein
    # OOM-Kill oder ein Container, der beim Schreiben stehenbleibt. Drei
    # Fragen, in dieser Reihenfolge — die billigste zuerst.
    host = agent_client.host_info()
    if memory > host["memory_available"]:
        need = memory / 1024**3
        have = host["memory_available"] / 1024**3
        raise HTTPException(
            status.HTTP_507_INSUFFICIENT_STORAGE,
            f"Zu wenig freier Arbeitsspeicher: {have:.1f} GB frei, "
            f"{need:.1f} GB nötig. Beende eine andere Session oder wende dich "
            "an deinen Administrator.",
        )

    floor = settings_store.disk_floor_bytes(db)
    if floor and host.get("disk_free", 0) < floor:
        raise HTTPException(
            status.HTTP_507_INSUFFICIENT_STORAGE,
            f"Auf dem Host sind nur noch {host['disk_free'] / 1024**3:.1f} GB "
            f"frei; ab {floor / 1024**3:.0f} GB startet nichts mehr. Ein volles "
            "Dateisystem bringt laufende Arbeitsplätze zum Stehen — das hier "
            "ist die Bremse davor. Bitte den Administrator informieren.",
        )

    # Und das eigene Zuhause. Gemessen wird im Agent und dort gepuffert; ein
    # Profil waechst nicht zwischen zwei Starts um Gigabytes.
    quota = settings_store.profile_quota_bytes(db)
    if quota and tpl.persistence_scope != "none":
        try:
            used = int(agent_client.profile_usage(str(user.id)).get("bytes", 0))
        except Exception:  # noqa: BLE001 — eine Messung darf keinen Start verhindern
            used = 0
        if used >= quota:
            raise HTTPException(
                status.HTTP_507_INSUFFICIENT_STORAGE,
                f"Dein Zuhause belegt {used / 1024**3:.1f} GB und damit die "
                f"gesamten {quota / 1024**3:.0f} GB, die dir zustehen. Räume "
                "auf — Downloads, Caches, alte Container-Abbilder — oder bitte "
                "deinen Administrator um mehr Platz.",
            )

    # Das Profil bestimmt das VNC-Passwort mit — siehe `vnc_secret()`.
    profile = profile_path(user, tpl)

    # Zwei laufende Container auf einem Zuhause vertragen sich nicht.
    #
    # Das ist keine Vorsicht, sondern die Lehre aus zwei gemessenen Schaeden
    # am 2026-08-27. Beide entstanden dadurch, dass zwei Container desselben
    # Nutzers dasselbe `/home/kasm-user` beschrieben:
    #
    #   1. Der Startvorgang der Kasm-Images schreibt `~/.kasmpasswd` neu. Der
    #      zweite Container entwertete damit die Zugangsdaten des ersten —
    #      dessen Streams antworteten ab da mit 401 (siehe security.vnc_secret).
    #   2. VS Code ist einzelinstanzig und legt seinen Steuerkanal als Socket
    #      im Profil ab. Der zweite Container fand ihn, reichte den Aufruf an
    #      die Instanz im *ersten* Container weiter und beendete sich — worauf
    #      die Aufsicht des Images ihn alle drei Sekunden erneut startete.
    #      Ergebnis: ein leeres Fenster nach dem anderen im fremden Container.
    #
    # Beides liesse sich einzeln abfangen. Die gemeinsame Ursache nicht: Ein
    # Zuhause ist fuer einen Rechner gedacht, nicht fuer zwei. Wer beides
    # gleichzeitig braucht, gibt der zweiten Vorlage ein eigenes Profil
    # (Persistenz "Pro Workspace") — oder "Eigene Einstellungen, gemeinsame
    # Daten": eigenes Zuhause, die Datenordner aus dem gemeinsamen
    # (`security.daten_freigabe`). Dann gibt es hier keinen Zusammenstoss.
    if profile:
        clash = next((s for s in running
                      if profile_path(user, s.template) == profile), None)
        if clash is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"„{clash.template.friendly_name}“ läuft schon und benutzt "
                "dasselbe Zuhause. Zwei Arbeitsplätze auf einem Profil geraten "
                "sich in die Quere. Beende den anderen. Sollen beide "
                "nebeneinander laufen, stellt die Verwaltung diesen Workspace "
                "unter Persistenz auf „Gemeinsame Daten“.",
            )

    # **Root-Arbeitsplatz: derselbe Platz, nicht ein neuer.** Gibt es einen
    # angehaltenen, wird er fortgesetzt — mit allem, was darin installiert
    # wurde, und unter derselben Adresse (`/s/<kennung>/`). Hat er keinen
    # Container mehr (neu aufgesetzt), bekommt er einen neuen, behaelt aber
    # seine Kennung und damit Adresse, Verknuepfungen und Protokoll.
    platz = platz_vorgabe if ist_root else None
    if ist_root and platz is None:
        platz = db.scalar(select(SessionModel).where(
            SessionModel.user_id == user.id,
            SessionModel.template_id == tpl.id,
            SessionModel.status == ANGEHALTEN,
        ).order_by(SessionModel.started_at.desc()))
        if platz is not None and platz.container_id:
            return _out(platz_fortsetzen(db, platz, request, user))

    # Der Name für die Basic-Auth zwischen Traefik und der Sitzung.
    #
    # Bei KasmVNC ist `kasm_user` **nicht** wählbar: Die Passwortdatei der
    # Kasm-Images kennt genau diesen Namen, festgeschrieben in ihrem
    # Startskript. Selkies dagegen nimmt entgegen, was der Agent ihm sagt —
    # dort hat der fremde Name nichts verloren.
    #
    # Beide Seiten lesen denselben Wert: Aus ihm baut `_traefik_labels` den
    # Header, und der Agent reicht ihn als `VNC_USER` in den Container. Vorher
    # ging er nur nach Traefik, und die Sitzung nahm an, er hiesse `kasm_user`.
    if platz is not None:
        sess = platz
        sess.cores, sess.memory_bytes = cores, memory
        sess.vnc_user = "ota" if tpl.stream_engine == "selkies" else "kasm_user"
        sess.vnc_secret = vnc_secret(user, profile)
        sess.status = "starting"
        sess.started_at = sess.last_seen_at = datetime.now(timezone.utc)
        sess.ended_at = sess.end_reason = sess.error = None
    else:
        sess = SessionModel(
            user_id=user.id, template_id=tpl.id, cores=cores, memory_bytes=memory,
            vnc_user="ota" if tpl.stream_engine == "selkies" else "kasm_user",
            vnc_secret=vnc_secret(user, profile), status="starting",
        )
        db.add(sess)
    # **Committen, nicht nur flushen** — bevor der Container entsteht.
    #
    # Ein `flush` schreibt die Zeile nur innerhalb dieser Transaktion. Fuer
    # jede andere Verbindung gibt es die Session bis zum `commit` nicht — und
    # der kam frueher erst am Ende, nach dem vollstaendigen Start des
    # Containers samt Skeleton, Einmal-Skripten und Startskript. Das dauert
    # unter Last ueber eine Minute.
    #
    # In genau diesem Fenster laeuft der Aufraeumer (`main._reap_once`,
    # minuetlich). Er sieht einen Container mit OTA-Kennzeichnung, findet in
    # der Datenbank keine Session dazu — und entfernt ihn. Mitten im Start.
    #
    # Das Ergebnis sah jedes Mal anders aus und nie nach der Ursache: ein
    # Startskript, das mit 137 endet (SIGKILL), ein Einmal-Skript ohne
    # Ausgabe, „KasmVNC war nach 40s noch nicht bereit", drei 409er
    # hinterher. Aufgefallen ist es als sprunghaft fehlschlagende Pruefungen
    # auf einem gut ausgelasteten Rechner — je laenger der Start dauert,
    # desto wahrscheinlicher der Treffer.
    db.commit()

    env = {str(k): str(v) for k, v in (tpl.env or {}).items()}
    env.setdefault("VNC_RESOLUTION", f"{tpl.x_res}x{tpl.y_res}")

    _phase(user.id, tpl.id, "agent", sess.id)
    try:
        result = agent_client.start_container({
            "session_id": str(sess.id),
            "image": tpl.image_ref,
            "cores": cores,
            "memory_bytes": memory,
            "env": env,
            "profile_path": profile,
            # Persistenz "daten": Datenordner aus dem gemeinsamen Zuhause.
            "daten": daten_freigabe(user, tpl),
            "vnc_user": sess.vnc_user,
            "vnc_secret": sess.vnc_secret,
            "mode": tpl.mode,
            # Administratoren duerfen in ihrem Container root werden, sonst
            # koennten sie dort nichts nachinstallieren. Die Entscheidung faellt
            # hier und nicht im Agent: Der Agent kennt keine Rollen.
            "elevated": user.is_admin,
            # Was diese Sitzung im Netz darf. Der Agent schreibt es an das
            # Netz und schickt es an den Firewall-Dienst; durchgesetzt wird es
            # im Netfilter des Wirts, nicht hier.
            "netzprofil": _netzprofil(tpl),
            # Das Subnetz, das diesem Menschen an diesem Arbeitsplatz gehoert —
            # dasselbe bei jedem Start. Leer heisst: such dir eines.
            "subnetz": _subnetz(db, user, tpl),
            # Die eigene Ablage des Nutzers, beschreibbar unter
            # /mnt/austausch. Die Vorlage kann sie abschalten — fuer
            # Arbeitsplaetze, aus denen bewusst nichts herausgetragen werden
            # soll. Leer heisst: nicht einhaengen.
            # Die Kennung, nicht der Name — aus demselben Grund wie beim
            # Profil (siehe security.profile_path).
            "shelf_user": str(user.id) if tpl.user_shelf else "",
            # Nur fuer den Verweis im Dateisystem, damit dort jemand etwas
            # findet. Ueber den Pfad entscheidet er nicht.
            "shelf_name": user.username,
            # Die Laufwerke der Gruppen, in denen dieser Mensch **jetzt** ist.
            # Wer waehrend der Session hinausfaellt, behaelt sie bis zum
            # naechsten Start: Einem laufenden Container einen Bind-Mount zu
            # entziehen ginge nur, indem man ihn beendet — und jemanden mitten
            # in der Arbeit hinauszuwerfen waere schlimmer als die Stunde bis
            # zum naechsten Start (auth-roadmap.md). Im Browser wirkt der
            # Entzug sofort.
            "group_shelves": ([{"id": str(g.id), "name": g.name}
                               for g in user.groups if g.laufwerk]
                              if tpl.group_shelf
                              and settings_store.get(db, settings_store.GRUPPENLAUFWERKE)
                              else []),
            # Geteilte Ordner, eigene und mit ihm geteilte (routers/freigaben.py).
            # Anders als die Gruppenlaufwerke hängt der Agent sie selbst ein,
            # damit sie sich im laufenden Container ändern lassen.
            "freigaben": geteilte_ordner.fuer_start(db, user, tpl),
            # Einmal-Skripte, die dieser Nutzer noch nicht hatte. Welche das
            # sind, weiss nur die API — der Agent fuehrt aus und berichtet.
            "once_scripts": _offene_einmal_skripte(db, tpl, user),
            # Womit ein Zuhause anfaengt. Beim ersten Start der ganze Baum,
            # danach nur die durchgesetzten Pfade.
            "template_slug": tpl.slug,
            "skeleton_enforce": list(tpl.skeleton_enforce or []),
            # Laeuft nach dem Start als Nutzer im Container.
            "start_script": tpl.start_script or "",
            "labels": _traefik_labels(sess.id, user.id, sess.vnc_user,
                                      sess.vnc_secret, tpl.stream_engine),
            # Welche Streaming-Maschine im Container laeuft. Der Agent
            # entscheidet daran, worauf er beim Start wartet und welche Ports
            # er nach aussen durchreicht.
            "engine": tpl.stream_engine,
            # Root-Arbeitsplatz: Sysbox, Docker, angehalten statt geloescht.
            "klasse": tpl.klasse,
            # Das eigene Paket-Repository (Kapitel 26). Leer: Modul aus.
            "repo": paketquellen.fuer_container(db),
            # OTA-Git vorkonfiguriert (Kapitel 27). Leer: nichts, bzw. weg.
            "git": git.fuer_sitzung(db, sess, user, tpl),
            # IDE-AI (Kapitel 28). Leer: nichts, bzw. weg.
            "ide_ai": ide_ai.fuer_sitzung(db, user),
            # opencode (Kapitel 38) samt den Erweiterungen (Kapitel 39).
            # Leer: nichts, bzw. weg.
            "opencode": opencode.fuer_sitzung(db, sess, user, tpl),
        })
    except HTTPException as exc:
        grund = str(exc.detail or "")[:500]
        sess.error = "Der Container konnte nicht gestartet werden." + (f" ({grund})" if grund else "")
        if ist_root:
            # **Ein Root-Arbeitsplatz bleibt angehalten, nicht „failed".**
            # Bis zum 2026-11-21 stand hier für alle `failed`. Ein angehaltener
            # Platz ohne Container, der beim Start scheiterte, verschwand damit
            # aus Betrieb → Arbeitsplätze, und jeder weitere Versuch legte einen
            # **neuen** Platz an, mit neuer Kennung und neuem, leerem Volume
            # für die Docker-Daten. Die alten lagen unerreichbar daneben.
            # Gemessen auf der Produktion: acht Versuche, acht neue Plätze.
            # So behält er Kennung und Docker-Daten, der nächste Start nimmt
            # ihn wieder, und die Verwaltung sieht ihn.
            sess.status = ANGEHALTEN
            sess.container_id = None
            sess.ended_at = datetime.now(timezone.utc)
            sess.end_reason = "start_gescheitert"
        else:
            sess.status = "failed"
        db.commit()
        raise

    _buche_einmal_skripte(db, user, result.get("once") or [])

    sess.container_id = result["container_id"]
    # Erst wenn die Route steht, ist die Session fuer den Browser da.
    _phase(user.id, tpl.id, "route")
    sess.status = "running" if _wait_for_route(sess.id) else "starting"
    audit.record(db, "session.started", actor=verwaltung or user, object_type="session",
                 object_id=str(sess.id), request=request,
                 template=tpl.slug, cores=cores, memory_bytes=memory,
                 **({"nutzer": user.username} if verwaltung else {}))
    db.commit()
    # Der Router kennt die Sitzung jetzt; was ihm fehlt, sind die globalen
    # Freigaben und die Portfreigaben dieses Menschen für diesen Arbeitsplatz.
    # Die weiss nur die Datenbank — deshalb hier und nicht im Agent.
    firewall_schieben(db)
    return _out(sess)


def _display_lebt(sess: SessionModel, stream) -> bool:
    """Gibt es das X-Display dieses Streams im Container ueberhaupt noch?

    Ein Display kann sterben, ohne dass jemand OTA davon erzaehlt: Die
    Anwendung stuerzt ab, jemand beendet `Xvnc` von Hand, der Speicher geht
    aus. Danach steht in der Datenbank „running", und der Browser zeigt einen
    abgerissenen Stream.

    Bei Zweifeln ja: Antwortet der Agent nicht, ist die Aussage „das Display
    ist weg" nicht gedeckt.
    """
    if not sess.container_id:
        return False
    try:
        return stream.display_num in agent_client.list_displays(sess.container_id)
    except HTTPException:
        return True


def _really_alive(sess: SessionModel) -> bool:
    """Gibt es den Container dieser Session ueberhaupt noch?

    Die Datenbank weiss nur, was ihr zuletzt gesagt wurde. Ein Container kann
    verschwinden, ohne dass jemand OTA davon erzaehlt — ein Neustart des
    Docker-Dienstes, ein fremder Aufraeumer, ein `docker rm` von Hand. Danach
    steht in der Datenbank „laeuft", und in Wirklichkeit laeuft nichts.
    """
    if not sess.container_id:
        return False
    try:
        zustand = agent_client.container_status(sess.container_id).get("status", "")
    except HTTPException:
        # Der Agent antwortet nicht. Dann ist die Aussage „der Container ist
        # weg" nicht gedeckt — im Zweifel die Session stehen lassen.
        return True
    return zustand not in ("gone", "exited", "dead", "removing")


def _load(session_id: uuid.UUID, user: User, db: DbSession) -> SessionModel:
    sess = db.get(SessionModel, session_id)
    if not sess or not owns_session(sess, user):
        # Bewusst 404 statt 403: fremde Session-IDs sollen nicht bestaetigt werden.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session nicht gefunden")
    return sess


@router.post("/{session_id}/heartbeat")
def heartbeat(
    session_id: uuid.UUID,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> dict[str, str]:
    sess = _load(session_id, user, db)
    sess.last_seen_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": sess.status}


# --------------------------------------------------------------------------
# Root-Arbeitsplatz: fortsetzen, anhalten, neu aufsetzen (Kapitel 25)
# --------------------------------------------------------------------------

def _platz_pruefen(sess: SessionModel) -> None:
    """Die Platzgrenze der Vorlage — vor dem Start, nicht danach.

    Gemessen wird die Schicht des Containers plus die Docker-Daten. Darueber
    startet der Platz nicht: Ein Arbeitsplatz, der die Platte des Wirts
    fuellt, trifft alle anderen mit. Antwortet der Agent nicht, wird nicht
    blockiert — eine Messung darf keinen Start verhindern.
    """
    grenze = (sess.template.platz_grenze_gb or 0) * 1024 ** 3
    if not grenze or not sess.container_id:
        return
    try:
        # Der letzte Messwert, nicht eine neue Messung: Die rechnet ueber
        # alle Volumes des Wirts und hielt jedes Fortsetzen auf (Agent, `platz`).
        belegt = int(agent_client.platz(sess.container_id, schnell=True).get("gesamt", 0))
    except HTTPException:
        return
    if belegt > grenze:
        raise HTTPException(
            status.HTTP_507_INSUFFICIENT_STORAGE,
            f"Dieser Root-Arbeitsplatz belegt {belegt / 1024**3:.1f} GB, erlaubt "
            f"sind {grenze / 1024**3:.0f} GB. „Neu aufsetzen“ (Docker-Daten "
            "mitlöschen) schafft Platz, oder die Verwaltung hebt die Grenze an.",
        )


def platz_fortsetzen(db: DbSession, sess: SessionModel, request: Request | None,
                     actor: User, platzgrenze: bool = True) -> SessionModel:
    """Einen angehaltenen Root-Arbeitsplatz wieder starten — derselbe
    Container, dieselbe Kennung, dieselbe Adresse."""
    with _startlauf(sess.user_id, sess.template_id, "fortsetzen"):
        return _fortsetzen(db, sess, request, actor, platzgrenze)


def _fortsetzen(db: DbSession, sess: SessionModel, request: Request | None,
                actor: User, platzgrenze: bool) -> SessionModel:
    if platzgrenze:
        _platz_pruefen(sess)
    # Steht der Container, gehen auch die Grenzen, die ihm im Lauf zu eng
    # gewesen waeren. Scheitert es, startet er mit den alten — lieber so als
    # gar nicht.
    ressourcen.angleichen(sess)
    sess.status = "starting"
    db.commit()
    _phase(sess.user_id, sess.template_id, "agent", sess.id)
    try:
        ergebnis = agent_client.fortsetzen(
            sess.container_id, paketquellen.fuer_container(db),
            git.fuer_sitzung(db, sess, sess.user, sess.template),
            ide_ai.fuer_sitzung(db, sess.user),
            opencode.fuer_sitzung(db, sess, sess.user, sess.template),
            # Wie beim Start: was dieser Mensch noch nicht hatte.
            _offene_einmal_skripte(db, sess.template, sess.user),
            geteilte_ordner.fuer_start(db, sess.user, sess.template))
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            # Der Container ist weg (von Hand geloescht, Docker zurueckgesetzt).
            # Dann wie neu aufgesetzt: Die Zeile bleibt, der naechste Start
            # baut neu auf.
            sess.container_id = None
        sess.status = ANGEHALTEN
        db.commit()
        raise
    _buche_einmal_skripte(db, sess.user, ergebnis.get("once") or [])
    for st in sess.streams:
        st.status = "stopped"
    now = datetime.now(timezone.utc)
    sess.started_at = sess.last_seen_at = now
    sess.ended_at = sess.end_reason = sess.error = None
    _phase(sess.user_id, sess.template_id, "route")
    sess.status = "running" if _wait_for_route(sess.id) else "starting"
    audit.record(db, "platz.fortgesetzt", actor=actor, object_type="session",
                 object_id=str(sess.id), request=request,
                 template=sess.template.slug, nutzer=sess.user.username)
    db.commit()
    firewall_schieben(db)
    return sess


def platz_ohne_lauf(sess: SessionModel, grund: str) -> None:
    """Ein Root-Arbeitsplatz, dessen Container nicht mehr laeuft, wird
    **angehalten** — nicht beendet.

    Bis zum 2026-10-07 setzte der Aufraeumer ihn wie jede andere Sitzung auf
    „stopped". Der naechste Start fand dann keinen angehaltenen Platz und
    legte einen **neuen** an: Was der Nutzer installiert hatte, lag im alten
    Container und war fuer ihn nicht mehr erreichbar. Ein Container, der sich
    selbst beendet hat (der Desktop darin ist gestorben), ist bei einem
    Root-Arbeitsplatz der Zustand des Nutzers, keine Leiche. Ist er ganz weg,
    bleibt die Zeile als neu aufzusetzender Platz.
    """
    try:
        zustand = agent_client.container_status(sess.container_id).get("status", "")
    except HTTPException:
        zustand = ""
    if zustand == "gone":
        sess.container_id = None
    for st in sess.streams:
        st.status = "stopped"
    sess.status = ANGEHALTEN
    sess.ended_at = datetime.now(timezone.utc)
    sess.end_reason = grund
    # Die Sitzung, an der die Zeile haengt — ein `db` gibt es hier nicht.
    # Bis zum 2026-10-27 stand hier `git.widerrufen(db, …)`: ein NameError,
    # der den Aufraeumer bei **jedem** verschwundenen Root-Container abbrechen
    # liess. Die Zeile blieb dann fuer immer auf „laeuft", und ein neuer Start
    # desselben Arbeitsplatzes scheiterte mit „Unerwarteter Fehler".
    git.widerrufen(object_session(sess), sess.id)
    erweiterungen.widerrufen(object_session(sess), sess.id)


def platz_anhalten(db: DbSession, sess: SessionModel, request: Request | None,
                   actor: User | None, grund: str) -> None:
    """Anhalten statt loeschen: Alles im Container bleibt."""
    if sess.container_id:
        agent_client.container_action(sess.container_id, "stop")
    for st in sess.streams:
        st.status = "stopped"
    sess.status = ANGEHALTEN
    sess.ended_at = datetime.now(timezone.utc)
    sess.end_reason = grund
    git.widerrufen(db, sess.id)
    erweiterungen.widerrufen(db, sess.id)
    audit.record(db, "platz.angehalten", actor=actor, object_type="session",
                 object_id=str(sess.id), request=request,
                 template=sess.template.slug, nutzer=sess.user.username, grund=grund)
    db.commit()
    firewall_schieben(db)


def platz_neu_aufsetzen(db: DbSession, sess: SessionModel, request: Request | None,
                        actor: User, docker_daten: bool) -> None:
    """Container weg, Zeile bleibt. Der naechste Start baut aus dem aktuellen
    Image neu auf — mit derselben Kennung. Das Zuhause bleibt immer; die
    Docker-Daten nur, wenn nicht ausdruecklich mitgeloescht."""
    if sess.container_id:
        agent_client.remove_container(sess.container_id, daten=docker_daten)
    sess.container_id = None
    for st in sess.streams:
        st.status = "stopped"
    sess.status = ANGEHALTEN
    sess.ended_at = datetime.now(timezone.utc)
    sess.end_reason = "neu_aufgesetzt"
    audit.record(db, "platz.neu_aufgesetzt", actor=actor, object_type="session",
                 object_id=str(sess.id), request=request,
                 template=sess.template.slug, nutzer=sess.user.username,
                 docker_daten=docker_daten)
    db.commit()
    firewall_schieben(db)


@router.post("/{session_id}/neu-aufsetzen")
def neu_aufsetzen(
    session_id: uuid.UUID,
    request: Request,
    docker: bool = False,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> SessionOut:
    """Root-Arbeitsplatz aus dem aktuellen Image neu aufbauen (Kapitel 25)."""
    sess = _load(session_id, user, db)
    if sess.template.klasse != "root":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Nur Root-Arbeitsplätze lassen sich neu aufsetzen.")
    platz_neu_aufsetzen(db, sess, request, user, docker)
    return _out(sess)


@router.post("/{session_id}/ide-ai-neu")
def ide_ai_neu(
    session_id: uuid.UUID,
    request: Request,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> dict:
    """IDE-AI im eigenen, laufenden Arbeitsplatz neu einrichten (Kapitel 33).

    Für den Fall, dass ein Plugin-Update aus dem Marketplace, eine
    abgeschaltete Erweiterung oder eine eigene config.yaml unsere Fassung
    verdrängt hat. Gewartet wird auf die Pakete; das kann eine Minute dauern."""
    sess = _load(session_id, user, db)
    if sess.status != "running" or not sess.container_id:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Der Arbeitsplatz muss dafür laufen.")
    angaben = ide_ai.fuer_sitzung(db, sess.user)
    if not angaben:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "IDE-AI ist für dich nicht eingerichtet.")
    erg = agent_client.ide_ai_neu(sess.container_id, angaben)
    audit.record(db, "ide_ai.neu_eingerichtet", actor=user, object_type="session",
                 object_id=str(sess.id), request=request,
                 template=sess.template.slug, nutzer=sess.user.username,
                 ok=bool(erg.get("ok")), weggeraeumt=len(erg.get("meldungen") or []))
    db.commit()
    return {"ok": bool(erg.get("ok")), "meldungen": erg.get("meldungen") or []}


@router.post("/{session_id}/{action}")
def act(
    session_id: uuid.UUID,
    action: str,
    request: Request,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> SessionOut:
    if action not in {"pause", "unpause", "stop"}:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unbekannte Aktion")
    sess = _load(session_id, user, db)
    if not sess.container_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Für diese Session gibt es keinen Container.")

    # Root-Arbeitsplaetze: Anhalten ist ihr Beenden, und Fortsetzen geht ueber
    # den Weg mit frischen Anlagenwerten — nicht ueber ein blankes `start`.
    if sess.template.klasse == "root":
        if action == "stop":
            platz_anhalten(db, sess, request, user, "user")
            return _out(sess)
        if action == "unpause" and sess.status in ("stopped", ANGEHALTEN):
            return _out(platz_fortsetzen(db, sess, request, user))

    # Ein pausierter Container wird fortgesetzt, ein gestoppter neu angefahren.
    # "unpause" auf einen gestoppten Container laeuft in einen Docker-Fehler.
    docker_action = action
    if action == "unpause" and sess.status == "stopped":
        docker_action = "start"

    agent_client.container_action(sess.container_id, docker_action)
    sess.status = {"pause": "paused", "unpause": "running", "stop": "stopped"}[action]
    if action == "unpause":
        sess.ended_at = None
        sess.end_reason = None
        sess.last_seen_at = datetime.now(timezone.utc)
    if action == "stop":
        sess.ended_at = datetime.now(timezone.utc)
        sess.end_reason = "user"
    audit.record(db, f"session.{action}", actor=user, object_type="session",
                 object_id=str(sess.id), request=request)
    db.commit()
    return _out(sess)


@router.delete("/{session_id}")
def delete_session(
    session_id: uuid.UUID,
    request: Request,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> dict[str, str]:
    sess = _load(session_id, user, db)
    # Beenden heisst bei einem Root-Arbeitsplatz: anhalten. Was darin
    # installiert wurde, bleibt — das ist die Klasse (Kapitel 25).
    if sess.template.klasse == "root" and sess.status != ANGEHALTEN:
        platz_anhalten(db, sess, request, user, "user")
        return {"status": "Arbeitsplatz angehalten. Alles darin bleibt erhalten."}
    if sess.template.klasse == "root":
        return {"status": "Arbeitsplatz ist bereits angehalten."}
    if sess.container_id:
        agent_client.remove_container(sess.container_id)
    sess.status = "stopped"
    sess.ended_at = datetime.now(timezone.utc)
    sess.end_reason = "user"
    git.widerrufen(db, sess.id)
    erweiterungen.widerrufen(db, sess.id)
    audit.record(db, "session.deleted", actor=user, object_type="session",
                 object_id=str(sess.id), request=request)
    db.commit()
    # Der Router weiss jetzt von einer Sitzung weniger — und eine
    # Portfreigabe, die daran hing, gehoert weg.
    firewall_schieben(db)
    # Das persistente Profil bleibt erhalten — geloescht wird nur der Container.
    return {"status": "Session beendet. Dein Profil bleibt erhalten."}


# --------------------------------------------------------------------------
# Arbeitsplatz: Anwendungen im laufenden Container (plan.md §9.2)
# --------------------------------------------------------------------------

def _ensure_clipboard_bridge(sess: SessionModel) -> None:
    """Sorgt dafuer, dass die Zwischenablage ueber alle Displays gleich ist.

    Ohne sie hat jede Anwendung im Arbeitsplatz ihre eigene X-Zwischenablage;
    Kopieren zwischen zwei Apps im selben Container funktioniert dann nicht
    (plan.md §10.4). Sie folgt den Rechten des Workspace: ist das Kopieren
    dort abgeschaltet, laeuft sie bewusst nicht.

    Ein Fehlschlag darf den App-Start nicht verhindern — der Weg ueber die
    Browser-Zwischenablage funktioniert weiterhin.
    """
    if not sess.container_id:
        return
    rights = sess.template.rights or {}
    wanted = bool(rights.get("clipboardUp", True) or rights.get("clipboardDown", True))
    try:
        agent_client.clipboard_bridge(sess.container_id, wanted)
    except HTTPException as exc:
        log.warning("Zwischenablage-Brücke: %s", exc.detail)


@router.post("/{session_id}/apps/{slug}")
def start_app(
    session_id: uuid.UUID,
    slug: str,
    request: Request,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> SessionOut:
    """Startet eine Anwendung auf einem eigenen Display im selben Container."""
    sess = _load(session_id, user, db)
    if sess.status != "running" or not sess.container_id:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Der Arbeitsplatz läuft gerade nicht.")
    if sess.template.mode != "workspace":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Dieser Workspace kennt nur eine Anwendung.")

    app = next((a for a in sess.template.apps if a.slug == slug), None)
    if app is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Diese Anwendung ist nicht hinterlegt.")
    if app.blocked_reason:
        raise HTTPException(status.HTTP_409_CONFLICT, app.blocked_reason)
    if not app.is_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{app.name} ist für diesen Workspace abgeschaltet.")
    # Die Liste im Dashboard ist schon gefiltert. Das hier ist die Stelle, die
    # zaehlt: Ein Aufruf dieser Adresse mit fremdem Kuerzel darf nicht starten,
    # nur weil der Arbeitsplatz demselben Nutzer gehoert.
    if not user_can_see_app(app, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"{app.name} ist für dich nicht freigegeben.")

    # Vor dem fruehen Ruecksprung: Auch wenn die Anwendung schon laeuft, muss
    # die Bruecke stehen — etwa nach einem Neustart der Dienste.
    _ensure_clipboard_bridge(sess)

    existing = next((s for s in sess.streams if s.app_slug == slug), None)
    if existing and existing.status == "running" and _display_lebt(sess, existing):
        existing.last_seen_at = datetime.now(timezone.utc)
        db.commit()
        return _out(sess)
    if existing and existing.status == "running":
        # Der Eintrag sagt „laeuft", das Display gibt es nicht mehr. Ohne
        # diese Pruefung kehrte der Start hier zurueck, ohne etwas zu tun —
        # und die Anwendung waere fuer immer tot: Der Tab zeigt einen
        # abgerissenen Stream, und der Startknopf im Dashboard bewirkt
        # nichts. Gemessen am 2026-08-28.
        log.info("Display :%s von %s ist weg — wird neu aufgemacht",
                 existing.display_num, slug)
        existing.status = "stopped"

    rights = sess.template.rights or {}

    if app.fixed_display is not None:
        # Einzelinstanz-Anwendungen gehoeren auf ein festes Display.
        #
        # `fixed_display` heisst "diese Anwendung muss auf genau diesem
        # Bildschirm laufen" — nicht "sie laeuft dort bereits". Der
        # Unterschied hat Zeit gekostet: Frueher legte die API hier nur den
        # Datensatz an und rief den Agent gar nicht, weil das Basisimage die
        # Anwendung ohnehin startete. Das stimmte nur, solange dessen
        # Startskript sie im Drei-Sekunden-Takt neu startete — und genau das
        # produzierte hundertfach leere Fenster. Seit der Arbeitsplatz das
        # nicht mehr tut (siehe `WORKSPACE_STARTUP` im Agent), muss die
        # Anwendung hier wirklich gestartet werden.
        display = app.fixed_display
    else:
        # Das erste freie Display nehmen — nicht die Position im Katalog.
        #
        # Frueher stand hier `order.index(slug) + 2`. Damit war die
        # Displaynummer an die Stelle im Katalog gebunden, und die Grenze von
        # sechs galt nicht fuer gleichzeitig offene Anwendungen, sondern fuer
        # die Groesse des Katalogs. Gemessen am 2026-08-27: Bei zehn
        # eingetragenen Anwendungen liessen sich die letzten vier nie starten —
        # mit der Meldung „höchstens 6 gleichzeitig", obwohl keine einzige
        # lief. Und alphabetisch traf es ausgerechnet VS Code und VSCodium.
        #
        # Die Traefik-Routen fuer 2 bis 7 legt der Containerstart auf Vorrat
        # an; welche Anwendung darauf liegt, darf sich von Start zu Start
        # unterscheiden. Die Adresse kommt ohnehin aus der API.
        taken = {
            s.display_num for s in sess.streams
            if s.status == "running" and s.app_slug != slug
        }
        display = next(
            (n for n in range(2, 2 + MAX_APP_DISPLAYS) if n not in taken), None
        )
        if display is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Es sind höchstens {MAX_APP_DISPLAYS} Anwendungen gleichzeitig "
                "offen. Schliesse eine, dann geht die nächste auf.",
            )

    # Auf einem bereits offenen Display legt der Agent kein zweites an; das
    # Startskript erkennt das und ueberspringt es.
    result = agent_client.start_app(sess.container_id, {
        "slug": slug,
        "command": f"{app.exec_cmd} {app.exec_args}".strip(),
        # Damit der Agent den Skeleton-Teilbaum dieser Anwendung findet. Er
        # kommt beim **ersten** Start dieser Anwendung in dieses Zuhause, und
        # zwar bevor sie laeuft — sonst legt sie ihre Voreinstellungen an, und
        # der Teilbaum ueberschriebe hinterher, was der Mensch schon sieht.
        "template_slug": sess.template.slug,
        "display": display,
        # Die Aufloesung der Anwendung, sonst die des Arbeitsplatzes. Der
        # Strom passt sich anschliessend ohnehin dem Browserfenster an
        # (`resize=remote`) — das hier ist der Anfangswert, und der
        # entscheidet, wie eine Anwendung ihre Oberflaeche zuerst aufbaut.
        "geometry": (f"{app.x_res or sess.template.x_res}"
                     f"x{app.y_res or sess.template.y_res}"),
        "title": app.name,
        "send_primary": bool(rights.get("clipboardPrimary")),
        "engine": sess.template.stream_engine,
    })

    if existing:
        existing.status = "running"
        existing.display_num = display
        existing.port = result["port"]
        existing.last_seen_at = datetime.now(timezone.utc)
    else:
        db.add(AppStream(
            session_id=sess.id, app_slug=slug, display_num=display,
            port=result["port"], status="running",
        ))

    # Bewusst kein Protokolleintrag: Welche Anwendung jemand wann öffnet,
    # braucht OTA nicht — welcher Bildschirm läuft, steht in `app_streams` und
    # verschwindet mit dem Schliessen. Ein Eintrag im `audit_log` ergäbe nur
    # das Profil, wer wann wie lange womit gearbeitet hat (Datenminimierung,
    # Art. 5 Abs. 1 lit. c; dsgvo.md, Abschnitt 2.2).
    db.commit()
    db.refresh(sess)
    return _out(sess)


@router.delete("/{session_id}/apps/{slug}")
def stop_app(
    session_id: uuid.UUID,
    slug: str,
    request: Request,
    user: User = Depends(current_user),
    db: DbSession = Depends(get_db),
) -> SessionOut:
    sess = _load(session_id, user, db)
    stream = next((s for s in sess.streams if s.app_slug == slug), None)
    if stream is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Diese Anwendung läuft nicht.")

    # Den Hauptbildschirm des Containers niemals abbauen — dort haengt die
    # Anwendung, die das Image selbst gestartet hat.
    if sess.container_id and stream.display_num > 1:
        agent_client.stop_app(sess.container_id, stream.display_num,
                              sess.template.stream_engine)
    db.delete(stream)
    db.commit()
    db.refresh(sess)
    return _out(sess)
