"""Geteilte Ordner — ein Mensch teilt einen Ordner mit anderen.

Die vierte Ablage neben der [gemeinsamen](shared.py), der [eigenen](files.py)
und den [Gruppenlaufwerken](groupfiles.py). Der Unterschied ist wieder, wer
entscheidet: Hier legt jeder selbst Ordner an und bestimmt, wer sie sieht und
wer hineinschreiben darf. Die Verwaltung stellt nur die Größe ein, ab der es
Hinweise gibt (Einstellungen → Platz), und schaltet die Ordner je Workspace ab.

* **Im Container** liegen sie unter `/mnt/shares/<besitzer>/<name>` und im
  Zuhause als `~/shares`, beim Besitzer genauso. Wer nur lesen darf, bekommt
  sie nur lesbar.
* **Ein Entzug wirkt sofort**, auch im laufenden und im pausierten
  Container: Der Agent hängt den Ordner dort aus (agent/otaagent/
  freigaben.py). Anders als bei den Gruppenlaufwerken — dort entscheidet die
  Verwaltung, hier ein Kollege, und wer etwas nicht mehr teilen will, meint
  jetzt.
* **Über der Größe** passiert nichts außer Hinweisen, an den Besitzer und an
  die Verwaltung. Eine Sperre hülfe nicht: Wer aufräumen soll, muss löschen
  können.
* **Die Verwaltung sieht keine Inhalte**, nur Name, Besitzer und Größe der
  Ordner über der Grenze. Wer hinein muss, lässt sich den Ordner teilen.
* Wer jemanden sucht, findet ihn erst ab drei Zeichen: Die Liste aller Konten
  ist nichts, was jeder einsehen muss.
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session as DbSession

from .. import agent_client, audit, settings_store
from ..db import SessionLocal, get_db
from ..deps import current_user
from ..models import GeteilterOrdner, OrdnerEmpfaenger, Session as SessionModel, User
from ..schemas import SharedDirIn

log = logging.getLogger("ota.freigaben")
router = APIRouter(prefix="/api/freigaben", tags=["freigaben"])

# Wie der Ordner im Container heißt. Dieselbe Regel prüft der Agent.
NAME = re.compile(r"^[^\W_][\w. -]{0,63}\Z")  # auch Umlaute; \w ist in Python Unicode
# Auch „stopped“: Der Agent merkt sich den Stand für den nächsten Start.
LIVE = ("starting", "running", "paused", "stopped")


# --------------------------------------------------------------- Hilfen

def grenze(db: DbSession) -> int:
    gb = int(settings_store.get(db, settings_store.FREIGABE_GB) or 0)
    return gb * 1024 ** 3


def _anmeldename(user: User) -> str:
    """Der Ordner des Besitzers in /mnt/shares: sein Anmeldename, bereinigt."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", user.username).strip("-.")[:64] or str(user.id)[:8]


def pfad(o: GeteilterOrdner) -> str:
    return f"{_anmeldename(o.besitzer)}/{o.name}"


def _person(u: User) -> dict:
    return {"id": str(u.id), "username": u.username, "anzeigename": u.display_name or u.username}


def soll(db: DbSession, user: User) -> list[dict]:
    """Was in den Containern dieses Menschen eingehängt sein soll."""
    eigene = db.scalars(select(GeteilterOrdner).where(GeteilterOrdner.besitzer_id == user.id)).all()
    geteilt = db.scalars(select(OrdnerEmpfaenger).where(OrdnerEmpfaenger.user_id == user.id)).all()
    raus = [{"id": str(o.id), "besitzer": str(o.besitzer_id), "pfad": pfad(o), "schreiben": True}
            for o in eigene]
    raus += [{"id": str(e.ordner.id), "besitzer": str(e.ordner.besitzer_id), "pfad": pfad(e.ordner),
              "schreiben": e.schreiben} for e in geteilt]
    return sorted(raus, key=lambda e: e["pfad"].lower())


def fuer_start(db: DbSession, user: User, tpl) -> list[dict] | None:
    """Für den Start eines Containers: None, wenn die Vorlage es abschaltet."""
    return soll(db, user) if getattr(tpl, "share_shelf", True) else None


