"""Geteilte Ordner: ein Mensch legt einen Ordner an und teilt ihn mit anderen.

Wem was gehört und wer was sehen darf, entscheidet die API (routers/
freigaben.py). Hier steht nur das Wie:

* **Auf der Platte** liegt jeder Ordner unter `sharefiles/<besitzer>/<ordner>`,
  beides Kennungen. Der Besitzer vorn, damit ein gelöschtes Konto seine Ordner
  mit in den Papierkorb nimmt wie Zuhause und Ablage (konto_daten.py).
* **Im Container** hängt er unter `/mnt/shares/<besitzer>/<name>`, beim
  Besitzer selbst genauso; im Zuhause zeigt `~/shares` darauf. Wer nur lesen
  darf, bekommt ihn nur lesbar eingehängt.
* **Sofort.** Docker kann einem laufenden Container nichts mehr einhängen,
  und beim Fortsetzen eines Root-Arbeitsplatzes setzt es nur, was beim
  Anlegen galt. Deshalb kommen die Ordner **nie** über Docker, sondern immer
  über `abgleichen`: Ein kurzlebiger Helfer (dieses Abbild, privilegiert, im
  PID-Namensraum des Wirts) klont den Ordner im Namensraum des Wirts
  (`open_tree`) und setzt ihn in dem des Containers ab (`move_mount`) — wie
  bei LXCFS (lxcfs.py). Ein Entzug hängt aus (`umount`, lazy). Das geht auch
  mit einem pausierten Container und unter Sysbox; dort wird der Ordner mit
  dem Benutzernamensraum des Containers abgebildet (`MOUNT_ATTR_IDMAP`), sonst
  gehörten die Dateien im Container „nobody“. Geprüft am 2026-12-18.
* Was ein Container zuletzt haben sollte, steht unter `runtime/freigaben/`.
  Ein Neustart des Containers (neuer Namensraum) bekommt es daraus wieder.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import shutil
import struct
import sys
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger("ota.agent.freigaben")

MOUNT = "/mnt/shares"
# Ein Abschnitt eines Pfads im Container: der Anmeldename des Besitzers oder
# der Name des Ordners. Die API bereinigt; hier wird nur noch geprüft.
TEIL = re.compile(r"^[\w.-][\w. -]{0,63}\Z")


def wurzel() -> Path:
    return Path(os.environ.get("OTA_SHAREFILES_ROOT", "/srv/ota/sharefiles"))


def _kennung(text: str) -> str:
    return str(uuid.UUID(str(text)))


def ordner(besitzer: str, kennung: str, anlegen: bool = True) -> Path:
    """Das Verzeichnis eines geteilten Ordners. Eigentümer 1000 mit
    setgid-Bit, wie ein Gruppenlaufwerk (shared.group_root): Was darin
    entsteht, sollen alle Beteiligten ändern können."""
    from .shared import _wurzel

    basis = _wurzel(wurzel())
    pfad = basis / _kennung(besitzer) / _kennung(kennung)
    if anlegen and not pfad.is_dir():
        for p in (pfad.parent, pfad):
            if not p.is_dir():
                p.mkdir(mode=0o2775)
                try:
                    os.chown(p, 1000, 1000)
                except OSError:
                    pass
                os.chmod(p, 0o2775 if p == pfad else 0o0755)
    return pfad


def loeschen(besitzer: str, kennung: str) -> None:
    pfad = ordner(besitzer, kennung, anlegen=False)
    if pfad.is_dir() and not pfad.is_symlink():
        shutil.rmtree(pfad)
    try:
        pfad.parent.rmdir()  # der letzte Ordner dieses Besitzers: auch sein Verzeichnis
    except OSError:
        pass


def groessen() -> dict[str, int]:
    """Belegter Platz je Ordner, in Bytes — wie das Zuhause mit `du`."""
    from .main import _du

    raus: dict[str, int] = {}
    if not wurzel().is_dir():
        return raus
    for besitzer in wurzel().iterdir():
        if besitzer.name.startswith(".") or not besitzer.is_dir() or besitzer.is_symlink():
            continue
        for o in besitzer.iterdir():
            if o.is_dir() and not o.is_symlink():
                raus[o.name] = _du(str(o))
    return raus


# ------------------------------------------------------------ in Containern

def _plan(eintraege: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aus dem, was die API schickt, die Einhängepunkte. Was nicht passt,
    fällt weg, statt den Abgleich abzubrechen."""
    raus = []
    for e in eintraege or []:
        try:
            quelle = ordner(str(e["besitzer"]), str(e["id"]))
            teile = str(e["pfad"]).split("/")
        except (KeyError, ValueError, OSError) as exc:
            log.warning("Geteilter Ordner übersprungen: %s", exc)
            continue
        if len(teile) != 2 or not all(TEIL.match(t) and t.strip(" .") for t in teile):
            log.warning("Geteilter Ordner übersprungen: Pfad %r", e.get("pfad"))
            continue
        raus.append({"ziel": f"{MOUNT}/{teile[0]}/{teile[1]}", "quelle": str(quelle),
                     "id": quelle.name, "nur_lesen": not e.get("schreiben", True)})
    return raus


