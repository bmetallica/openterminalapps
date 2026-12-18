"""Schmaler Client zum Agent. Die API fasst Docker nie direkt an."""

from __future__ import annotations

import urllib.parse
from typing import Any

import httpx
from fastapi import HTTPException, status

from .config import settings


def _headers() -> dict[str, str]:
    return {"X-Agent-Token": settings().agent_token}


def _call(method: str, path: str, **kw: Any) -> Any:
    url = f"{settings().agent_url.rstrip('/')}{path}"
    # Grosszuegig, weil hier auch Dateien durchgehen: Ein Gigabyte in die
    # gemeinsame Ablage braucht laenger als eine Minute.
    timeout = kw.pop("timeout", None) or (300.0 if "files" in kw else 60.0)
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.request(method, url, headers=_headers(), **kw)
    except httpx.TimeoutException as exc:
        # Der Agent läuft, aber die Antwort kam nicht rechtzeitig — fast immer
        # ein überlastetes Docker. „Nicht erreichbar“ schickte die Leute auf
        # die Suche nach einem Agent, der lief (2026-11-05).
        raise HTTPException(
            status.HTTP_504_GATEWAY_TIMEOUT,
            "Der Container-Dienst antwortet nicht rechtzeitig — Docker ist gerade überlastet. "
            "Bitte gleich noch einmal versuchen.",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Der Container-Dienst ist nicht erreichbar. Läuft ota-agent?",
        ) from exc

    if resp.status_code >= 400:
        detail = "Unbekannter Fehler im Container-Dienst"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            detail = resp.text[:300] or detail
        raise HTTPException(resp.status_code, detail)
    return resp.json()


def host_info() -> dict[str, Any]:
    return _call("GET", "/host")


# `app` waehlt den Teilbaum einer einzelnen Anwendung. Leer heisst: das
# Skeleton des Workspace selbst.

def skeleton_list(slug: str, path: str = "", app: str = "") -> dict[str, Any]:
    from urllib.parse import quote
    return _call("GET", f"/skeleton/{slug}?pfad={quote(path)}&app_slug={quote(app)}")


def skeleton_upload(slug: str, path: str, name: str, data: bytes,
                    app: str = "") -> dict[str, Any]:
    return _call("POST", f"/skeleton/{slug}/upload",
                 data={"pfad": path, "app_slug": app},
                 files={"files": (name, data)})


def skeleton_mkdir(slug: str, path: str, name: str, app: str = "") -> dict[str, Any]:
    return _call("POST", f"/skeleton/{slug}/dir",
                 json={"pfad": path, "name": name, "app_slug": app})


def skeleton_copy(von: str, nach: str) -> dict[str, Any]:
    return _call("POST", f"/skeleton/{von}/kopie", json={"nach": nach})


def skeleton_remove(slug: str, path: str, app: str = "") -> dict[str, Any]:
    from urllib.parse import quote
    return _call("DELETE", f"/skeleton/{slug}?pfad={quote(path)}&app_slug={quote(app)}")


def freeze_preview(container_id: str) -> dict[str, Any]:
    return _call("GET", f"/freeze/{container_id}/preview")


def freeze_commit(body: dict[str, Any]) -> dict[str, Any]:
    # Ein Container mit fuenf Gigabyte braucht fuer `docker commit` und das
    # anschliessende Ablegen in der Registry Minuten, nicht Sekunden.
    return _call("POST", "/freeze", json=body, timeout=1800.0)


def profile_usage(username: str, fresh: bool = False) -> dict[str, Any]:
    suffix = "?fresh=true" if fresh else ""
    return _call("GET", f"/profiles/{username}/usage{suffix}")


def kerne_raeumen() -> dict[str, Any]:
    # Geht durch alle Zuhause; auf einer grossen Anlage dauert das.
    return _call("POST", "/profiles/kerne-raeumen", timeout=900.0)


def konto_daten_entfernen(kennung: str, name: str, sofort: bool) -> dict[str, Any]:
    return _call("POST", f"/konten/{kennung}/daten-entfernen",
                 json={"name": name, "sofort": sofort})


def konten_papierkorb_leeren(tage: int) -> dict[str, Any]:
    # Ein grosses Zuhause zu loeschen dauert; mehrere am selben Tag laenger.
    return _call("POST", "/konten/papierkorb-leeren", params={"tage": tage}, timeout=1800.0)


