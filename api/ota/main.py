from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from . import agent_client, migrate, recipes, schema_sync, settings_store
from .db import Base, SessionLocal, engine
from .models import ImageBuild, Session as SessionModel
from .routers import (
    admin, arbeitsplaetze, auth, backups, branding, builds,
    firewall as firewall_router, help as help_router, netprofiles,
    identity as identity_router, internal, monitoring,
    files, groupfiles, paketquellen as paketquellen_router, pwa,
    recipes as recipes_router, webapps,
    registries as registries_router,
    sessions, shared as shared_router, skeleton as skeleton_router,
    software as software_router, git as git_router, ide_ai as ide_ai_router, opencode as opencode_router,
    ki_nutzung as ki_nutzung_router, ki_sicherheit as ki_sicherheit_router, syslog as syslog_router, dsgvo as dsgvo_router,
    datenschutz as datenschutz_router,
    erweiterungen as erweiterungen_router, templates,
    news as news_router, freigaben as freigaben_router, umfragen as umfragen_router,
)

log = logging.getLogger("ota")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
# Jede Anfrage an Agent und Keycloak waere sonst eine Zeile — die Seite
# „Betrieb" allein fragt alle drei Sekunden.
logging.getLogger("httpx").setLevel(logging.WARNING)

REAP_INTERVAL = 60


def _container_da(sess) -> bool:
    """Existiert der Container dieser Session noch?

    Bei Zweifeln ja: Antwortet der Agent nicht, ist die Aussage „weg" nicht
    gedeckt, und eine Session faelschlich zu schliessen ist schlimmer als
    eine Leiche eine Runde laenger stehen zu lassen.
    """
    if not sess.container_id:
        return False
    try:
        return agent_client.container_status(sess.container_id).get("status") not in (
            "gone", "exited", "dead", "removing",
        )
    except Exception:  # noqa: BLE001
        return True