def abgleichen(db: DbSession, user_ids: set[uuid.UUID], danach=None) -> None:
    """Die laufenden und pausierten Container dieser Menschen auf den neuen
    Stand bringen — im Hintergrund, die Anfrage wartet nicht darauf. `danach`
    läuft im selben Faden, wenn alle Container durch sind (etwa: die Dateien
    eines gelöschten Ordners entfernen, erst nachdem er überall ausgehängt
    ist)."""
    auftraege: list[tuple[str, list[dict]]] = []
    for s in db.scalars(select(SessionModel).where(SessionModel.user_id.in_(user_ids),
                                                   SessionModel.status.in_(LIVE))).all():
        if s.container_id and s.template.share_shelf:
            auftraege.append((s.container_id, soll(db, s.user)))

    def los() -> None:
        for cid, eintraege in auftraege:
            try:
                agent_client.freigaben_abgleich(cid, eintraege)
            except Exception as exc:  # noqa: BLE001 — ein Container ist kein Grund für die übrigen
                log.warning("Geteilte Ordner in %s nicht abgeglichen: %s", cid[:12],
                            getattr(exc, "detail", exc))
        if danach:
            try:
                danach()
            except Exception as exc:  # noqa: BLE001
                log.warning("Geteilte Ordner: Nacharbeit gescheitert: %s", getattr(exc, "detail", exc))

    if auftraege or danach:
        threading.Thread(target=los, name="freigaben-abgleich", daemon=True).start()


def vor_kontoloeschung(db: DbSession, user: User) -> set[uuid.UUID]:
    """Wer Ordner dieses Kontos eingehängt hat. Nach dem Löschen damit
    `abgleichen` aufrufen: Die Datenbankzeilen fallen mit dem Konto weg."""
    return {e.user_id for o in db.scalars(select(GeteilterOrdner).where(
        GeteilterOrdner.besitzer_id == user.id)).all() for e in o.empfaenger}


def messen() -> int:
    """Größe aller Ordner, vom regelmäßigen Lauf der API (main._scheduler)."""
    groessen = agent_client.freigaben_groessen()
    jetzt = datetime.now(timezone.utc)
    with SessionLocal() as db:
        ordner = db.scalars(select(GeteilterOrdner)).all()
        for o in ordner:
            o.groesse = int(groessen.get(str(o.id), 0))
            o.gemessen_am = jetzt
        db.commit()
    return len(ordner)


def _zugang(db: DbSession, me: User, kennung: uuid.UUID, schreiben: bool = False) -> GeteilterOrdner:
    """Der Ordner, wenn dieser Mensch ihn sehen (und, falls verlangt,
    beschreiben) darf. Sonst 404 — ein 403 verriete, dass es ihn gibt."""
    o = db.get(GeteilterOrdner, kennung)
    if o is not None:
        if o.besitzer_id == me.id:
            return o
        e = next((e for e in o.empfaenger if e.user_id == me.id), None)
        if e is not None:
            if schreiben and not e.schreiben:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "In diesen Ordner darfst du nur lesen.")
            return o
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Diesen Ordner gibt es nicht.")


def _eigener(db: DbSession, me: User, kennung: uuid.UUID) -> GeteilterOrdner:
    o = _zugang(db, me, kennung)
    if o.besitzer_id != me.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Das kann nur, wem der Ordner gehört.")
    return o


def _aus(o: GeteilterOrdner, me: User, max_bytes: int) -> dict:
    eigen = o.besitzer_id == me.id
    raus = {
        "id": str(o.id), "name": o.name, "pfad": f"/mnt/shares/{pfad(o)}",
        "besitzer": _person(o.besitzer), "eigen": eigen,
        "schreiben": eigen or any(e.schreiben for e in o.empfaenger if e.user_id == me.id),
        "groesse": o.groesse, "gemessen_am": o.gemessen_am,
        "ueber_grenze": bool(max_bytes and o.groesse > max_bytes),
    }
    if eigen:
        raus["empfaenger"] = [{**_person(e.user), "schreiben": e.schreiben}
                              for e in sorted(o.empfaenger, key=lambda e: e.user.username.lower())]
    return raus


# ------------------------------------------------------------ Endpunkte

class OrdnerIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class EmpfaengerIn(BaseModel):
    user_id: uuid.UUID
    schreiben: bool = False


def _name(db: DbSession, me: User, name: str, ausser: uuid.UUID | None = None) -> str:
    name = " ".join(name.split())
    if not NAME.match(name) or name.endswith((".", " ")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Ein Name aus Buchstaben, Ziffern, Leerzeichen, Punkt, Minus oder "
                            "Unterstrich, bitte; vorn ein Buchstabe oder eine Ziffer.")
    doppelt = db.scalar(select(GeteilterOrdner).where(
        GeteilterOrdner.besitzer_id == me.id, GeteilterOrdner.name == name))
    if doppelt is not None and doppelt.id != ausser:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Einen Ordner „{name}“ hast du schon.")
    return name