def konten_papierkorb() -> list[dict[str, Any]]:
    return _call("GET", "/konten/papierkorb")


def list_images() -> list[dict[str, Any]]:
    return _call("GET", "/images")


def image_applications(ref: str) -> list[dict[str, Any]]:
    return _call("GET", "/images/applications", params={"ref": ref})


def image_packages(ref: str, names: list[str]) -> list[dict[str, Any]]:
    return _call("GET", "/images/packages",
                 params={"ref": ref, "names": ",".join(names)})


def start_container(payload: dict[str, Any]) -> dict[str, Any]:
    # Mehr als die üblichen 60 s: Auf einem Wirt mit langsamer Platte braucht
    # ein neuer Container samt Netz und Regeln schon mal länger. Wer hier
    # aufgibt, lässt einen halb gestarteten Arbeitsplatz zurück.
    return _call("POST", "/containers", json=payload, timeout=300.0)


def firewall_global(payload: dict[str, Any]) -> dict[str, Any]:
    """Globale Freigaben und Portweiterleitungen — der ganze Satz."""
    return _call("PUT", "/firewall/global", json=payload)


def ki_konfig(payload: dict[str, Any]) -> dict[str, Any]:
    """Die Konfiguration des KI-Durchgangs (ota-ki)."""
    return _call("PUT", "/ki/konfig", json=payload)


def ki_spool() -> dict[str, Any]:
    """Abgeschlossene Spool-Dateien des Durchgangs — die gezählten Anfragen."""
    return _call("GET", "/ki/spool")


def ki_spool_loeschen(name: str) -> dict[str, Any]:
    return _call("DELETE", f"/ki/spool/{name}")


def ki_status() -> dict[str, Any]:
    return _call("GET", "/ki/status", timeout=15.0)


def firewall_grundregeln() -> dict[str, Any]:
    """Was jede Sitzung erreichen darf, damit OTA funktioniert."""
    return _call("GET", "/firewall/grundregeln")


def firewall_uebersicht() -> dict[str, Any]:
    """Welche Sitzung unter welcher Adresse laeuft, samt Zaehlern."""
    return _call("GET", "/firewall/uebersicht")


def container_status(cid: str) -> dict[str, Any]:
    return _call("GET", f"/containers/{cid}")


def container_action(cid: str, action: str) -> dict[str, Any]:
    return _call("POST", f"/containers/{cid}/action/{action}")


def remove_container(cid: str, daten: bool = False) -> dict[str, Any]:
    """Container entfernen; mit `daten` auch das Docker-Volume eines
    Root-Arbeitsplatzes (Kapitel 25)."""
    suffix = "?daten=true" if daten else ""
    return _call("DELETE", f"/containers/{cid}{suffix}")


def ressourcen(cid: str, cores: float, memory_bytes: int) -> dict[str, Any]:
    """CPU und RAM eines vorhandenen Containers aendern. `status` ist
    `gesetzt` oder `spaeter` (weniger RAM, als er gerade belegt)."""
    return _call("POST", f"/containers/{cid}/ressourcen",
                 json={"cores": cores, "memory_bytes": memory_bytes})