def _reap_once() -> None:
    """Beendet Sessions ohne Lebenszeichen und raeumt verwaiste Container ab."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        live = db.scalars(select(SessionModel).where(
            SessionModel.status.in_(("running", "paused", "starting"))
        )).all()

        # Vorlagen, an denen gerade gebaut oder eingefroren wird. Deren
        # Sessions bleiben in Ruhe: `docker commit` haengt unbegrenzt, wenn der
        # Container mittendrin pausiert wird — ohne Fehler, ohne Meldung. Ein
        # Aufraeumer, der eine laufende Aufnahme abwuergt, ist schlimmer als
        # eine Session, die zehn Minuten laenger steht.
        beschaeftigt = {
            tid for (tid,) in db.execute(
                select(ImageBuild.template_id).where(
                    ImageBuild.status.in_(("queued", "building"))
                )
            ).all()
        }

        known: set[str] = set()
        # Und die Kennungen der Sessions selbst. Waehrend eines Starts steht
        # `container_id` noch nicht in der Zeile — der Container existiert
        # dann bereits und traegt die Session-Kennung als Kennzeichnung.
        # Ohne diesen zweiten Satz haelt der Aufraeumer ihn fuer eine Waise
        # und entfernt ihn mitten im Start.
        known_sessions: set[str] = set()
        for sess in live:
            known_sessions.add(str(sess.id))
            if sess.container_id:
                known.add(sess.container_id)

            # Eine Session, deren Container nicht mehr existiert, ist keine
            # Session mehr. Sie hier stehen zu lassen hat einen konkreten
            # Preis: Sie zaehlt als „live", und der naechste Startversuch auf
            # derselben Vorlage bekommt sie zurueck statt einer neuen.
            # Eine Session ohne Container-Kennung startet gerade erst. Sie
            # hat noch keinen Container, den man vermissen koennte.
            if sess.container_id and not _container_da(sess):
                if sess.template and sess.template.klasse == "root":
                    from .routers.sessions import platz_ohne_lauf
                    platz_ohne_lauf(sess, "container_beendet")
                    log.warning("Root-Arbeitsplatz %s lief nicht mehr — angehalten "
                                "(Protokoll: docker logs %s)", sess.id,
                                sess.container_id[:12] if sess.container_id else "?")
                    continue
                sess.status = "stopped"
                sess.ended_at = now
                sess.end_reason = "container_weg"
                log.info("Session %s hatte keinen Container mehr", sess.id)
                continue

            if sess.template_id in beschaeftigt:
                continue

            idle_minutes = sess.template.idle_minutes if sess.template else 60
            if idle_minutes >= 100_000:
                continue
            if now - sess.last_seen_at < timedelta(minutes=idle_minutes):
                continue

            action = sess.template.idle_action if sess.template else "stop"
            # Ein Root-Arbeitsplatz wird bei Leerlauf **angehalten**, nie
            # geloescht und nie bloss pausiert — gleich, was die Vorlage sagt.
            # Geloescht waere alles weg, was der Nutzer installiert hat.
            if sess.template and sess.template.klasse == "root":
                try:
                    from .routers.sessions import platz_anhalten
                    platz_anhalten(db, sess, None, None, "idle")
                    log.info("Root-Arbeitsplatz %s wegen Leerlauf angehalten", sess.id)
                except Exception as exc:  # noqa: BLE001 — der Reaper darf nie sterben
                    log.warning("Anhalten von %s fehlgeschlagen: %s", sess.id, exc)
                continue
            try:
                if action == "delete" and sess.container_id:
                    agent_client.remove_container(sess.container_id)
                    sess.status = "stopped"
                elif action == "pause" and sess.container_id:
                    agent_client.container_action(sess.container_id, "pause")
                    sess.status = "paused"
                elif sess.container_id:
                    agent_client.container_action(sess.container_id, "stop")
                    sess.status = "stopped"
            except Exception as exc:  # noqa: BLE001 — der Reaper darf nie sterben
                log.warning("Aufräumen von %s fehlgeschlagen: %s", sess.id, exc)
                continue

            if sess.status == "stopped":
                sess.ended_at = now
            sess.end_reason = "idle"
            log.info("Session %s wegen Leerlauf: %s", sess.id, action)

        # Aufraeumen. Zwei Faelle:
        #  - Waisen: tragen eine OTA-Kennzeichnung, sind der DB aber unbekannt.
        #  - Leichen: Container zu Sessions, die fehlgeschlagen oder laengst
        #    beendet sind — **auch die wegen Leerlauf gestoppten**. Hier stand
        #    bis zum 2026-10-07, ein solcher Container bleibe liegen, "damit er
        #    schnell wieder anlaeuft". Gebaut war das nie: Ein neuer Start nimmt
        #    nur Sessions in LIVE wieder auf, nie gestoppte. Die Container
        #    blieben fuer immer liegen, je rund 340 MB — auf der
        #    Entwicklungsmaschine zehn Stueck. Das Zuhause liegt ausserhalb im
        #    Profil; verloren geht nichts, was ein neuer Start nicht ohnehin
        #    verwirft.
        # Angehaltene Root-Arbeitsplaetze: Ihr Container **ist** der Zustand.
        # Ohne diese Zeile hielte der Aufraeumer ihn fuer eine Leiche.
        keep_stopped = {
            s.container_id for s in db.scalars(select(SessionModel).where(
                SessionModel.status == "angehalten")).all() if s.container_id
        }
        try:
            for orphan in agent_client.orphans():
                cid = orphan["container_id"]
                if cid in known or cid in keep_stopped:
                    continue
                if orphan.get("session_id") in known_sessions:
                    continue
                log.info("Container ohne gültige Session entfernt: %s (%s)",
                         cid[:12], orphan["status"])
                agent_client.remove_container(cid)
        except Exception as exc:  # noqa: BLE001
            log.debug("Aufräumen nicht möglich: %s", exc)

        db.commit()


def _ki_haushalt(runde: int) -> None:
    """Der KI-Durchgang: Zahlen abholen (jede Minute), die Konfiguration alle
    zehn Minuten erneut schicken — ein neu angelegter Durchgang oder ein
    verlorener Aufruf heilt sich damit von selbst."""
    from . import ide_ai, ki_statistik

    with SessionLocal() as db:
        if runde % 10 == 0:
            ide_ai.durchgang_schieben(db)
        # Immer abholen, auch ausgeschaltet: Was im Spool liegt, wurde
        # gezählt, als die Statistik lief — es gehört in die Datenbank, wo
        # die Fristen es löschen, nicht vergessen auf die Platte.
        neu = ki_statistik.abholen(db)
        if neu:
            log.info("KI-Nutzung: %d Anfragen übernommen", neu)


def _ki_aufraeumen() -> dict[str, int]:
    from . import git_geheimnisse, ki_sicherheit, ki_statistik

    with SessionLocal() as db:
        weg = ki_statistik.aufraeumen(db)
        ki_sicherheit.aufraeumen(db)
        git_geheimnisse.aufraeumen(db)
        return weg


def _git_geheimnisse_takt() -> None:
    """Jede Minute: die Geheimnisprüfung in Forgejo nachziehen (neue
    Repositories, die an der Vorlage vorbeikamen) und die Zähler abholen."""
    from . import git, git_geheimnisse

    with SessionLocal() as db:
        if not git.an(db):
            return
        erg = git_geheimnisse.abgleichen(db)
        if erg["pushes"]:
            log.info("OTA-Git: %d Pushes auf Geheimnisse geprüft", erg["pushes"])


def _backup_due() -> bool:
    """Steht ein geplanter Sicherungslauf an?

    Es genuegt, minuetlich zu pruefen: Der Lauf gilt als erledigt, sobald
    ``last_run_at`` am selben Tag nach der geplanten Zeit liegt. Damit holt
    der Zeitplan einen Lauf auch nach, wenn der Dienst zur geplanten Minute
    gerade neu gestartet wurde.
    """
    from .models import BackupPolicy

    now = datetime.now()
    with SessionLocal() as db:
        policy = db.scalar(select(BackupPolicy))
        if policy is None or not policy.is_enabled:
            return False
        if policy.weekdays and now.weekday() not in policy.weekdays:
            return False

        planned = now.replace(hour=policy.hour, minute=policy.minute,
                              second=0, microsecond=0)
        if now < planned:
            return False
        if policy.last_run_at is not None:
            last = policy.last_run_at
            if last.tzinfo is not None:
                last = last.astimezone().replace(tzinfo=None)
            if last >= planned:
                return False
        return True


def _protokoll_aufraeumen() -> dict[str, int]:
    """Die Aufbewahrungsfristen anwenden. Laeuft einmal taeglich."""
    from . import audit

    with SessionLocal() as db:
        return audit.aufraeumen(db)


def _konten_papierkorb() -> dict:
    """Zuhause und Ablage gelöschter Konten nach Ablauf der Frist (konto_daten.py)."""
    from . import konto_daten

    with SessionLocal() as db:
        return konto_daten.papierkorb_leeren(db)


def _verzeichnis_takt() -> dict | None:
    """Der Abgleich der Verzeichnisgruppen, wenn er im Takt dran ist — und
    nur, wenn ueberhaupt ein Verzeichnis angebunden ist."""
    from . import keycloak, verzeichnis

    with SessionLocal() as db:
        if not verzeichnis.faellig(db):
            return None
        if keycloak.verzeichnis_lesen() is None:
            return None
        return verzeichnis.abgleichen(db, anlass="takt")


def _software_takt() -> dict | None:
    """Die stündliche Erfassung der Anwendungen (software.py). Fällig nach
    dem Zeitpunkt der letzten, damit ein Neustart der API sie weder
    verdoppelt noch um eine Stunde verschiebt."""
    from . import software

    with SessionLocal() as db:
        letzte = settings_store.get(db, settings_store.SOFTWARE_LETZTE) or {}
        try:
            alter = (datetime.now(timezone.utc)
                     - datetime.fromisoformat(letzte["zeit"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            alter = None
        if alter is not None and alter < software.INTERVALL_SEKUNDEN:
            return None
        try:
            return software.erfassen(db, "takt")
        except software.LaeuftSchon:
            return None


_git_zuletzt = 0.0


def _git_takt() -> None:
    """Alle 15 Minuten: Konten von OTA-Git abgleichen und Tokens beendeter
    Arbeitsplätze widerrufen — für alles, was an der Anmeldung vorbeigeht
    (Gruppen im Verzeichnis, ein Arbeitsplatz, den der Aufräumer schloss)."""
    global _git_zuletzt
    import time as _t
    from . import git

    if _t.monotonic() - _git_zuletzt < 900:
        return
    _git_zuletzt = _t.monotonic()
    with SessionLocal() as db:
        if not git.an(db):
            return
        try:
            stand = agent_client.git_status()  # zieht im Agent den Weg zu Keycloak nach
        except HTTPException as exc:
            log.warning("OTA-Git: Agent nicht erreichbar: %s", exc.detail)
            stand = {}
        if stand.get("veraltet") or stand.get("container") == "fehlt":
            # Neue Forgejo-Fassung nach einem Update: Container ersetzen,
            # die Daten bleiben im Volume. Ebenso, wenn der Container ganz
            # fehlt — etwa nachdem Docker seine Container verloren hat und
            # OTA neu aufgesetzt wurde (Handbuch Kapitel 12).
            if stand.get("container") == "fehlt":
                log.info("OTA-Git: Container fehlt, neu angelegt")
            else:
                log.info("OTA-Git: Container läuft auf %s, neu angelegt mit der aktuellen Fassung",
                         stand.get("bild"))
            try:
                git.einschalten(db)
            except (git.GitFehler, HTTPException) as exc:
                log.warning("OTA-Git: Erneuern fehlgeschlagen: %s", getattr(exc, "detail", exc))
                db.rollback()
        git.tokens_aufraeumen(db)
        git.konten_abgleichen(db)
        try:
            git.branchschutz_setzen(db)
        except git.GitFehler as exc:
            log.warning("OTA-Git: Branch-Schutz nicht gesetzt: %s", exc)
            db.rollback()


def _erweiterungen_takt() -> None:
    """Jede Minute: Gesundheit der Erweiterungen; alle 15 Minuten Tokens,
    Aufträge, Sperren und Routen abgleichen (erweiterungen.takt)."""
    from . import erweiterungen

    with SessionLocal() as db:
        if erweiterungen.alle(db):
            erweiterungen.takt(db)


async def _scheduler() -> None:
    from .routers.backups import run_scheduled

    # Der Tag, an dem zuletzt aufgeraeumt wurde. Beim Start leer, damit ein
    # Dienst, der lange stand, nicht bis zum naechsten Datumswechsel wartet.
    zuletzt_aufgeraeumt: date | None = None

    runde = 0
    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(_ki_haushalt, runde)
        except Exception as exc:  # noqa: BLE001 — der Zeitplaner darf nie sterben
            log.warning("KI-Nutzung nicht abgeholt: %s", exc)
        runde += 1
        try:
            if await asyncio.to_thread(_backup_due):
                log.info("Geplante Sicherung startet")
                counts = await asyncio.to_thread(run_scheduled)
                log.info("Geplante Sicherung fertig: %s", counts)
        except Exception as exc:  # noqa: BLE001 — der Zeitplaner darf nie sterben
            log.warning("Geplante Sicherung fehlgeschlagen: %s", exc)

        # Einmal je Kalendertag, unabhaengig vom Sicherungsplan: Die Fristen
        # gelten auch in einer Anlage, in der niemand eine Sicherung
        # eingerichtet hat.
        heute = date.today()
        if zuletzt_aufgeraeumt != heute:
            try:
                weg = await asyncio.to_thread(_protokoll_aufraeumen)
                zuletzt_aufgeraeumt = heute
                if weg["verhalten"] or weg["verwaltung"]:
                    log.info("Protokoll aufgeraeumt: %d Verhalten, %d Verwaltung",
                             weg["verhalten"], weg["verwaltung"])
            except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
                log.warning("Protokoll nicht aufgeraeumt: %s", exc)
            try:
                weg = await asyncio.to_thread(_ki_aufraeumen)
                if weg["anfragen"] or weg["stunden"]:
                    log.info("KI-Nutzung aufgeraeumt: %d Anfragen, %d Stundensummen",
                             weg["anfragen"], weg["stunden"])
            except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
                log.warning("KI-Nutzung nicht aufgeraeumt: %s", exc)
            try:
                weg = await asyncio.to_thread(_konten_papierkorb)
                if weg.get("entfernt"):
                    log.info("Daten gelöschter Konten endgültig entfernt: %s",
                             ", ".join(e.get("name") or e["kennung"] for e in weg["entfernt"]))
            except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
                log.warning("Papierkorb gelöschter Konten nicht geleert: %s", exc)
            # Speicherabbilder abgestuerzter Programme aus den Zuhausen
            # (agent/otaagent/kerne.py). Beim Messen vor einem Start raeumt
            # der Agent ohnehin das eine Zuhause; das hier haelt die Anzeige
            # in der Verwaltung ehrlich.
            try:
                weg = await asyncio.to_thread(agent_client.kerne_raeumen)
                if weg.get("dateien"):
                    log.info("Speicherabbilder entfernt: %d Dateien, %.1f MB",
                             weg["dateien"], weg["bytes"] / 1024 ** 2)
            except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
                log.warning("Speicherabbilder nicht entfernt: %s", exc)

        try:
            await asyncio.to_thread(_git_geheimnisse_takt)
        except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
            log.warning("OTA-Git: Geheimnisprüfung nicht abgeglichen: %s",
                        getattr(exc, "detail", exc))
        try:
            await asyncio.to_thread(_git_takt)
            await asyncio.to_thread(_erweiterungen_takt)
        except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
            log.warning("OTA-Git-Abgleich fehlgeschlagen: %s", exc)

        # Geteilte Ordner messen, alle zehn Minuten (routers/freigaben.py).
        if runde % 10 == 1:
            try:
                await asyncio.to_thread(freigaben_router.messen)
            except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
                log.warning("Geteilte Ordner nicht gemessen: %s", getattr(exc, "detail", exc))

        try:
            await asyncio.to_thread(_software_takt)
        except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
            log.warning("Softwareerfassung fehlgeschlagen: %s", exc)

        try:
            stand = await asyncio.to_thread(_verzeichnis_takt)
            if stand is not None:
                log.info("Verzeichnisabgleich: %s", "ok" if stand.get("ok")
                         else stand.get("fehler"))
        except Exception as exc:  # noqa: BLE001 — derselbe Grund wie oben
            log.warning("Verzeichnisabgleich fehlgeschlagen: %s", exc)



def _syslog_takt() -> int:
    from . import syslog

    with SessionLocal() as db:
        return syslog.takt(db)


async def _syslog() -> None:
    """Alle fünf Sekunden: neue Protokolleinträge an den Syslog-Server
    (syslog.py). Ist er aus, kostet das eine Abfrage der Einstellung."""
    from . import syslog

    while True:
        await asyncio.sleep(syslog.TAKT_SEKUNDEN)
        try:
            # Ein Rückstand (Server war weg) geht stapelweise nach.
            while await asyncio.to_thread(_syslog_takt) >= syslog.STAPEL:
                pass
        except Exception as exc:  # noqa: BLE001 — der Takt darf nie sterben
            log.warning("Syslog-Takt: %s", exc)


async def _reaper() -> None:
    while True:
        await asyncio.sleep(REAP_INTERVAL)
        try:
            await asyncio.to_thread(_reap_once)
        except Exception as exc:  # noqa: BLE001
            log.warning("Reaper-Durchlauf fehlgeschlagen: %s", exc)


async def _keycloak_fristen() -> None:
    """Keycloaks SSO-Fristen beim Start an OTAs Anmeldefrist angleichen.

    Beim Start, weil eine bestehende Anlage sonst bei Keycloaks Vorgabe von
    30 Minuten bliebe, bis jemand die Frist in den Einstellungen anfasst.
    Keycloak startet womoeglich gerade mit — deshalb ein paar Versuche im
    Hintergrund statt eines Fehlers beim Hochfahren.
    """
    from . import keycloak

    letzter: Exception | None = None
    for _ in range(20):
        try:
            with SessionLocal() as db:
                minuten = settings_store.idle_minutes(db)
            await asyncio.to_thread(keycloak.sitzungsfristen_setzen, minuten)
            log.info("Keycloak-Sitzungsfrist angeglichen: %d Minuten", minuten)
            # Die Anmeldeseite zweisprachig, Vorgabe wie in OTA.
            with SessionLocal() as db:
                sprache = settings_store.get(db, settings_store.UI_SPRACHE)
            await asyncio.to_thread(keycloak.sprache_setzen, sprache)
            # Und der Zugang der Anwendungen: nach einem Update (der Bestand
            # bekommt „fuer alle") und wenn sich der Anmeldefluss des Realms
            # geaendert hat, auf dem die Fluesse der Anwendungen aufbauen.
            from .routers.webapps import zugang_alle

            await asyncio.to_thread(zugang_alle)
            return
        except Exception as exc:  # noqa: BLE001 — Keycloak startet vielleicht noch
            letzter = exc
        await asyncio.sleep(30)
    log.warning("Keycloak-Sitzungsfrist nicht angeglichen: %s", letzter)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Drei Schritte, und jeder deckt ab, was der vorige nicht kann:
    #
    #   1. Migrationen (migrate.py) — der eigentliche Weg. Baut eine leere
    #      Datenbank auf und uebernimmt eine bestehende per Stempel.
    #   2. create_all — legt Tabellen an, die noch keine Migration hat.
    #   3. schema_sync — ergaenzt fehlende Spalten. create_all tut das nicht,
    #      und genau daran ist am 2026-08-27 eine laufende Anlage gescheitert:
    #      neue Spalte im Modell, "Schema bereit" im Protokoll, und danach
    #      scheiterte jede Abfrage auf die Tabelle.
    #
    # Schritt 2 und 3 sind das Netz fuers Weiterbauen, nicht der Ersatz fuer
    # eine Migration. Was sie ergaenzen, steht im Protokoll und gehoert
    # nachgetragen.
    migrate.run(engine)
    Base.metadata.create_all(bind=engine)
    added = schema_sync.sync(engine)
    if added:
        log.info("Schema ergänzt: %s", ", ".join(added))
    log.info("Schema bereit")

    # Die mitgelieferten Rezepte gehoeren in dieselbe Tabelle wie selbst
    # gebaute. Sonst gaebe es zwei Quellen fuer dasselbe.
    with SessionLocal() as db:
        try:
            recipes.ensure_builtins(db)
        except Exception as exc:  # noqa: BLE001 — der Start darf daran nicht scheitern
            log.warning("Mitgelieferte Rezepte nicht angelegt: %s", exc)

        # Dasselbe fuer die Netzprofile. Eine leere Liste waere keine Vorgabe,
        # sondern eine Aufgabe — und bis sie jemand erledigt, sieht niemand,
        # was eigentlich gilt.
        try:
            angelegt = netprofiles.ensure_builtins(db)
            if angelegt:
                log.info("Netzprofile angelegt: %d", angelegt)
        except Exception as exc:  # noqa: BLE001
            log.warning("Mitgelieferte Netzprofile nicht angelegt: %s", exc)

    # Die Gruppe für den Datenschutz (Kapitel 42): da, ohne dass jemand
    # `seed` laufen lässt — eine Anlage, die schon steht, bekommt sie so auch.
    with SessionLocal() as db:
        try:
            from . import datenschutz
            datenschutz.gruppe_sicherstellen(db)
        except Exception as exc:  # noqa: BLE001
            log.warning("Gruppe datenschutz nicht angelegt: %s", exc)

    # Die Routen der Erweiterungen: Ein neu angelegter Traefik oder Agent
    # kennt sie sonst erst nach dem nächsten Abgleich.
    with SessionLocal() as db:
        try:
            from . import erweiterungen
            if erweiterungen.alle(db):
                erweiterungen.routen_schieben(db)
        except Exception as exc:  # noqa: BLE001
            log.warning("Routen der Erweiterungen nicht geschrieben: %s", exc)

    tasks = [asyncio.create_task(_reaper()), asyncio.create_task(_scheduler()),
             asyncio.create_task(_keycloak_fristen()), asyncio.create_task(_syslog())]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title="OpenTerminalApps API",
    version="0.1.0",
    lifespan=lifespan,
    # Kein oeffentliches Schema — die API ist kein Produkt fuer Dritte.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.include_router(auth.router)
app.include_router(templates.router)
app.include_router(builds.router)
app.include_router(backups.router)
app.include_router(sessions.router)
app.include_router(admin.router)
app.include_router(arbeitsplaetze.router)
app.include_router(paketquellen_router.router)
app.include_router(help_router.router)
app.include_router(pwa.router)
app.include_router(branding.router)
app.include_router(netprofiles.router)
app.include_router(firewall_router.router)
app.include_router(files.router)
app.include_router(groupfiles.router)
app.include_router(webapps.router)
app.include_router(recipes_router.router)
app.include_router(shared_router.router)
app.include_router(skeleton_router.router)
app.include_router(identity_router.router)
app.include_router(registries_router.router)
app.include_router(internal.router)
app.include_router(monitoring.router)
app.include_router(software_router.router)
app.include_router(git_router.router)
app.include_router(ide_ai_router.router)
app.include_router(ki_nutzung_router.router)
app.include_router(ki_sicherheit_router.router)
app.include_router(datenschutz_router.router)
app.include_router(syslog_router.router)
app.include_router(opencode_router.router)
app.include_router(erweiterungen_router.router)
app.include_router(umfragen_router.router)
app.include_router(news_router.router)
app.include_router(freigaben_router.router)
app.include_router(dsgvo_router.router)
app.include_router(ki_nutzung_router.eigen)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    log.exception("Unbehandelter Fehler bei %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Unerwarteter Fehler. Der Vorgang wurde abgebrochen."},
    )
