"""Einen Root-Arbeitsplatz als Verwaltung starten, anhalten oder anzeigen —
ohne Browser. Läuft **in** ota-api (dort liegen Code, Datenbank und Agent):

    docker exec -i -w /app ota-api python - <aktion> <kennung> <verwalter> < scripts/platz_aktion.py

<aktion>     zeigen | starten | anhalten
<kennung>    Anfang der Sitzungskennung, etwa 638b91fe-e13 (aus ota-s-638b91fe-e13)
<verwalter>  Anmeldename eines Administrators; er steht im Protokoll als Handelnder

Dasselbe wie Betrieb → Arbeitsplätze → Starten/Anhalten (routers/arbeitsplaetze.py).
Fehlt der Container, merkt der erste Start das und der zweite baut ihn neu —
beides erledigt `starten` hier in einem Aufruf. Benutzt von
scripts/plaetze-zurueckspielen.sh (Handbuch Kapitel 12).

Ausgabe: eine Zeile `OK <zustand> <image>` oder `FEHLER <text>`, Rückgabe 0/1.
"""
import sys

from fastapi import HTTPException
from sqlalchemy import String, cast, select

from ota.db import SessionLocal
from ota.models import Session as S, User
from ota.routers import arbeitsplaetze as ap


def raus(text: str) -> None:
    print("FEHLER", text)
    sys.exit(1)


if len(sys.argv) != 4 or sys.argv[1] not in ("zeigen", "starten", "anhalten"):
    raus("Aufruf: zeigen|starten|anhalten <kennung> <verwalter>")
aktion, praefix, verwalter = sys.argv[1:4]
if len(praefix) < 8:
    raus("Kennung zu kurz")

with SessionLocal() as db:
    admin = db.scalar(select(User).where(User.username == verwalter))
    if admin is None or not admin.is_admin:
        raus(f"{verwalter} ist kein Administrator")
    treffer = db.scalars(select(S).where(cast(S.id, String).like(praefix + "%"))).all()
    if len(treffer) != 1:
        raus(f"{len(treffer)} Arbeitsplätze zu {praefix}")
    sid = treffer[0].id

    def bild() -> str:
        s = db.get(S, sid)
        return f"{s.template.slug} {s.user.username}"

    try:
        if aktion == "starten":
            for versuch in (1, 2):
                try:
                    ap.starten(sid, None, admin, db)
                    break
                except HTTPException as exc:
                    db.rollback()
                    # Erster Versuch: Container fehlt, OTA vergisst ihn (404).
                    # Der zweite baut neu.
                    if versuch == 2 or exc.status_code != 404:
                        raise
        elif aktion == "anhalten":
            ap.anhalten(sid, None, admin, db)
    except HTTPException as exc:
        raus(f"{exc.status_code} {exc.detail}")
    db.expire_all()
    s = db.get(S, sid)
    print("OK", s.status, s.container_id or "-", bild())