def fortsetzen(cid: str, repo: dict[str, Any] | None = None,
               git: dict[str, Any] | None = None,
               ide_ai: dict[str, Any] | None = None,
               opencode: dict[str, Any] | None = None,
               once_scripts: list[dict[str, str]] | None = None,
               freigaben: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Einen angehaltenen Root-Arbeitsplatz wieder starten. `freigaben`: die
    geteilten Ordner, None = abgeschaltet."""
    return _call("POST", f"/containers/{cid}/fortsetzen",
                 json={"repo": repo or {}, "git": git or {}, "ide_ai": ide_ai or {},
                       "opencode": opencode or {}, "once_scripts": once_scripts or [],
                       "freigaben": freigaben, "freigaben_an": freigaben is not None},
                 timeout=600.0)


def ide_ai_neu(cid: str, ide_ai: dict[str, Any]) -> dict[str, Any]:
    """IDE-AI im laufenden Arbeitsplatz neu einrichten — wartet auf die Pakete."""
    return _call("POST", f"/containers/{cid}/ide-ai/neu", json={"ide_ai": ide_ai},
                 timeout=600.0)


def backup_erweiterung(slug: str, strom) -> dict[str, Any]:
    """Eine Sicherung als Strom an den Agent, der sie ablegt."""
    return _call("PUT", f"/backups/erweiterung/{slug}", content=strom, timeout=1800.0)


def erweiterungen_routen(routen: list[dict[str, Any]]) -> dict[str, Any]:
    """Die Wege zu den Erweiterungen in Traefik (erweiterungen.routen)."""
    return _call("PUT", "/erweiterungen/routen", json={"routen": routen})


# --- OTA-Git (git.py) -----------------------------------------------------

def git_status() -> dict[str, Any]:
    return _call("GET", "/git")


def git_an(payload: dict[str, Any]) -> dict[str, Any]:
    # Das erste Mal holt der Agent das Image und wartet, bis Forgejo gesund ist.
    return _call("POST", "/git/an", json=payload, timeout=600.0)


def git_aus() -> dict[str, Any]:
    return _call("POST", "/git/aus", timeout=60.0)


def git_einrichten(oauth: dict[str, str]) -> dict[str, Any]:
    return _call("POST", "/git/einrichten", json={"oauth": oauth}, timeout=120.0)


def konto_verzeichnis(kennung: str) -> dict[str, Any]:
    return _call("GET", f"/konten/{kennung}/verzeichnis", timeout=600.0)


def git_geheimnisse(an: bool, modus: str, uebergehen: bool) -> dict[str, Any]:
    return _call("POST", "/git/geheimnisse", timeout=60.0,
                 json={"an": an, "modus": modus, "uebergehen": uebergehen})


def platz(cid: str, schnell: bool = False) -> dict[str, Any]:
    """Was ein Root-Arbeitsplatz belegt (Schicht + Docker-Daten), in Bytes.
    `schnell`: der letzte Messwert, neu gemessen wird im Hintergrund."""
    return _call("GET", f"/containers/{cid}/platz",
                 params={"schnell": "true"} if schnell else None, timeout=60.0)


def fortschritt(sid: str) -> dict[str, Any]:
    """Der laufende Schritt eines Starts im Agent."""
    return _call("GET", f"/fortschritt/{sid}", timeout=5.0)


def auslastung() -> dict[str, Any]:
    """Live-Werte aller laufenden Arbeitsplaetze und des Wirts."""
    return _call("GET", "/auslastung", timeout=20.0)


def terminal_url(cid: str) -> tuple[str, dict[str, str]]:
    """Adresse und Kopfzeilen fuer das Webterminal im Agent."""
    basis = settings().agent_url.rstrip("/")
    ws = "ws" + basis[len("http"):] if basis.startswith("http") else basis
    return f"{ws}/containers/{cid}/terminal", _headers()


def software() -> list[dict[str, Any]]:
    # Liest jeden laufenden Arbeitsplatz; bei vielen dauert das.
    return _call("GET", "/software", timeout=600.0)


def orphans() -> list[dict[str, Any]]:
    return _call("GET", "/orphans")


def start_app(cid: str, payload: dict[str, Any]) -> dict[str, Any]:
    return _call("POST", f"/containers/{cid}/apps", json=payload)


def image_engine(ref: str) -> str:
    """Welche Streaming-Maschine das Image mitbringt — leer, wenn unbekannt."""
    try:
        return _call("GET", f"/images/engine?ref={urllib.parse.quote(ref)}").get("engine", "")
    except HTTPException:
        # Der Agent ist nicht erreichbar. Dann entscheidet die Vorgabe; eine
        # Vorlage anzulegen soll daran nicht scheitern.
        return ""


def list_displays(cid: str) -> list[int]:
    return _call("GET", f"/containers/{cid}/apps")


def stop_app(cid: str, display: int, engine: str = "kasmvnc") -> dict[str, Any]:
    return _call("DELETE", f"/containers/{cid}/apps/{display}?engine={engine}")


def clipboard_bridge(cid: str, enabled: bool, interval: float = 0.5) -> dict[str, Any]:
    return _call("POST", f"/containers/{cid}/clipboard-bridge",
                 json={"enabled": enabled, "interval": interval})


def start_build(payload: dict[str, Any]) -> dict[str, Any]:
    return _call("POST", "/builds", json=payload)


def build_status(build_id: str) -> dict[str, Any]:
    return _call("GET", f"/builds/{build_id}")


def remove_image(ref: str) -> dict[str, Any]:
    return _call("DELETE", f"/images/{ref}")


def registry_fetch(url: str, schema_version: str = "1.1") -> dict[str, Any]:
    return _call("POST", "/registry/fetch",
                 json={"url": url, "schema_version": schema_version})


def registry_icon(url: str, base: str) -> tuple[bytes, str]:
    """Das Symbol und sein Typ. Kein JSON, deshalb der eigene Weg."""
    import httpx

    endpoint = f"{settings().agent_url.rstrip('/')}/registry/icon"
    with httpx.Client(timeout=30.0) as client:
        resp = client.get(endpoint, headers=_headers(),
                          params={"url": url, "base": base})
    if resp.status_code >= 400:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Symbol nicht verfügbar")
    return resp.content, resp.headers.get("content-type", "image/png")


# --- Gemeinsame Ablage ---------------------------------------------------

def shared_list(path: str = "") -> dict[str, Any]:
    return _call("GET", "/shared", params={"path": path})


def shared_upload(path: str, name: str, data: bytes) -> dict[str, Any]:
    return _call("POST", "/shared/upload", data={"path": path},
                 files={"file": (name, data)})


def shared_mkdir(path: str, name: str) -> dict[str, Any]:
    return _call("POST", "/shared/dir", json={"path": path, "name": name})


def shared_remove(path: str) -> dict[str, Any]:
    return _call("DELETE", "/shared", params={"path": path})


def shared_read(path: str) -> tuple[bytes, str]:
    """Der Inhalt einer Datei und ihr Name.

    Anders als die uebrigen Aufrufe kommt hier kein JSON zurueck, sondern die
    Datei selbst — deshalb der eigene Weg an `_call` vorbei.
    """
    import httpx

    url = f"{settings().agent_url.rstrip('/')}/shared/file"
    with httpx.Client(timeout=300.0) as client:
        resp = client.get(url, headers=_headers(), params={"path": path})
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, "Die Datei liess sich nicht lesen.")
    name = path.rsplit("/", 1)[-1] or "datei"
    return resp.content, name


# --- Eigene Ablage je Nutzer ---------------------------------------------

def user_list(username: str, path: str = "") -> dict[str, Any]:
    return _call("GET", f"/userfiles/{username}", params={"path": path})


def user_upload(username: str, path: str, name: str, data: bytes) -> dict[str, Any]:
    return _call("POST", f"/userfiles/{username}/upload", data={"path": path},
                 files={"file": (name, data)})


def user_mkdir(username: str, path: str, name: str) -> dict[str, Any]:
    return _call("POST", f"/userfiles/{username}/dir",
                 json={"path": path, "name": name})


def user_remove(username: str, path: str) -> dict[str, Any]:
    return _call("DELETE", f"/userfiles/{username}", params={"path": path})


def user_read(username: str, path: str) -> tuple[bytes, str]:
    """Der Inhalt einer Datei und ihr Name. Kein JSON, deshalb der eigene Weg."""
    import httpx

    url = f"{settings().agent_url.rstrip('/')}/userfiles/{username}/file"
    with httpx.Client(timeout=300.0) as client:
        resp = client.get(url, headers=_headers(), params={"path": path})
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, "Die Datei liess sich nicht lesen.")
    name = path.rsplit("/", 1)[-1] or "datei"
    return resp.content, name


# --- Gruppenlaufwerke ----------------------------------------------------
#
# Wer in eine Gruppe gehoert, entscheidet die API (routers/groupfiles.py).
# Hier steht nur der Weg zum Agent.

def group_list(group_id: str, path: str = "") -> dict[str, Any]:
    return _call("GET", f"/groupfiles/{group_id}", params={"path": path})


def group_upload(group_id: str, path: str, name: str, data: bytes) -> dict[str, Any]:
    return _call("POST", f"/groupfiles/{group_id}/upload", data={"path": path},
                 files={"file": (name, data)})


def group_mkdir(group_id: str, path: str, name: str) -> dict[str, Any]:
    return _call("POST", f"/groupfiles/{group_id}/dir",
                 json={"path": path, "name": name})


def group_remove(group_id: str, path: str) -> dict[str, Any]:
    return _call("DELETE", f"/groupfiles/{group_id}", params={"path": path})


def group_read(group_id: str, path: str) -> tuple[bytes, str]:
    """Der Inhalt einer Datei und ihr Name. Kein JSON, deshalb der eigene Weg."""
    import httpx

    url = f"{settings().agent_url.rstrip('/')}/groupfiles/{group_id}/file"
    with httpx.Client(timeout=300.0) as client:
        resp = client.get(url, headers=_headers(), params={"path": path})
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, "Die Datei liess sich nicht lesen.")
    name = path.rsplit("/", 1)[-1] or "datei"
    return resp.content, name


def pull_image(ref: str) -> dict[str, Any]:
    return _call("POST", "/images/pull", json={"ref": ref})


def pull_status(job_id: str) -> dict[str, Any]:
    return _call("GET", f"/images/pull/{job_id}")


def image_exists(ref: str) -> dict[str, Any]:
    return _call("GET", f"/images/exists/{ref}")


def image_selkies(ref: str) -> dict[str, Any]:
    """Welches Selkies im Image steckt (Kapitel 20). Startet beim ersten Mal
    einen Wegwerf-Container, deshalb mit Zeit."""
    return _call("GET", "/images/selkies", params={"ref": ref}, timeout=120.0)


# --- Sicherung ---------------------------------------------------------

def backup_root() -> dict[str, Any]:
    return _call("GET", "/backups/root")


def backup_files() -> list[dict[str, Any]]:
    return _call("GET", "/backups/files")


def backup_profile(username: str, scope: str = "user") -> dict[str, Any]:
    return _call("POST", "/backups/profile",
                 json={"username": username, "scope": scope})


def restore_profile(username: str, archive: str, scope: str = "user") -> dict[str, Any]:
    return _call("POST", "/backups/profile/restore",
                 json={"username": username, "archive": archive, "scope": scope})


def backup_container(container_id: str, username: str, template_slug: str) -> dict[str, Any]:
    return _call("POST", "/backups/container",
                 json={"container_id": container_id, "username": username,
                       "template_slug": template_slug})


def restore_container(container_id: str, archive: str) -> dict[str, Any]:
    return _call("POST", "/backups/container/restore",
                 json={"container_id": container_id, "archive": archive})


def delete_backup_file(path: str) -> dict[str, Any]:
    return _call("DELETE", "/backups/file", params={"path": path})


def backup_git(db_container: str, db_user: str) -> dict[str, Any]:
    return _call("POST", "/backups/git", json={"db_container": db_container,
                                               "db_user": db_user, "db_name": "forgejo"},
                 timeout=1800.0)


def backup_database(db_container: str, db_user: str, db_name: str) -> dict[str, Any]:
    return _call("POST", "/backups/database",
                 json={"db_container": db_container, "db_user": db_user,
                       "db_name": db_name})


# --- Geteilte Ordner -------------------------------------------------------
#
# Wer welchen Ordner sehen darf, entscheidet die API (routers/freigaben.py).

def freigabe_list(besitzer: str, kennung: str, path: str = "") -> dict[str, Any]:
    return _call("GET", f"/freigaben/{besitzer}/{kennung}", params={"path": path})


def freigabe_upload(besitzer: str, kennung: str, path: str, name: str, data: bytes) -> dict[str, Any]:
    return _call("POST", f"/freigaben/{besitzer}/{kennung}/upload", data={"path": path},
                 files={"file": (name, data)})


def freigabe_mkdir(besitzer: str, kennung: str, path: str, name: str) -> dict[str, Any]:
    return _call("POST", f"/freigaben/{besitzer}/{kennung}/dir", json={"path": path, "name": name})


def freigabe_remove(besitzer: str, kennung: str, path: str) -> dict[str, Any]:
    return _call("DELETE", f"/freigaben/{besitzer}/{kennung}", params={"path": path})


def freigabe_read(besitzer: str, kennung: str, path: str) -> tuple[bytes, str]:
    import httpx

    url = f"{settings().agent_url.rstrip('/')}/freigaben/{besitzer}/{kennung}/file"
    with httpx.Client(timeout=300.0) as client:
        resp = client.get(url, headers=_headers(), params={"path": path})
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, "Die Datei liess sich nicht lesen.")
    return resp.content, path.rsplit("/", 1)[-1] or "datei"


def freigabe_loeschen(besitzer: str, kennung: str) -> dict[str, Any]:
    return _call("DELETE", f"/freigaben/{besitzer}/{kennung}/ordner", timeout=600.0)


def freigaben_groessen() -> dict[str, int]:
    return _call("GET", "/freigaben/groessen", timeout=900.0)


def freigaben_abgleich(cid: str, eintraege: list[dict[str, Any]]) -> dict[str, Any]:
    return _call("POST", f"/containers/{cid}/freigaben", json={"eintraege": eintraege})