@router.get("")
def liste(me: User = Depends(current_user), db: DbSession = Depends(get_db)) -> dict:
    max_bytes = grenze(db)
    eigene = db.scalars(select(GeteilterOrdner).where(GeteilterOrdner.besitzer_id == me.id)
                        .order_by(GeteilterOrdner.name)).all()
    geteilt = [e.ordner for e in db.scalars(select(OrdnerEmpfaenger)
                                            .where(OrdnerEmpfaenger.user_id == me.id)).all()]
    geteilt.sort(key=lambda o: (o.besitzer.username.lower(), o.name.lower()))
    return {"meine": [_aus(o, me, max_bytes) for o in eigene],
            "mit_mir": [_aus(o, me, max_bytes) for o in geteilt],
            "grenze_bytes": max_bytes}


@router.get("/hinweise")
def hinweise(me: User = Depends(current_user), db: DbSession = Depends(get_db)) -> dict:
    """Ordner über der Grenze: die eigenen, und für die Verwaltung alle."""
    max_bytes = grenze(db)
    if not max_bytes:
        return {"grenze_bytes": 0, "eigene": [], "verwaltung": []}
    ueber = db.scalars(select(GeteilterOrdner).where(GeteilterOrdner.groesse > max_bytes)
                       .order_by(GeteilterOrdner.groesse.desc())).all()
    verwaltung = me.is_admin or "settings.manage" in me.permissions
    return {
        "grenze_bytes": max_bytes,
        "eigene": [{"id": str(o.id), "name": o.name, "groesse": o.groesse}
                   for o in ueber if o.besitzer_id == me.id],
        "verwaltung": [{"name": o.name, "besitzer": o.besitzer.username, "groesse": o.groesse}
                       for o in ueber] if verwaltung else [],
    }


@router.get("/personen")
def personen(q: str = "", me: User = Depends(current_user), db: DbSession = Depends(get_db)) -> list[dict]:
    """Mit wem sich teilen lässt. Erst ab drei Zeichen, höchstens zehn."""
    q = q.strip()
    if len(q) < 3:
        return []
    muster = "%" + re.sub(r"([\\%_])", r"\\\1", q) + "%"
    treffer = db.scalars(select(User).where(
        User.is_active.is_(True), User.id != me.id,
        or_(User.username.ilike(muster), User.display_name.ilike(muster)))
        .order_by(User.username).limit(10)).all()
    return [_person(u) for u in treffer]


@router.post("", status_code=status.HTTP_201_CREATED)
def anlegen(body: OrdnerIn, request: Request, me: User = Depends(current_user),
            db: DbSession = Depends(get_db)) -> dict:
    o = GeteilterOrdner(besitzer_id=me.id, name=_name(db, me, body.name))
    db.add(o)
    db.flush()
    audit.record(db, "freigabe.angelegt", actor=me, object_type="freigabe", object_id=str(o.id),
                 request=request, name=o.name)
    db.commit()
    db.refresh(o)
    abgleichen(db, {me.id})
    return _aus(o, me, grenze(db))


@router.patch("/{kennung}")
def umbenennen(kennung: uuid.UUID, body: OrdnerIn, request: Request,
               me: User = Depends(current_user), db: DbSession = Depends(get_db)) -> dict:
    o = _eigener(db, me, kennung)
    alt, o.name = o.name, _name(db, me, body.name, ausser=o.id)
    audit.record(db, "freigabe.umbenannt", actor=me, object_type="freigabe", object_id=str(o.id),
                 request=request, vorher=alt, name=o.name)
    db.commit()
    abgleichen(db, {me.id} | {e.user_id for e in o.empfaenger})
    return _aus(o, me, grenze(db))


@router.put("/{kennung}/empfaenger")
def teilen(kennung: uuid.UUID, body: list[EmpfaengerIn], request: Request,
           me: User = Depends(current_user), db: DbSession = Depends(get_db)) -> dict:
    """Mit wem der Ordner geteilt ist — die ganze Liste, nicht ein Zusatz."""
    o = _eigener(db, me, kennung)
    neu = {e.user_id: e.schreiben for e in body}
    if me.id in neu:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mit dir selbst musst du nicht teilen.")
    if len(neu) > 200:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mit höchstens 200 Menschen, bitte.")
    gefunden = {u.id: u for u in db.scalars(select(User).where(User.id.in_(neu))).all()}
    if set(neu) - set(gefunden):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ein Konto in der Liste gibt es nicht.")
    vorher = {e.user_id: e.schreiben for e in o.empfaenger}
    for e in list(o.empfaenger):
        if e.user_id not in neu:
            o.empfaenger.remove(e)
        else:
            e.schreiben = neu[e.user_id]
    for uid, schreiben in neu.items():
        if uid not in vorher:
            if not gefunden[uid].is_active:
                raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                    "{name} ist gesperrt.".replace("{name}", gefunden[uid].username))
            o.empfaenger.append(OrdnerEmpfaenger(user_id=uid, schreiben=schreiben))
    geaendert = {uid for uid in set(vorher) | set(neu) if vorher.get(uid) != neu.get(uid)}
    for uid in geaendert:
        audit.record(db, "freigabe.geteilt" if uid in neu else "freigabe.entzogen", actor=me,
                     object_type="freigabe", object_id=str(o.id), request=request, name=o.name,
                     mit=str(gefunden[uid].username if uid in gefunden else uid),
                     **({"schreiben": neu[uid]} if uid in neu else {}))
    db.commit()
    db.refresh(o)
    abgleichen(db, geaendert)
    return _aus(o, me, grenze(db))


