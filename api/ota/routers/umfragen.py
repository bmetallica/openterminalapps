"""Umfragen in den News (Handbuch Kapitel 11, 2026-12-18).

Ein News-Beitrag kann eine Umfrage tragen: Fragen mit eigenen
Antwortmöglichkeiten (eine oder mehrere wählbar) oder mit Freitext. Ein
**Tag** fasst Umfragen für die Auswertung zusammen. Ausgewertet wird nur für
die Verwaltung (`settings.manage`), im Reiter „Umfrageergebnisse“: je
Antwortmöglichkeit der Anteil, bei Freitexten alle Antworten, dazu ein
CSV-Export je Tag.

**Anonym, aber bearbeitbar.** Gespeichert wird je Teilnahme nicht das Konto,
sondern ein HMAC aus Umfrage und Konto. Der Schlüssel dazu wird aus
`OTA_JWT_SECRET` abgeleitet und liegt nicht in der Datenbank. So findet OTA
die eigene Antwort zum Ändern wieder, aber weder die Oberfläche noch die
Datenbank allein ordnen eine Antwort einem Menschen zu. Ohne Zeitstempel und
ohne Eintrag im Protokoll: Beides ließe sich sonst nebeneinanderlegen. Wer den
Server samt Schlüssel in der Hand hat, könnte die Zuordnung nachrechnen; das
ist der Preis dafür, dass sich Antworten ändern lassen (dsgvo.md, 2.13).
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import secrets
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from .. import audit
from ..config import settings
from ..db import get_db
from ..deps import current_user, require_permission
from ..models import NewsBeitrag, Umfrage, UmfrageAntwort, User

router = APIRouter(prefix="/api/news", tags=["news"])
verwalten = require_permission("settings.manage")

MAX_FRAGEN = 50
MAX_OPTIONEN = 30
MAX_FREITEXT = 5000


# ------------------------------------------------------------ Eingaben

class FrageIn(BaseModel):
    id: str | None = Field(default=None, max_length=16)
    text: str = Field(min_length=1, max_length=500)
    art: str = Field(pattern="^(auswahl|freitext)$")
    optionen: list[str] = []
    mehrfach: bool = False


class UmfrageIn(BaseModel):
    tag: str = Field(min_length=1, max_length=120)
    fragen: list[FrageIn] = Field(min_length=1, max_length=MAX_FRAGEN)
    ende_am: datetime | None = None
    geschlossen: bool = False


class AntwortIn(BaseModel):
    # Je Frage: bei Auswahl die Nummern der Antwortmöglichkeiten, bei
    # Freitext der Text. Fehlt eine Frage, ist sie unbeantwortet.
    antworten: dict[str, list[int] | str]


def _fehler(text: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, text)


def _fragen_pruefen(fragen: list[FrageIn]) -> list[dict]:
    raus: list[dict] = []
    for f in fragen:
        text = f.text.strip()
        if not text:
            raise _fehler("Jede Frage braucht einen Text.")
        optionen = [o.strip() for o in f.optionen if o.strip()]
        if f.art == "auswahl":
            if len(optionen) < 2:
                raise _fehler("Eine Auswahlfrage braucht mindestens zwei Antwortmöglichkeiten.")
            if len(optionen) > MAX_OPTIONEN or any(len(o) > 200 for o in optionen):
                raise _fehler("Höchstens 30 Antwortmöglichkeiten mit je 200 Zeichen, bitte.")
            if len(set(optionen)) != len(optionen):
                raise _fehler("Jede Antwortmöglichkeit nur einmal, bitte.")
        else:
            optionen = []
        raus.append({"id": f.id or secrets.token_hex(4), "text": text, "art": f.art,
                     "optionen": optionen, "mehrfach": f.art == "auswahl" and f.mehrfach})
    if len({f["id"] for f in raus}) != len(raus):
        raise _fehler("Zwei Fragen mit derselben Kennung.")
    return raus


def _gleicher_aufbau(alt: list[dict], neu: list[dict]) -> bool:
    """Gibt es schon Antworten, dürfen sich nur noch Texte ändern: dieselben
    Fragen in derselben Reihenfolge, dieselbe Art, gleich viele Möglichkeiten."""
    if len(alt) != len(neu):
        return False
    return all(a["id"] == n["id"] and a["art"] == n["art"] and a.get("mehrfach") == n["mehrfach"]
               and len(a.get("optionen") or []) == len(n["optionen"]) for a, n in zip(alt, neu))


# ------------------------------------------------------------ Hilfen für news.py

def _schluessel() -> bytes:
    return hmac.new(settings().jwt_secret.encode(), b"ota-umfragen", hashlib.sha256).digest()


def teilnehmer(umfrage_id: uuid.UUID, user_id: uuid.UUID) -> str:
    return hmac.new(_schluessel(), f"{umfrage_id}:{user_id}".encode(), hashlib.sha256).hexdigest()


def _offen(u: Umfrage) -> bool:
    return not u.geschlossen and (u.ende_am is None or u.ende_am > datetime.now(timezone.utc))


def _anzahl(db: DbSession, u: Umfrage) -> int:
    return db.scalar(select(func.count()).select_from(UmfrageAntwort)
                     .where(UmfrageAntwort.umfrage_id == u.id)) or 0


def zu_beitrag(db: DbSession, b: NewsBeitrag, user: User, verwaltung: bool) -> dict | None:
    """Was ein Beitrag über seine Umfrage zeigt. Die Zahl der Teilnahmen nur
    für die Verwaltung; die eigene Antwort nur dem Menschen selbst."""
    u = db.scalar(select(Umfrage).where(Umfrage.news_id == b.id))
    if u is None:
        return None
    meine = db.get(UmfrageAntwort, (u.id, teilnehmer(u.id, user.id)))
    raus = {"id": str(u.id), "tag": u.tag, "fragen": u.fragen,
            "ende_am": u.ende_am.isoformat() if u.ende_am else None,
            "geschlossen": u.geschlossen, "offen": _offen(u),
            "meine": meine.antworten if meine else None}
    if verwaltung:
        raus["teilnahmen"] = _anzahl(db, u)
    return raus


def setzen(db: DbSession, b: NewsBeitrag, body: UmfrageIn | None) -> None:
    """Die Umfrage eines Beitrags anlegen, ändern oder abnehmen."""
    u = db.scalar(select(Umfrage).where(Umfrage.news_id == b.id))
    if body is None:
        if u is not None:
            if _anzahl(db, u):
                u.news_id = None  # Ergebnisse bleiben, der Beitrag ist sie los
            else:
                db.delete(u)
        return
    fragen = _fragen_pruefen(body.fragen)
    if u is None:
        u = Umfrage(id=uuid.uuid4(), news_id=b.id, angelegt_am=datetime.now(timezone.utc))
        db.add(u)
    elif _anzahl(db, u) and not _gleicher_aufbau(u.fragen, fragen):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Auf diese Umfrage gibt es schon Antworten. Texte lassen sich noch "
                            "ändern, Fragen und Antwortmöglichkeiten nicht mehr hinzufügen, "
                            "entfernen oder umstellen.")
    u.tag = " ".join(body.tag.split())
    u.titel = b.titel
    u.fragen = fragen
    u.ende_am = body.ende_am
    u.geschlossen = body.geschlossen


# ------------------------------------------------------------ Teilnehmen

def _umfrage_zum_beitrag(db: DbSession, news_id: uuid.UUID) -> Umfrage:
    b = db.get(NewsBeitrag, news_id)
    u = db.scalar(select(Umfrage).where(Umfrage.news_id == news_id)) if b and not b.entwurf else None
    if u is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Diese Umfrage gibt es nicht.")
    return u


@router.put("/{news_id}/umfrage")
def antworten(news_id: uuid.UUID, body: AntwortIn, user: User = Depends(current_user),
              db: DbSession = Depends(get_db)) -> dict:
    """Antworten abgeben oder ändern. Kein Eintrag im Protokoll (anonym)."""
    u = _umfrage_zum_beitrag(db, news_id)
    if not _offen(u):
        raise HTTPException(status.HTTP_409_CONFLICT, "Diese Umfrage ist geschlossen.")
    sauber: dict[str, list[int] | str] = {}
    fragen = {f["id"]: f for f in u.fragen}
    for fid, wert in body.antworten.items():
        f = fragen.get(fid)
        if f is None:
            raise _fehler("Diese Frage gibt es in der Umfrage nicht.")
        if f["art"] == "freitext":
            if not isinstance(wert, str):
                raise _fehler("Hier gehört ein Text hin.")
            text = wert.strip()
            if len(text) > MAX_FREITEXT:
                raise _fehler("Höchstens 5000 Zeichen je Freitext, bitte.")
            if text:
                sauber[fid] = text
        else:
            if not isinstance(wert, list) or not all(isinstance(i, int) for i in wert):
                raise _fehler("Hier gehört eine Auswahl hin.")
            wahl = sorted(set(wert))
            if any(not 0 <= i < len(f["optionen"]) for i in wahl):
                raise _fehler("Diese Antwortmöglichkeit gibt es nicht.")
            if len(wahl) > 1 and not f.get("mehrfach"):
                raise _fehler("Bei dieser Frage ist nur eine Antwort möglich.")
            if wahl:
                sauber[fid] = wahl
    if not sauber:
        raise _fehler("Bitte mindestens eine Frage beantworten.")
    schluessel = teilnehmer(u.id, user.id)
    zeile = db.get(UmfrageAntwort, (u.id, schluessel))
    if zeile is None:
        db.add(UmfrageAntwort(umfrage_id=u.id, teilnehmer=schluessel, antworten=sauber))
    else:
        zeile.antworten = sauber
    db.commit()
    return {"meine": sauber}


@router.delete("/{news_id}/umfrage")
def zurueckziehen(news_id: uuid.UUID, user: User = Depends(current_user),
                  db: DbSession = Depends(get_db)) -> dict:
    """Die eigene Antwort ganz zurücknehmen, solange die Umfrage offen ist."""
    u = _umfrage_zum_beitrag(db, news_id)
    if not _offen(u):
        raise HTTPException(status.HTTP_409_CONFLICT, "Diese Umfrage ist geschlossen.")
    zeile = db.get(UmfrageAntwort, (u.id, teilnehmer(u.id, user.id)))
    if zeile is not None:
        db.delete(zeile)
        db.commit()
    return {"meine": None}


# ------------------------------------------------------------ Auswerten

@router.get("/umfragen", dependencies=[Depends(verwalten)])
def tags(db: DbSession = Depends(get_db)) -> list[dict]:
    """Alle Tags mit der Zahl ihrer Umfragen und Teilnahmen, neueste zuerst."""
    zeilen = db.execute(
        select(Umfrage.tag, func.count(func.distinct(Umfrage.id)), func.count(UmfrageAntwort.teilnehmer),
               func.max(Umfrage.angelegt_am))
        .outerjoin(UmfrageAntwort, UmfrageAntwort.umfrage_id == Umfrage.id)
        .group_by(Umfrage.tag).order_by(func.max(Umfrage.angelegt_am).desc())).all()
    return [{"tag": t, "umfragen": n, "antworten": a} for t, n, a, _ in zeilen]


def _umfragen_mit_tag(db: DbSession, tag: str) -> list[Umfrage]:
    liste = db.scalars(select(Umfrage).where(Umfrage.tag == tag).order_by(Umfrage.angelegt_am)).all()
    if not liste:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Diesen Umfragen-Tag gibt es nicht.")
    return list(liste)


def _antworten(db: DbSession, u: Umfrage) -> list[dict]:
    # Nach dem HMAC sortiert: eine feste, aber zufällige Reihenfolge, die
    # nichts über den Zeitpunkt verrät.
    return [a.antworten for a in db.scalars(select(UmfrageAntwort)
                                            .where(UmfrageAntwort.umfrage_id == u.id)
                                            .order_by(UmfrageAntwort.teilnehmer)).all()]


@router.get("/umfragen/ergebnisse", dependencies=[Depends(verwalten)])
def ergebnisse(tag: str, db: DbSession = Depends(get_db)) -> dict:
    raus = []
    for u in _umfragen_mit_tag(db, tag):
        alle = _antworten(db, u)
        fragen = []
        for f in u.fragen:
            gegeben = [a[f["id"]] for a in alle if f["id"] in a]
            eintrag: dict = {"id": f["id"], "text": f["text"], "art": f["art"],
                             "mehrfach": f.get("mehrfach", False), "beantwortet": len(gegeben)}
            if f["art"] == "freitext":
                eintrag["texte"] = [str(g) for g in gegeben]
            else:
                zaehler = [0] * len(f["optionen"])
                for g in gegeben:
                    for i in g if isinstance(g, list) else []:
                        if 0 <= i < len(zaehler):
                            zaehler[i] += 1
                eintrag["optionen"] = [
                    {"text": o, "anzahl": z,
                     "prozent": round(100 * z / len(gegeben), 1) if gegeben else 0.0}
                    for o, z in zip(f["optionen"], zaehler)]
            fragen.append(eintrag)
        raus.append({"id": str(u.id), "titel": u.titel, "news_id": str(u.news_id) if u.news_id else None,
                     "offen": _offen(u), "teilnahmen": len(alle), "fragen": fragen})
    return {"tag": tag, "umfragen": raus}


@router.get("/umfragen/ergebnisse.csv", dependencies=[Depends(verwalten)])
def ergebnisse_csv(tag: str, request: Request, user: User = Depends(verwalten),
                   db: DbSession = Depends(get_db)) -> Response:
    """Eine Zeile je Teilnahme und Umfrage, eine Spalte je Frage. Ohne Namen
    und ohne Zeitpunkt; die Nummer ist nur fortlaufend."""
    puffer = io.StringIO()
    w = csv.writer(puffer, delimiter=";")
    for u in _umfragen_mit_tag(db, tag):
        w.writerow([u.titel or tag])
        w.writerow(["Nr."] + [f["text"] for f in u.fragen])
        for nr, a in enumerate(_antworten(db, u), 1):
            zeile = [str(nr)]
            for f in u.fragen:
                wert = a.get(f["id"])
                if wert is None:
                    zeile.append("")
                elif f["art"] == "freitext":
                    zeile.append(str(wert))
                else:
                    zeile.append(" | ".join(f["optionen"][i] for i in wert if 0 <= i < len(f["optionen"])))
            w.writerow(zeile)
        w.writerow([])
    audit.record(db, "umfrage.exportiert", actor=user, object_type="umfrage", object_id=tag,
                 request=request)
    db.commit()
    name = "".join(c if c.isalnum() else "-" for c in tag).strip("-") or "umfrage"
    # Mit BOM, damit Excel die Umlaute erkennt.
    return Response("﻿" + puffer.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


@router.delete("/umfragen/{umfrage_id}", dependencies=[Depends(verwalten)])
def umfrage_loeschen(umfrage_id: uuid.UUID, request: Request, user: User = Depends(verwalten),
                     db: DbSession = Depends(get_db)) -> dict:
    """Eine Umfrage samt allen Antworten löschen. Der Beitrag bleibt."""
    u = db.get(Umfrage, umfrage_id)
    if u is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Diese Umfrage gibt es nicht.")
    audit.record(db, "umfrage.geloescht", actor=user, object_type="umfrage", object_id=str(u.id),
                 request=request, tag=u.tag, titel=u.titel)
    db.delete(u)
    db.commit()
    return {"status": "geloescht"}