def _ablage(cid: str) -> Path:
    return Path(os.environ.get("OTA_RUNTIME_ROOT", "/srv/ota/runtime")) / "freigaben" / f"{cid}.json"


def abgleichen(client, container, eintraege: list[dict[str, Any]] | None) -> str:
    """Hängt in `container` genau die Ordner aus `eintraege` ein und alles
    andere unter /mnt/shares aus. `None` heißt: keine, und auch kein
    /mnt/shares (die Vorlage hat es abgeschaltet). Scheitert es, läuft der
    Arbeitsplatz weiter; die Antwort sagt, was geschah."""
    plan = _plan(eintraege or [])
    try:
        datei = _ablage(container.id)
        datei.parent.mkdir(parents=True, exist_ok=True)
        datei.write_text(json.dumps({"an": eintraege is not None, "eintraege": eintraege or []}))
    except OSError as exc:
        log.warning("Stand der geteilten Ordner nicht gesichert: %s", exc)
    return _helfer_starten(client, container, {"an": eintraege is not None, "plan": plan})


def wieder(client, container) -> str:
    """Nach einem Neustart des Containers: der zuletzt verlangte Stand."""
    try:
        stand = json.loads(_ablage(container.id).read_text())
    except (OSError, ValueError):
        return "nichts-gespeichert"
    return abgleichen(client, container, stand["eintraege"] if stand.get("an") else None)


def vergessen(cid: str) -> None:
    _ablage(cid).unlink(missing_ok=True)


def _helfer_starten(client, container, auftrag: dict[str, Any]) -> str:
    try:
        container.reload()
        pid = int((container.attrs.get("State") or {}).get("Pid") or 0)
        if container.status not in ("running", "paused") or pid <= 0:
            return "laeuft-nicht"
        bild = client.containers.get(os.environ.get("HOSTNAME", "ota-agent")).image.id
        aus = client.containers.run(
            bild, entrypoint=["python3", "-m", "otaagent.freigaben"],
            command=[str(pid), json.dumps(auftrag)],
            privileged=True, pid_mode="host", network_mode="none", user="0",
            remove=True, stdout=True, stderr=True, labels={"ota.helfer": "freigaben"},
        )
        text = " ".join((aus or b"").decode("utf-8", "replace").split())
        log.info("Geteilte Ordner in %s: %s", container.name, text or "unverändert")
        return text
    except Exception as exc:  # noqa: BLE001 — ein Ordner ist kein Grund, einen Start abzubrechen
        log.warning("Geteilte Ordner nicht abgeglichen in %s: %s", container.name, exc)
        return f"fehler: {exc}"


# ------------------------------------------------ der Helfer (eigener Prozess)

_SYS_OPEN_TREE, _SYS_MOVE_MOUNT, _SYS_MOUNT_SETATTR = 428, 429, 442   # x86_64 und aarch64 gleich
_OPEN_TREE_CLONE, _OPEN_TREE_CLOEXEC = 1, 0o2000000
_MOVE_MOUNT_F_EMPTY_PATH = 0x4
_AT_FDCWD, _AT_EMPTY_PATH, _AT_RECURSIVE = -100, 0x1000, 0x8000
_MOUNT_ATTR_RDONLY, _MOUNT_ATTR_IDMAP = 0x1, 0x100000
_MNT_DETACH = 2
_CLONE_NEWNS = 0x00020000


