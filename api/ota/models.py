"""Datenmodell nach plan.md §5 und §9.7.

Abweichung, bewusst: Rechte einer Gruppe liegen als JSON-Liste in
``Group.permissions`` statt in einer eigenen Tabelle mit Join. Bei der
Groessenordnung dieser Installation ist das funktional gleichwertig und
spart zwei Tabellen; die Schluessel sind in ``PERMISSIONS`` festgelegt.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy import false as sa_false
from sqlalchemy import true as sa_true
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Bekannte Rechte. "admin" schliesst alle anderen ein.
PERMISSIONS = (
    "admin",
    "templates.manage",
    "images.manage",
    "users.manage",
    "groups.manage",
    "sessions.view_all",
    "settings.manage",
    "audit.view",
    "registries.manage",
    # Externe Anwendungen anlegen heisst: einen OIDC-Client in Keycloak
    # erzeugen und bestimmen, wohin dessen Token fliessen. Das ist
    # kategorisch etwas anderes als einen Arbeitsplatz zusammenzustellen —
    # das eine bleibt auf dem Rechner, das andere leitet Identitaeten nach
    # draussen (auth-roadmap.md §5d). Deshalb ein eigenes Recht.
    "anwendungen.verwalten",
    # Root-Arbeitsplaetze nutzen: root und Docker im Container, angehalten
    # statt geloescht. Eigenes Recht und nicht an "admin" gebunden — es ist
    # ein Werkzeug fuer Entwickler, kein Verwaltungsrecht (Uoktober.md §8).
    "arbeitsplatz.root",
    # Per Webterminal als root in laufende Arbeitsplaetze. Maechtiger als das
    # Aufschalten auf den Bildschirm: Wer es hat, liest jede Datei im Zuhause
    # eines Nutzers. Jede Eingabe wird protokolliert (TerminalEintrag).
    "arbeitsplatz.terminal",
    # Datenschutzbeauftragte: Lagebild, Prüfprotokoll, Auskunft nach Art. 15,
    # Datenschutzhinweis (datenschutz.py). Nur lesend, keine Verwaltung.
    "datenschutz.pruefen",
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255))

    password_hash: Mapped[str | None] = mapped_column(Text)
    auth_provider: Mapped[str] = mapped_column(String(32), default="local")
    external_id: Mapped[str | None] = mapped_column(String(255))

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)

    totp_secret: Mapped[str | None] = mapped_column(String(64))
    # Rueckfallcodes fuer den zweiten Faktor, **gehasht** wie Passwoerter.
    # Wer sein Telefon verliert, kaeme sonst nicht mehr herein — und ein
    # Administrator, der den zweiten Faktor einfach abschalten kann, waere
    # genau die Hintertuer, die er verhindern soll.
    totp_recovery: Mapped[list] = mapped_column(JSONB, default=list)

    locale: Mapped[str] = mapped_column(String(8), default="de")
    # Hat der Mensch die Sprache selbst gewählt? Sonst gilt die
    # Standardsprache der Anlage (Einstellungen → Sprache) und `locale` ist
    # nur die Vorgabe der Spalte. Erst seit dem 2026-10-22 unterschieden.
    locale_gewaehlt: Mapped[bool] = mapped_column(Boolean, default=False,
                                                  server_default="false")
    theme: Mapped[str] = mapped_column(String(16), default="dark")

    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Zu welchem Absender die beiden Zeilen darueber gehoeren.
    #
    # Ohne diese Spalte galt die Sperre fuer das **Konto**, gleich von wo die
    # Fehlversuche kamen — und war damit eine Waffe: Wer den Namen kennt,
    # sperrt einen Kollegen aus, und beim Notzugang ausgerechnet den Weg
    # herein, den man braucht, wenn die zentrale Anmeldung ausfaellt. Jetzt
    # gilt sie je (Konto, Absender): Wer zusperrt, sperrt sich selbst aus.
    failed_from: Mapped[str | None] = mapped_column(String(64))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    # Erzwingt Abmeldung aller Sitzungen, wenn hochgezaehlt.
    token_epoch: Mapped[int] = mapped_column(Integer, default=0)

    groups: Mapped[list[Group]] = relationship(
        secondary="group_members", back_populates="members", lazy="selectin"
    )

    @property
    def permissions(self) -> set[str]:
        out: set[str] = set()
        for g in self.groups:
            out.update(g.permissions or [])
        return out

    @property
    def is_admin(self) -> bool:
        return "admin" in self.permissions


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    # Kleinere Zahl gewinnt bei widersprechenden Abweichungen.
    priority: Mapped[int] = mapped_column(Integer, default=100)
    permissions: Mapped[list] = mapped_column(JSONB, default=list)
    # Verlangt diese Gruppe einen zweiten Faktor? Durchgesetzt wird das beim
    # Start einer Session, nicht bei der Anmeldung: Wer sich nicht anmelden
    # kann, kann auch keinen zweiten Faktor einrichten.
    require_totp: Mapped[bool] = mapped_column(Boolean, default=False)
    # Bekommt diese Gruppe ein Gruppenlaufwerk? Nur wirksam, solange die
    # Gruppenlaufwerke für die Anlage an sind (settings_store.GRUPPENLAUFWERKE).
    laufwerk: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    members: Mapped[list[User]] = relationship(
        secondary="group_members", back_populates="groups", lazy="selectin"
    )



class GroupMember(Base):
    __tablename__ = "group_members"
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Woher die Mitgliedschaft kommt — beides kann zugleich gelten. Eine Zeile
    # gibt es, solange eins davon stimmt. Der Abgleich fasst nur
    # `aus_verzeichnis` an, die Verwaltung nur `von_hand`: So nimmt das
    # Verzeichnis niemandem eine Gruppe, die ihm jemand ausdruecklich gegeben
    # hat (Betreiber, 2026-10-19), und umgekehrt.
    #
    # `server_default`, weil die Beziehungen `User.groups` und `Group.members`
    # Zeilen ohne diese Spalten schreiben — und das ist immer „von Hand".
    von_hand: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    aus_verzeichnis: Mapped[bool] = mapped_column(Boolean, default=False,
                                                  server_default=sa_false())


class GroupDirectoryLink(Base):
    """Eine OTA-Gruppe bezieht Mitglieder aus einer Verzeichnisgruppe.

    `ldap_gruppe` ist der Name der Gruppe im Verzeichnis (ihr `cn`), so wie
    Keycloak sie als Rolle des Clients `ota-verzeichnis` fuehrt. Eine OTA-Gruppe
    kann mehrere haben, eine Verzeichnisgruppe mehrere OTA-Gruppen fuettern.
    """

    __tablename__ = "group_directory_links"
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    ldap_gruppe: Mapped[str] = mapped_column(String(255), primary_key=True)


class Template(Base):
    __tablename__ = "templates"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    friendly_name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    icon: Mapped[str] = mapped_column(String(16), default="▣")
    categories: Mapped[list] = mapped_column(JSONB, default=list)

    # "workspace" = ein Linux je Nutzer mit mehreren Apps (Kern).
    # "single_app" = eine Anwendung als Wegwerf-Container (Feature).
    mode: Mapped[str] = mapped_column(String(16), default="workspace")

    image_ref: Mapped[str] = mapped_column(String(512))
    cores: Mapped[float] = mapped_column(Float, default=2.0)
    memory_bytes: Mapped[int] = mapped_column(BigInteger, default=2 * 1024**3)
    x_res: Mapped[int] = mapped_column(Integer, default=1280)
    y_res: Mapped[int] = mapped_column(Integer, default=720)

    env: Mapped[dict] = mapped_column(JSONB, default=dict)
    rights: Mapped[dict] = mapped_column(JSONB, default=dict)

    # Laeuft bei jedem Sessionstart als Nutzer im Container, bevor die Session
    # als bereit gilt. Gedacht fuer alles, was ins Home gehoert, aber nicht ins
    # Image: Firmenzertifikate nachziehen, Einstellungen setzen, ein Verzeichnis
    # anlegen. Nicht fuer Installationen — die gehoeren ins Golden Image (§8),
    # sonst wartet jeder Nutzer bei jedem Start darauf.
    start_script: Mapped[str] = mapped_column(Text, default="")
    # Welches Netzprofil gilt. Leer heisst: die Vorgabe der Anlage — heute
    # "internet" (kein LAN, keine Nachbarsitzung, kein Wirt).
    net_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("net_profiles.id", ondelete="SET NULL")
    )
    # `selectin`, weil das Profil bei **jedem** Sessionstart gebraucht wird:
    # Ohne das faellt fuer jede Vorlage eine eigene Abfrage an.
    net_profile: Mapped["NetProfile | None"] = relationship(lazy="selectin")
    # Pfade im Skeleton, die bei **jedem** Start ueberschreiben. Der Rest
    # kommt nur ins leere Zuhause. Die Ausnahme ist mit Bedacht die Ausnahme:
    # Ein Zuhause gehoert dem Menschen, der darin arbeitet.
    skeleton_enforce: Mapped[list] = mapped_column(JSONB, default=list)

    # Haengt die eigene Ablage des Nutzers beschreibbar in den Container?
    # Vorgabe an: Sie ist der uebliche Weg, Dateien hinein und heraus zu
    # bekommen. Abschaltbar bleibt sie fuer Arbeitsplaetze, aus denen bewusst
    # nichts herausgetragen werden soll.
    user_shelf: Mapped[bool] = mapped_column(Boolean, default=True,
                                             server_default="true")

    # Haengt die Laufwerke der Gruppen ein, in denen der Nutzer ist — unter
    # /mnt/gruppen/<name>, beschreibbar, ein Ordner je Gruppe.
    #
    # Vorgabe an, aus demselben Grund wie oben: Ein gemeinsames Laufwerk ist
    # der uebliche Weg, im Team an denselben Dateien zu arbeiten. Wer einen
    # Arbeitsplatz bewusst abgeschottet haben will, schaltet es hier ab.
    group_shelf: Mapped[bool] = mapped_column(Boolean, default=True,
                                              server_default="true")

    # Haengt die geteilten Ordner ein (routers/freigaben.py) — eigene und mit
    # dem Nutzer geteilte, unter /mnt/shares und als ~/shares. Vorgabe an,
    # aus demselben Grund wie die Gruppenlaufwerke.
    share_shelf: Mapped[bool] = mapped_column(Boolean, default=True,
                                              server_default="true")

    # OTA-Git im Arbeitsplatz vorkonfigurieren (git.py, Handbuch Kapitel 27):
    # Anmeldung ohne Passwort, Zertifikat und Name — nur für die Adresse von
    # OTA-Git, andere Git-Server bleiben unberührt. Wirkt nur, wenn Git
    # eingeschaltet ist und der Mensch in einer berechtigten Gruppe steht.
    git_vorkonfig: Mapped[bool] = mapped_column(Boolean, default=True,
                                                server_default="true")

    # Nur bei Persistenz „daten" (eigene Einstellungen, gemeinsame Daten):
    # welche Ordner aus dem gemeinsamen Zuhause des Nutzers in das eigene
    # Zuhause dieses Arbeitsplatzes gehaengt werden. Leer heisst: die Vorgabe
    # (`security.DATEN_ORDNER_VORGABE`).
    daten_ordner: Mapped[list] = mapped_column(JSONB, default=list,
                                               server_default="[]")

    # Welche Streaming-Maschine den Bildschirm überträgt.
    #
    # `kasmvnc` ist die Vorgabe und bleibt es: Sie trägt heute jeden
    # Arbeitsplatz. `selkies` ist der zweite Weg — H.264 über WebRTC statt
    # rechteckiger Bildausschnitte über RFB. Er steckt noch im Versuch und
    # bringt eine Einschränkung mit, die man kennen muss: **ein Bildschirm je
    # Sitzung**, keine Anwendung je Display.
    stream_engine: Mapped[str] = mapped_column(String(16), default="selkies",
                                               server_default="kasmvnc")

    persistence_scope: Mapped[str] = mapped_column(String(16), default="user")

    # Die Arbeitsplatzklasse (Handbuch Kapitel 25).
    #
    #   standard  wie bisher: gehaertet, beim Beenden geloescht
    #   root      unter Sysbox: root und Docker im Container, beim Beenden
    #             **angehalten** — was der Nutzer installiert, bleibt
    klasse: Mapped[str] = mapped_column(String(16), default="standard",
                                        server_default="standard")
    # Wie viel ein Root-Arbeitsplatz belegen darf: Schicht des Containers plus
    # Docker-Daten. Darueber startet er nicht mehr, bis aufgeraeumt oder neu
    # aufgesetzt ist. Je Vorlage, weil ein Arbeitsplatz fuer Datenbank-Images
    # etwas anderes braucht als einer fuer ein kleines Web-Projekt.
    platz_grenze_gb: Mapped[int] = mapped_column(Integer, default=50,
                                                 server_default="50")
    idle_minutes: Mapped[int] = mapped_column(Integer, default=60)
    idle_action: Mapped[str] = mapped_column(String(16), default="stop")
    session_time_limit: Mapped[int | None] = mapped_column(Integer)

    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False)

    # Herkunft, falls aus einer Registry importiert.
    source_registry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("registries.id", ondelete="SET NULL")
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    once_scripts: Mapped[list[OnceScript]] = relationship(
        cascade="all, delete-orphan", lazy="selectin",
        order_by="OnceScript.sort_order",
    )
    apps: Mapped[list[TemplateApp]] = relationship(
        back_populates="template", cascade="all, delete-orphan",
        lazy="selectin", order_by="TemplateApp.sort_order",
    )
    overrides: Mapped[list[TemplateOverride]] = relationship(
        back_populates="template", cascade="all, delete-orphan", lazy="selectin"
    )
    groups: Mapped[list[Group]] = relationship(secondary="group_templates", lazy="selectin")
    builds: Mapped[list[ImageBuild]] = relationship(
        back_populates="template", cascade="all, delete-orphan",
        lazy="selectin", order_by="ImageBuild.version.desc()",
    )


class OnceScript(Base):
    """Ein Skript, das je Nutzer **genau einmal** laeuft (plan.md §9.6).

    Der Fall, fuer den es das gibt: Ein neues Golden Image bringt eine
    Anwendung in einer neuen Fassung mit, und die braucht eine Aenderung im
    Zuhause — eine umgezogene Einstellungsdatei, ein neuer Pfad. Das Skeleton
    hilft nicht, denn das Zuhause ist laengst nicht mehr leer. Das Startskript
    hilft, aber es laeuft dann bei jedem Start wieder, obwohl die Sache nach
    dem ersten Mal erledigt ist.

    Gebucht wird je Nutzer und Skript (`OnceScriptRun`), nicht je Session:
    Wer drei Arbeitsplaetze derselben Vorlage nacheinander startet, bekommt es
    einmal. Ein neues Skript ist ein neuer Eintrag und laeuft wieder fuer alle
    — genau so ist es gemeint.
    """

    __tablename__ = "once_scripts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, default="")
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    runs: Mapped[list[OnceScriptRun]] = relationship(
        back_populates="script", cascade="all, delete-orphan", lazy="selectin"
    )


class OnceScriptRun(Base):
    """Dass ein Einmal-Skript fuer einen Nutzer gelaufen ist — und wie.

    Der Eintrag entsteht auch dann, wenn das Skript mit einem Fehler endet.
    Sonst liefe ein kaputtes Skript bei **jedem** Start jedes Nutzers erneut,
    und aus einem Fehler wuerde eine Dauerbelastung. Was misslungen ist, steht
    im Rueckgabewert und in der Ausgabe; die Verwaltung sieht es und kann es
    ausdruecklich noch einmal laufen lassen.

    Kein Eintrag entsteht, wenn der Lauf gar nicht zustande kam — dann war
    nicht das Skript das Problem, sondern der Weg dorthin, und der naechste
    Start versucht es wieder.
    """

    __tablename__ = "once_script_runs"
    __table_args__ = (UniqueConstraint("script_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    script_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("once_scripts.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    exit_code: Mapped[int] = mapped_column(Integer, default=0)
    output: Mapped[str] = mapped_column(Text, default="")

    script: Mapped[OnceScript] = relationship(back_populates="runs")
    user: Mapped[User] = relationship(lazy="selectin")


class TemplateApp(Base):
    """Eine im Arbeitsplatz installierte Anwendung (plan.md §9.5)."""

    __tablename__ = "template_apps"
    __table_args__ = (UniqueConstraint("template_id", "slug"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    icon: Mapped[str] = mapped_column(String(16), default="▢")
    # Das echte Symbol aus dem Paket, als Datenadresse (`data:image/png;…`).
    # Leer heisst: Das Image bringt keins mit, dann zeigt die Oberflaeche das
    # Zeichen oben.
    #
    # In der Datenbank und nicht als Datei: Es gehoert zu genau diesem
    # Katalogeintrag, wiegt nach dem Verkleinern (`ota/icons.py`) wenige
    # Kilobyte und wandert damit von selbst durch Sicherung und
    # Wiederherstellung. Eine Datei daneben waere ein zweiter Ort, der beim
    # Zurueckspielen fehlen kann.
    icon_data: Mapped[str | None] = mapped_column(Text)
    exec_cmd: Mapped[str] = mapped_column(String(512))
    exec_args: Mapped[str] = mapped_column(String(512), default="")
    # Nur informativ fuers UI: woher diese App ihre Erweiterungen bezieht.
    registry_hint: Mapped[str | None] = mapped_column(String(64))
    # Wenn gesetzt, ist die App gesperrt und der Text erklaert warum.
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    # Manche Anwendungen sind Einzelinstanzen: Ein zweiter Aufruf meldet sich
    # nur bei der laufenden Instanz und beendet sich, statt ein neues Fenster
    # zu oeffnen — VS Code, Chrome und Thunderbird verhalten sich so. Startet
    # das Image eine solche Anwendung bereits selbst, traegt sie hier ihr
    # Display ein und OTA startet sie nicht erneut, sondern zeigt sie nur an.
    fixed_display: Mapped[int | None] = mapped_column(Integer)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # Bevorzugte Aufloesung dieser Anwendung. NULL heisst: die des
    # Arbeitsplatzes. Gedacht fuer den Fall, dass eine Anwendung mehr Flaeche
    # braucht als die uebrigen — eine Entwicklungsumgebung neben einem
    # Terminal — oder weniger, weil sie sonst unnoetig Bandbreite kostet.
    x_res: Mapped[int | None] = mapped_column(Integer)
    y_res: Mapped[int | None] = mapped_column(Integer)
    # Sichtbarkeit je Gruppe. **Leer heisst: fuer alle**, die den Arbeitsplatz
    # ueberhaupt sehen — sonst wuerde das Einfuehren dieser Spalte jeden
    # bestehenden Katalog auf einen Schlag leerraeumen.
    #
    # Als Liste an der App und nicht als eigene Tabelle, weil `set_apps` den
    # ganzen Katalog ersetzt: Die Zeilen bekaemen bei jedem Speichern neue
    # Kennungen, und eine daran haengende Zuordnung waere jedes Mal weg.
    group_ids: Mapped[list] = mapped_column(JSONB, default=list)

    template: Mapped[Template] = relationship(back_populates="apps")


class WebApp(Base):
    """Eine fremde Web-Anwendung im Katalog (auth-roadmap.md, Etappe D).

    OTA betreibt sie nicht — es kennt sie nur, entscheidet, wer sie sieht, und
    hat in Keycloak den OIDC-Client dafuer angelegt. Was jemand *innerhalb*
    der Anwendung darf, entscheidet die Anwendung selbst; OTA baut ihr
    Rechtemodell nicht nach.
    """

    __tablename__ = "web_apps"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    icon: Mapped[str] = mapped_column(String(16), default="◇")
    # Wohin die Kachel fuehrt.
    url: Mapped[str] = mapped_column(String(512))
    # Wohin Keycloak den Code schickt. Der eigentlich heikle Wert.
    redirect_uri: Mapped[str] = mapped_column(String(512))
    # Der Client in Keycloak. Das Geheimnis steht **nicht** hier: Es wird beim
    # Anlegen einmal gezeigt und danach nur noch in Keycloak gehalten.
    client_id: Mapped[str] = mapped_column(String(128))
    # Von OTA selbst verwaltet, z. B. "git" für OTA-Git. Solche Einträge
    # ändert man dort, wo sie herkommen, nicht im Katalog.
    verwaltet: Mapped[str | None] = mapped_column(String(32))
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Darf jeder Angemeldete hinein? Sonst nur die zugewiesenen Gruppen — und
    # ohne Gruppe **niemand** (Betreiber, 2026-10-19). Bis dahin hiess „keine
    # Gruppe" „alle"; die Migration hat den Bestand auf `True` gesetzt.
    fuer_alle: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())

    groups: Mapped[list[Group]] = relationship(secondary="group_web_apps", lazy="selectin")


class GroupWebApp(Base):
    __tablename__ = "group_web_apps"
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    web_app_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("web_apps.id", ondelete="CASCADE"), primary_key=True
    )


class GroupTemplate(Base):
    __tablename__ = "group_templates"
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), primary_key=True
    )


class TemplateOverride(Base):
    """Abweichende Ressourcen je Gruppe oder je Nutzer (plan.md §5)."""

    __tablename__ = "template_overrides"
    __table_args__ = (UniqueConstraint("template_id", "scope", "target_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), index=True
    )
    scope: Mapped[str] = mapped_column(String(8))          # "group" | "user"
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    # NULL bedeutet "erben".
    cores: Mapped[float | None] = mapped_column(Float)
    memory_bytes: Mapped[int | None] = mapped_column(BigInteger)

    template: Mapped[Template] = relationship(back_populates="overrides")


class EigenerName(Base):
    """Wie ein Mensch einen Arbeitsplatz für sich nennt (Handbuch Kapitel 3).

    Gilt nur für ihn: Andere sehen weiter den Namen der Vorlage, und die
    Verwaltung zeigt beide nebeneinander. Ein leerer Name ist kein Eintrag —
    Zurücksetzen löscht die Zeile.
    """

    __tablename__ = "eigene_namen"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(80))


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), index=True
    )
    container_id: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), default="starting", index=True)

    # Aufgeloeste Werte, festgeschrieben beim Start (plan.md §5).
    cores: Mapped[float] = mapped_column(Float)
    memory_bytes: Mapped[int] = mapped_column(BigInteger)

    # Zugangsdaten fuer KasmVNC. Verlassen den Server nie — Traefik setzt den
    # Authorization-Header serverseitig.
    vnc_user: Mapped[str] = mapped_column(String(64), default="kasm_user")
    vnc_secret: Mapped[str] = mapped_column(String(64))

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)

    user: Mapped[User] = relationship(lazy="selectin")
    template: Mapped[Template] = relationship(lazy="selectin")
    streams: Mapped[list[AppStream]] = relationship(
        back_populates="session", cascade="all, delete-orphan", lazy="selectin"
    )


class TerminalEintrag(Base):
    """Was ein Administrator im Webterminal eines Arbeitsplatzes getan hat.

    Je Zeile ein Ereignis: Terminal geoeffnet, eine Eingabezeile, geschlossen.
    **Nur Eingaben, keine Ausgaben** (Betreiber, 2026-10-06): Die Ausgabe
    enthielte jede gelesene Datei des Nutzers und wuechse ohne Mass.

    Bewusst ohne Fremdschluessel auf die Sitzung: Das Protokoll muss den
    Arbeitsplatz ueberdauern, der geloescht wird. Name des Administrators und
    des Nutzers stehen deshalb ausgeschrieben darin.

    **Nur lesbar.** Es gibt keinen Endpunkt, der Eintraege aendert oder
    loescht; weg kommen sie ausschliesslich ueber die Frist der
    Verwaltungsklasse (`OTA_PROTOKOLL_VERWALTUNG_TAGE`). Darauf stuetzt sich
    die Entscheidung, dass jeder Administrator es sehen darf.
    """
    __tablename__ = "terminal_eintraege"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    verbindung: Mapped[str] = mapped_column(String(32))
    admin_name: Mapped[str] = mapped_column(String(128))
    nutzer_name: Mapped[str] = mapped_column(String(128))
    vorlage: Mapped[str] = mapped_column(String(128))
    # "auf", "eingabe", "zu"
    art: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text, default="")


class AppStream(Base):
    """Eine laufende App im Arbeitsplatz, mit eigenem Display (plan.md §9.2)."""

    __tablename__ = "app_streams"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    app_slug: Mapped[str] = mapped_column(String(64))
    display_num: Mapped[int] = mapped_column(Integer)
    port: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="starting")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped[Session] = relationship(back_populates="streams")


class ImageBuild(Base):
    """Eine Version eines Golden Image (plan.md §8.2).

    Genau eine Version je Vorlage ist ``is_current`` — neue Sessions nutzen
    sie. Laufende Sessions bleiben unberuehrt, und ein Rueckfall auf eine
    aeltere Version ist ein Klick.
    """

    __tablename__ = "image_builds"
    __table_args__ = (UniqueConstraint("template_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)

    base_image: Mapped[str] = mapped_column(String(512))
    apt_packages: Mapped[list] = mapped_column(JSONB, default=list)
    vscode_extensions: Mapped[list] = mapped_column(JSONB, default=list)
    setup_script: Mapped[str] = mapped_column(Text, default="")
    # Womit ein Einzelanwendungs-Image seine Anwendung startet. Fuer einen
    # Arbeitsplatz bleibt es leer: Der startet seine Anwendungen auf Zuruf.
    start_command: Mapped[str] = mapped_column(Text, default="")
    comment: Mapped[str] = mapped_column(String(512), default="")

    # queued | building | ok | failed | cancelled
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    log: Mapped[str] = mapped_column(Text, default="")
    image_ref: Mapped[str | None] = mapped_column(String(512))
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    digest: Mapped[str | None] = mapped_column(String(128))
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)

    built_by: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    template: Mapped[Template] = relationship(back_populates="builds")


class Registry(Base):
    __tablename__ = "registries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(512), unique=True)
    schema_version: Mapped[str] = mapped_column(String(16), default="1.1")
    icon_url: Mapped[str | None] = mapped_column(String(512))
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_update: Mapped[bool] = mapped_column(Boolean, default=False)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_modified: Mapped[int | None] = mapped_column(BigInteger)
    workspace_count: Mapped[int] = mapped_column(Integer, default=0)
    fetch_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    entries: Mapped[list[RegistryEntry]] = relationship(
        back_populates="registry", cascade="all, delete-orphan"
    )


class RegistryEntry(Base):
    __tablename__ = "registry_entries"
    __table_args__ = (UniqueConstraint("registry_id", "sha"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    registry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("registries.id", ondelete="CASCADE"), index=True
    )
    sha: Mapped[str] = mapped_column(String(64))
    friendly_name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    categories: Mapped[list] = mapped_column(JSONB, default=list)
    architectures: Mapped[list] = mapped_column(JSONB, default=list)
    icon_url: Mapped[str | None] = mapped_column(String(512))
    image_ref: Mapped[str] = mapped_column(String(512))
    available_tags: Mapped[list] = mapped_column(JSONB, default=list)
    uncompressed_size_mb: Mapped[int] = mapped_column(Integer, default=0)
    imported_template_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="SET NULL")
    )

    registry: Mapped[Registry] = relationship(back_populates="entries")


class Backup(Base):
    """Eine einzelne Sicherung (plan.md §11.2).

    Drei Arten, bewusst getrennt:

    ``profile``   Das Home des Nutzers — seine eigentliche Arbeit. Der Regelfall.
    ``container`` Nur die Aenderungen ausserhalb des Home, ermittelt ueber
                  ``docker diff``. Ein voller Container-Export waere um ein
                  Vielfaches groesser und bestuende fast nur aus dem
                  Basisimage, das ohnehin reproduzierbar ist.
    ``database``  Nutzer, Gruppen, Vorlagen, Zuweisungen, Audit.
    """

    __tablename__ = "backups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(16), index=True)

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # Auch nach dem Loeschen eines Kontos muss noch erkennbar sein, wessen
    # Sicherung das war.
    username: Mapped[str | None] = mapped_column(String(128), index=True)
    template_slug: Mapped[str | None] = mapped_column(String(128))

    path: Mapped[str | None] = mapped_column(String(1024))
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    file_count: Mapped[int] = mapped_column(Integer, default=0)

    # running | ok | failed
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    log: Mapped[str] = mapped_column(Text, default="")

    # manual | schedule | pre_restore
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    actor: Mapped[str | None] = mapped_column(String(128))

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BackupPolicy(Base):
    """Zeitplan und Aufbewahrung fuer automatische Sicherungen."""

    __tablename__ = "backup_policies"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False)

    # Uhrzeit im 24-Stunden-Format, Ortszeit des Servers.
    hour: Mapped[int] = mapped_column(Integer, default=3)
    minute: Mapped[int] = mapped_column(Integer, default=30)
    # Leere Liste = jeden Tag. Sonst 0=Montag .. 6=Sonntag.
    weekdays: Mapped[list] = mapped_column(JSONB, default=list)

    include_profiles: Mapped[bool] = mapped_column(Boolean, default=True)
    include_containers: Mapped[bool] = mapped_column(Boolean, default=False)
    include_database: Mapped[bool] = mapped_column(Boolean, default=True)

    keep_daily: Mapped[int] = mapped_column(Integer, default=7)
    keep_weekly: Mapped[int] = mapped_column(Integer, default=4)

    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_result: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_name: Mapped[str | None] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(64), index=True)
    object_type: Mapped[str | None] = mapped_column(String(64))
    object_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)


class NetProfile(Base):
    """Was eine Sitzung im Netz darf.

    Drei Stufen und eine Freigabeliste — mehr nicht. Mehr Knoepfe erzeugen
    mehr falsch eingestellte Anlagen, und die Trennung zwischen „das
    Firmennetz ist zu" und „das Firmennetz ist offen" ist die Entscheidung,
    auf die es ankommt.

    `regeln` ist eine Liste von
    ``{"ziel": …, "ports": …, "protokoll": …, "notiz": …}``. **`notiz` ist
    Pflicht**: Eine Freigabe ohne Begruendung ist in einem Jahr eine Freigabe,
    die niemand zu entfernen wagt.
    """

    __tablename__ = "net_profiles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    # "abgeschottet" | "internet" | "aus" — dieselben Woerter wie im Router.
    stufe: Mapped[str] = mapped_column(String(16), default="internet")
    regeln: Mapped[list] = mapped_column(JSONB, default=list)
    # Warum diese Anlage jemanden ohne Einschraenkung laufen laesst. Nur bei
    # der Stufe "aus" gefuellt, und dort verlangt.
    begruendung: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class NetLease(Base):
    """Welches Subnetz einem Arbeitsplatz eines Menschen **dauerhaft** gehoert.

    Ohne das bekaeme jede Sitzung irgendein freies `/24`, und die Adresse
    eines Arbeitsplatzes waere nach jedem Feierabend eine andere. Fuer die
    Portfreigaben ist das egal — die haengen an Mensch und Vorlage, nicht an
    der Adresse. Fuer alles andere ist es aergerlich: Eine vorgelagerte
    Firewall im Unternehmen laesst sich nicht auf eine Adresse einstellen, die
    morgen eine andere ist, und in der Uebersicht steht jeden Tag etwas
    Neues.

    Deshalb bekommt jedes Paar (Mensch, Arbeitsplatz) eine Nummer und behaelt
    sie. `idx` ist das dritte Byte: Nummer 7 heisst `10.99.7.0/24`.
    """

    __tablename__ = "net_leases"
    __table_args__ = (UniqueConstraint("user_id", "template_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), index=True
    )
    idx: Mapped[int] = mapped_column(Integer, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NetForward(Base):
    """Eine Portfreigabe ueber den Wirt — die „+ NAT"-Funktion.

    **Sie haengt am Menschen und am Arbeitsplatz, nicht an der Sitzung.** Eine
    Sitzung bekommt bei jedem Start ein neues Netz und eine neue Adresse; eine
    Freigabe, die daran haengt, waere nach dem naechsten Feierabend weg. So
    ueberlebt sie den Neustart, und der Router setzt sie auf die Adresse, die
    gerade gilt.

    `expires_at = NULL` heisst unbefristet. Das ist erlaubt, aber es ist eine
    Entscheidung — und `notiz` ist deshalb Pflicht.
    """

    __tablename__ = "net_forwards"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id", ondelete="CASCADE"), index=True
    )
    # Der Port auf dem Wirt. Aus dem Bereich, den der Router beim Start
    # veroeffentlicht hat — mehr gibt es nicht.
    aussen: Mapped[int] = mapped_column(Integer, unique=True)
    # Der Port im Arbeitsplatz.
    innen: Mapped[int] = mapped_column(Integer)
    protokoll: Mapped[str] = mapped_column(String(8), default="tcp")
    # Wofuer. Pflicht — sonst steht in einem Jahr eine Freigabe da, die
    # niemand zu entfernen wagt.
    notiz: Mapped[str] = mapped_column(Text, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    user: Mapped[User] = relationship(foreign_keys=[user_id], lazy="selectin")
    template: Mapped[Template] = relationship(lazy="selectin")

    @property
    def abgelaufen(self) -> bool:
        return self.expires_at is not None and self.expires_at <= utcnow()


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Recipe(Base):
    """Ein Bauplan fuer Software, die kein einfaches Paket ist.

    Die drei mitgelieferten Rezepte (Firefox, Chrome, VSCodium) standen
    anfangs im Frontend. Das war zu wenig: Wer eine vierte Anwendung
    braucht, sass wieder vor einem leeren Skriptfeld — genau dem, was diese
    Oberflaeche vermeiden soll.

    `kind` sagt, nach welchem Muster das Skript entsteht; `params` haelt die
    Antworten der Fuehrung. Beides wird aufgehoben, damit sich ein Rezept
    spaeter aendern laesst, ohne es neu zu erfinden. `script` ist das
    Ergebnis — und die Wahrheit: Wer den Text von Hand nachbessert, dessen
    Fassung gilt.
    """

    __tablename__ = "recipes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    glyph: Mapped[str] = mapped_column(String(8), default="\u25a2")
    # Warum es dieses Rezept braucht — steht als Hinweis an der Schaltflaeche.
    why: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(24), default="script")
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    script: Mapped[str] = mapped_column(Text, default="")
    # Mitgeliefert oder selbst gebaut. Mitgelieferte lassen sich nicht
    # loeschen, aber kopieren.
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


# --------------------------------------------------------------------------
# Softwaremonitoring (software.py, Handbuch Kapitel 11)
# --------------------------------------------------------------------------

class SoftwareFund(Base):
    """Eine Anwendung, die in einem Arbeitsplatz gefunden wurde.

    Je Sitzung der **aktuelle** Stand: Was bei der nächsten Erfassung fehlt,
    ist deinstalliert und verschwindet hier — und mit ihm die Meldung.
    `erstmals` bleibt, solange die Anwendung ununterbrochen da ist.
    """

    __tablename__ = "software_funde"
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(200), primary_key=True)
    quelle: Mapped[str] = mapped_column(String(16), default="apt")
    titel: Mapped[str] = mapped_column(String(200), default="")
    erstmals: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    zuletzt: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SoftwareFreigabe(Base):
    """Ein Eintrag der Whitelist. Gilt für alle Arbeitsplätze, ohne Version."""

    __tablename__ = "software_freigaben"
    name: Mapped[str] = mapped_column(String(200), primary_key=True)
    titel: Mapped[str] = mapped_column(String(200), default="")
    quelle: Mapped[str] = mapped_column(String(16), default="")
    von: Mapped[str] = mapped_column(String(128), default="")
    am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------
# OTA-Git (git.py, Handbuch Kapitel 27)
# --------------------------------------------------------------------------

class GitKonto(Base):
    """Welches Forgejo-Konto zu welchem OTA-Konto gehört.

    Über die Kennung, nicht den Namen: Wird jemand im Verzeichnis umbenannt
    oder einem alten Konto zugeordnet, benennt OTA das Forgejo-Konto nach.
    """

    __tablename__ = "git_konten"
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    forgejo_name: Mapped[str] = mapped_column(String(128))
    gesperrt: Mapped[bool] = mapped_column(Boolean, default=False)


class GitToken(Base):
    """Das Token eines Arbeitsplatzes für OTA-Git. Widerrufen, wenn er endet."""

    __tablename__ = "git_tokens"
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    forgejo_name: Mapped[str] = mapped_column(String(128))
    token_id: Mapped[int] = mapped_column(Integer)
    am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------
# Erweiterungen (erweiterungen.py, Handbuch Kapitel 39)
# --------------------------------------------------------------------------

class Erweiterung(Base):
    """Eine gekoppelte Erweiterung: eine eigenständige Docker-Anwendung im
    Netz ota_erweiterungen, die OTA über den Vertrag /ota/v1 anspricht."""

    __tablename__ = "erweiterungen"
    slug: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    # Im Netz ota_erweiterungen, z. B. http://ota-gedaechtnis:8080
    adresse: Mapped[str] = mapped_column(String(255))
    manifest: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Damit weist OTA sich aus und signiert die Kopfzeilen der Ansichten.
    geheimnis: Mapped[str] = mapped_column(String(128))
    an: Mapped[bool] = mapped_column(Boolean, default=False)
    # Leer: alle. Sonst nur Mitglieder dieser Gruppen (Kennungen) und Admins.
    gruppen: Mapped[list] = mapped_column(JSONB, default=list)
    # Der Prompt-Schnipsel der Erweiterung geht mit (abschaltbar).
    prompt_an: Mapped[bool] = mapped_column(Boolean, default=True)
    stand: Mapped[str] = mapped_column(String(255), default="")
    zuletzt_gesund: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    angelegt: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ErweiterungToken(Base):
    """Ein Arbeitsplatz hat von einer Erweiterung ein Token bekommen. Das Token
    selbst kennt OTA nicht — nur, dass es eines gibt, für den Widerruf."""

    __tablename__ = "erweiterung_tokens"
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    slug: Mapped[str] = mapped_column(String(32), primary_key=True)
    am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ErweiterungAuftrag(Base):
    """Was eine Erweiterung noch erfahren muss, weil sie beim Ereignis nicht
    erreichbar war — etwa, dass ein Konto gelöscht wurde."""

    __tablename__ = "erweiterung_auftraege"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(32), index=True)
    art: Mapped[str] = mapped_column(String(32))
    nutzer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    versuche: Mapped[int] = mapped_column(Integer, default=0)
    fehler: Mapped[str] = mapped_column(Text, default="")
    am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------
# News (news.py, Handbuch Kapitel 11)
# --------------------------------------------------------------------------

class NewsBeitrag(Base):
    """Eine Meldung der Verwaltung an alle — Markdown, wie das Handbuch.

    Ein Entwurf ist nur für die Verwaltung sichtbar. `veroeffentlicht_am`
    setzt das erste Veröffentlichen und bleibt danach stehen: Eine
    Korrektur soll niemandem den Beitrag wieder als neu anzeigen.
    """

    __tablename__ = "news"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    titel: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text, default="")
    angeheftet: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    # Wichtig: steht immer oben, rot umrandet, und jeder bestätigt ihn einzeln
    # mit „Gelesen“ (NewsBestaetigt). Bis dahin zeigt die Seitenleiste eine Fahne.
    wichtig: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    entwurf: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    autor: Mapped[str] = mapped_column(String(128), default="")
    erstellt_am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    geaendert_am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    veroeffentlicht_am: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NewsGelesen(Base):
    """Bis wann ein Mensch die News gelesen hat — für den Punkt in der
    Seitenleiste. In der Datenbank und nicht im Browser, damit er auch auf
    dem zweiten Rechner verschwindet."""

    __tablename__ = "news_gelesen"
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NewsBestaetigt(Base):
    """Wer einen wichtigen Beitrag mit „Gelesen“ bestätigt hat — nur, damit
    die Fahne in der Seitenleiste verschwindet. Keine Auswertung, keine Liste
    für die Verwaltung (das wäre eine Verhaltenskontrolle). Fällt mit dem
    Konto und mit dem Beitrag weg."""

    __tablename__ = "news_bestaetigt"
    news_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("news.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Umfrage(Base):
    """Eine Umfrage in einem News-Beitrag (Handbuch Kapitel 11, 2026-12-18).

    `tag` fasst Umfragen für die Auswertung zusammen („Umfrage Dezember 2026“).
    `fragen`: [{id, text, art: auswahl|freitext, optionen: [..], mehrfach}].
    Wird der Beitrag gelöscht, bleibt die Umfrage mit ihren Ergebnissen
    (news_id leer); weg ist sie erst, wenn die Verwaltung sie selbst löscht.
    """

    __tablename__ = "umfragen"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    news_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("news.id", ondelete="SET NULL"), unique=True, nullable=True)
    tag: Mapped[str] = mapped_column(String(120), index=True)
    titel: Mapped[str] = mapped_column(String(200), default="")
    fragen: Mapped[list] = mapped_column(JSONB, default=list)
    ende_am: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    geschlossen: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    angelegt_am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UmfrageAntwort(Base):
    """Die Antworten eines Menschen auf eine Umfrage — **ohne Konto**.

    `teilnehmer` ist ein HMAC aus Umfrage und Konto mit einem Schlüssel, der
    nicht in der Datenbank liegt (routers/umfragen.py). So findet OTA die
    eigene Antwort zum Bearbeiten wieder, aber aus der Tabelle allein lässt
    sich niemandem eine Antwort zuordnen. Keine Zeitstempel: Sie ließen sich
    mit dem Protokoll abgleichen.
    """

    __tablename__ = "umfrage_antworten"
    umfrage_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("umfragen.id", ondelete="CASCADE"), primary_key=True)
    teilnehmer: Mapped[str] = mapped_column(String(64), primary_key=True)
    antworten: Mapped[dict] = mapped_column(JSONB, default=dict)


class KiAnfrage(Base):
    """Eine Anfrage an einen KI-Server, gezählt vom Durchgang (ota-ki).

    **Nur Metadaten, nie Inhalte.** Bewusst ohne Fremdschlüssel: Die Zahlen
    sollen den Arbeitsplatz und das Konto überdauern, bis ihre Frist abläuft
    (Einstellungen → IDE-AI); Name und Arbeitsplatz stehen deshalb
    ausgeschrieben darin. `herkunft` (Spool-Datei und Zeile) macht doppeltes
    Abholen unschädlich.
    """

    __tablename__ = "ki_anfragen"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    herkunft: Mapped[str] = mapped_column(String(120), unique=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    user_name: Mapped[str] = mapped_column(String(128), default="")
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    template_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    arbeitsplatz: Mapped[str] = mapped_column(String(200), default="")
    quelle: Mapped[str] = mapped_column(String(64), default="")
    server: Mapped[str] = mapped_column(String(32), default="")
    modell: Mapped[str] = mapped_column(String(200), default="")
    werkzeug: Mapped[str] = mapped_column(String(16), default="")
    weg: Mapped[str] = mapped_column(String(12), default="")
    pfad: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[int] = mapped_column(Integer, default=0)
    dauer_ms: Mapped[int] = mapped_column(Integer, default=0)
    erstes_ms: Mapped[int | None] = mapped_column(Integer)
    ein: Mapped[int | None] = mapped_column(Integer)
    aus: Mapped[int | None] = mapped_column(Integer)
    bytes: Mapped[int | None] = mapped_column(BigInteger)


class KiSicherheit(Base):
    """KI-Sicherheit (ki_sicherheit.py): Fälle je Stunde. **Kein Inhalt, keine
    Person, kein Arbeitsplatz** — nur Herkunft (Arbeitsplatz allgemein oder
    ein externer Dienst), Anwendung, Stufe, Typ und was geschah."""

    __tablename__ = "ki_sicherheit"
    stunde: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    herkunft: Mapped[str] = mapped_column(String(48), primary_key=True)
    anwendung: Mapped[str] = mapped_column(String(16), primary_key=True)
    stufe: Mapped[str] = mapped_column(String(16), primary_key=True)
    typ: Mapped[str] = mapped_column(String(48), primary_key=True)
    aktion: Mapped[str] = mapped_column(String(16), primary_key=True)
    anzahl: Mapped[int] = mapped_column(BigInteger, default=0)


class GitGeheimnis(Base):
    """Geheimnisse beim Push (git_geheimnisse.py): Zahlen je Stunde. **Kein
    Geheimnis, kein Dateiname, kein Repository, keine Person.**

    `art` ist „push“ (typ = was mit dem Push geschah: geprueft, gezaehlt,
    gewarnt, gesperrt, uebergangen, gekuerzt) oder „treffer“ (typ = die Art
    des Geheimnisses)."""

    __tablename__ = "git_geheimnisse"
    stunde: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    art: Mapped[str] = mapped_column(String(16), primary_key=True)
    typ: Mapped[str] = mapped_column(String(32), primary_key=True)
    anzahl: Mapped[int] = mapped_column(BigInteger, default=0)


class KiFallbericht(Base):
    """KI-Sicherheit: ein Bericht je Fall (ki/otaki/wache.py, Fallberichte).

    **Mit Inhalt, ohne Person:** kurze Ausschnitte um die Fundstelle
    (Geheimnisse, E-Mail-Adressen, Heimatverzeichnisse unkenntlich), Werkzeug
    und Quelle (Datei, Adresse, Befehl). Kein Konto, kein Arbeitsplatz, keine
    Sitzung; die Zeit auf die Minute. Ab Werk aus, Frist einstellbar
    (`fallbericht_tage`), Einsicht nur mit Begründung im Prüfprotokoll
    (`ki.fallbericht_eingesehen`)."""

    __tablename__ = "ki_fallberichte"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    zeit: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    herkunft: Mapped[str] = mapped_column(String(48), default="")
    anwendung: Mapped[str] = mapped_column(String(16), default="")
    stufe: Mapped[str] = mapped_column(String(16), default="")
    quelle_art: Mapped[str] = mapped_column(String(16), default="")
    werkzeug: Mapped[str] = mapped_column(String(48), default="")
    quelle: Mapped[str] = mapped_column(Text, default="")
    typen: Mapped[list] = mapped_column(JSONB, default=list)
    aktion: Mapped[str] = mapped_column(String(16), default="")
    laenge: Mapped[int] = mapped_column(Integer, default=0)
    auszuege: Mapped[list] = mapped_column(JSONB, default=list)
    eingesehen: Mapped[int] = mapped_column(Integer, default=0)


class KiSicherheitDatei(Base):
    """Welche Spool-Dateien schon gezählt sind: Eine zweimal abgeholte Datei
    zählte sonst doppelt."""

    __tablename__ = "ki_sicherheit_dateien"
    name: Mapped[str] = mapped_column(String(120), primary_key=True)
    am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KiStunde(Base):
    """Die Summen einer Stunde je Mensch, Arbeitsplatz, Server, Modell und Anwendung —
    für Graphen über Tage und Wochen und über die Frist der Einzelanfragen
    hinaus. Unbekannt (keine Sitzung zur Absenderadresse) steht als Null-UUID."""

    __tablename__ = "ki_stunden"
    stunde: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    template_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    server: Mapped[str] = mapped_column(String(32), primary_key=True)
    modell: Mapped[str] = mapped_column(String(200), primary_key=True)
    # Die Anwendung (ki_statistik.anwendung); leer: vor ihrer Erfassung gezählt.
    werkzeug: Mapped[str] = mapped_column(String(16), primary_key=True, default="",
                                          server_default="")
    user_name: Mapped[str] = mapped_column(String(128), default="")
    arbeitsplatz: Mapped[str] = mapped_column(String(200), default="")
    anfragen: Mapped[int] = mapped_column(Integer, default=0)
    fehler: Mapped[int] = mapped_column(Integer, default=0)
    verbindungen: Mapped[int] = mapped_column(Integer, default=0)
    ein: Mapped[int] = mapped_column(BigInteger, default=0)
    aus: Mapped[int] = mapped_column(BigInteger, default=0)
    dauer_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    bytes: Mapped[int] = mapped_column(BigInteger, default=0)


# --------------------------------------------------------------------------
# Geteilte Ordner (routers/freigaben.py, Handbuch Kapitel 31)
# --------------------------------------------------------------------------

class GeteilterOrdner(Base):
    """Ein Ordner, den ein Mensch angelegt hat und mit anderen teilt. Die
    Dateien liegen beim Agent unter `sharefiles/<besitzer>/<id>`; hier steht,
    wem er gehört und wer ihn sehen darf. Fällt mit dem Konto des Besitzers
    weg (die Dateien wandern dann mit seinem Zuhause in den Papierkorb)."""

    __tablename__ = "geteilte_ordner"
    __table_args__ = (UniqueConstraint("besitzer_id", "name", name="geteilte_ordner_name"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    besitzer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(64))
    angelegt_am: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Gemessen vom regelmäßigen Lauf der API (`freigaben.messen`). Über der
    # Grenze passiert nichts außer Hinweisen: Aufräumen muss möglich bleiben.
    groesse: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    gemessen_am: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    besitzer: Mapped[User] = relationship(lazy="selectin")
    empfaenger: Mapped[list["OrdnerEmpfaenger"]] = relationship(
        back_populates="ordner", cascade="all, delete-orphan", lazy="selectin"
    )


class OrdnerEmpfaenger(Base):
    """Mit wem ein Ordner geteilt ist, und ob er hineinschreiben darf."""

    __tablename__ = "ordner_empfaenger"
    ordner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("geteilte_ordner.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    schreiben: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    seit: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    ordner: Mapped[GeteilterOrdner] = relationship(back_populates="empfaenger")
    user: Mapped[User] = relationship(lazy="selectin")