@router.delete("/{kennung}/mich")
def verlassen(kennung: uuid.UUID, request: Request, me: User = Depends(current_user),
              db: DbSession = Depends(get_db)) -> dict:
    """Ein geteilter Ordner, den man nicht mehr haben will."""
    o = _zugang(db, me, kennung)
    if o.besitzer_id == me.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Den eigenen Ordner löschst du statt dessen.")
    o.empfaenger = [e for e in o.empfaenger if e.user_id != me.id]
    audit.record(db, "freigabe.verlassen", actor=me, object_type="freigabe", object_id=str(o.id),
                 request=request, name=o.name)
    db.commit()
    abgleichen(db, {me.id})
    return {"status": "ok"}


@router.delete("/{kennung}")
def loeschen(kennung: uuid.UUID, request: Request, me: User = Depends(current_user),
             db: DbSession = Depends(get_db)) -> dict:
    """Der Ordner samt Inhalt, für alle. Erst überall aushängen, dann die
    Dateien löschen."""
    o = _eigener(db, me, kennung)
    beteiligt = {me.id} | {e.user_id for e in o.empfaenger}
    besitzer, name = str(o.besitzer_id), o.name
    audit.record(db, "freigabe.geloescht", actor=me, object_type="freigabe", object_id=str(o.id),
                 request=request, name=name)
    db.delete(o)
    db.commit()
    abgleichen(db, beteiligt, danach=lambda: agent_client.freigabe_loeschen(besitzer, str(kennung)))
    return {"status": "ok"}


# --------------------------------------------------- Dateien im Browser

def _agent_pfad(o: GeteilterOrdner) -> tuple[str, str]:
    return str(o.besitzer_id), str(o.id)


@router.get("/{kennung}/dateien")
def dateien(kennung: uuid.UUID, path: str = "", me: User = Depends(current_user),
            db: DbSession = Depends(get_db)) -> dict:
    return agent_client.freigabe_list(*_agent_pfad(_zugang(db, me, kennung)), path)


@router.get("/{kennung}/datei")
def herunterladen(kennung: uuid.UUID, path: str, me: User = Depends(current_user),
                  db: DbSession = Depends(get_db)) -> Response:
    data, name = agent_client.freigabe_read(*_agent_pfad(_zugang(db, me, kennung)), path)
    return Response(content=data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/{kennung}/hochladen")
async def hochladen(kennung: uuid.UUID, request: Request, path: str = "",
                    file: UploadFile = File(...), me: User = Depends(current_user),
                    db: DbSession = Depends(get_db)) -> dict:
    o = _zugang(db, me, kennung, schreiben=True)
    data = await file.read()
    result = agent_client.freigabe_upload(*_agent_pfad(o), path, file.filename or "datei", data)
    # Wie bei den Gruppenlaufwerken: Hier ändert jemand etwas, das andere sehen.
    audit.record(db, "freigabe.hochgeladen", actor=me, object_type="freigabe", object_id=str(o.id),
                 request=request, name=o.name, path=f"{path}/{result.get('name')}".strip("/"),
                 size_bytes=len(data))
    db.commit()
    return result


@router.post("/{kennung}/ordner")
def ordner_anlegen(kennung: uuid.UUID, body: SharedDirIn, request: Request,
                   me: User = Depends(current_user), db: DbSession = Depends(get_db)) -> dict:
    o = _zugang(db, me, kennung, schreiben=True)
    result = agent_client.freigabe_mkdir(*_agent_pfad(o), body.path, body.name)
    audit.record(db, "freigabe.ordner_angelegt", actor=me, object_type="freigabe", object_id=str(o.id),
                 request=request, name=o.name, path=f"{body.path}/{body.name}".strip("/"))
    db.commit()
    return result


@router.delete("/{kennung}/dateien")
def datei_loeschen(kennung: uuid.UUID, path: str, request: Request,
                   me: User = Depends(current_user), db: DbSession = Depends(get_db)) -> dict:
    o = _zugang(db, me, kennung, schreiben=True)
    result = agent_client.freigabe_remove(*_agent_pfad(o), path)
    audit.record(db, "freigabe.datei_geloescht", actor=me, object_type="freigabe", object_id=str(o.id),
                 request=request, name=o.name, path=path)
    db.commit()
    return result