def _vorhanden(pid: int) -> dict[str, tuple[str, bool]]:
    """Was unter /mnt/shares eingehängt ist: Ziel → (Wurzel, nur lesbar)."""
    raus: dict[str, tuple[str, bool]] = {}
    with open(f"/proc/{pid}/mountinfo", encoding="utf-8", errors="replace") as f:
        for zeile in f:
            felder = zeile.split(" - ", 1)[0].split()
            if len(felder) > 5 and felder[4].startswith(MOUNT + "/"):
                ziel = felder[4].replace("\\040", " ")
                raus[ziel] = (felder[3], "ro" in felder[5].split(","))
    return raus


def _helfer(pid: int, auftrag: dict[str, Any]) -> int:
    libc = ctypes.CDLL(None, use_errno=True)

    def pruefe(r: int, was: str) -> int:
        if r < 0:
            e = ctypes.get_errno()
            raise OSError(e, f"{was}: {os.strerror(e)}")
        return r

    soll = {p["ziel"]: p for p in auftrag["plan"]}
    ist = _vorhanden(pid)
    weg = [z for z, (wurzel_, ro) in ist.items()
           if z not in soll or not wurzel_.endswith("/" + soll[z]["id"]) or ro != soll[z]["nur_lesen"]]
    neu = [p for z, p in soll.items() if z not in ist or z in weg]
    eigener_ns = os.stat(f"/proc/{pid}/ns/user").st_ino != os.stat("/proc/1/ns/user").st_ino

    wirt = os.open("/proc/1/ns/mnt", os.O_RDONLY)
    ziel_ns = os.open(f"/proc/{pid}/ns/mnt", os.O_RDONLY)
    pruefe(libc.setns(wirt, _CLONE_NEWNS), "setns Wirt")
    baeume: list[tuple[dict[str, Any], int]] = []
    for p in neu:
        try:
            fd = pruefe(libc.syscall(_SYS_OPEN_TREE, _AT_FDCWD, p["quelle"].encode(),
                                     _OPEN_TREE_CLONE | _OPEN_TREE_CLOEXEC), "open_tree")
            attr, userns = 0, 0
            if p["nur_lesen"]:
                attr |= _MOUNT_ATTR_RDONLY
            if eigener_ns:  # Sysbox: Kennungen wie im Container
                attr |= _MOUNT_ATTR_IDMAP
                userns = os.open(f"/proc/{pid}/ns/user", os.O_RDONLY)
            if attr:
                daten = ctypes.create_string_buffer(struct.pack("QQQQ", attr, 0, 0, userns))
                pruefe(libc.syscall(_SYS_MOUNT_SETATTR, fd, b"", _AT_EMPTY_PATH | _AT_RECURSIVE,
                                    daten, 32), "mount_setattr")
            baeume.append((p, fd))
        except OSError as exc:
            print("fehler", p["ziel"], exc)
    pruefe(libc.setns(ziel_ns, _CLONE_NEWNS), "setns Container")

    fehler = 0
    for z in weg:
        try:
            pruefe(libc.umount2(z.encode(), _MNT_DETACH), "umount")
            os.rmdir(z)
            print("aus", z)
        except OSError as exc:
            fehler += 1
            print("fehler", z, exc)
    if auftrag.get("an"):
        os.makedirs(MOUNT, mode=0o755, exist_ok=True)
    for p, fd in baeume:
        try:
            os.makedirs(p["ziel"], mode=0o755, exist_ok=True)
            pruefe(libc.syscall(_SYS_MOVE_MOUNT, fd, b"", _AT_FDCWD, p["ziel"].encode(),
                                _MOVE_MOUNT_F_EMPTY_PATH), "move_mount")
            print("ein", p["ziel"], "nur-lesen" if p["nur_lesen"] else "")
        except OSError as exc:
            fehler += 1
            print("fehler", p["ziel"], exc)
    # Leere Ordner der Besitzer, und ohne Freigaben auch /mnt/shares selbst.
    if os.path.isdir(MOUNT):
        for name in os.listdir(MOUNT):
            try:
                os.rmdir(os.path.join(MOUNT, name))
            except OSError:
                pass
        if not auftrag.get("an"):
            try:
                os.rmdir(MOUNT)
            except OSError:
                pass
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(_helfer(int(sys.argv[1]), json.loads(sys.argv[2])))
