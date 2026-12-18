from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator


def _adresse(wert: object) -> str:
    """Eine E-Mail-Adresse pruefen — mit Mass.

    Bewusst **nicht** `EmailStr`. Dessen Vorgabe verlangt eine Adresse, die im
    Internet zustellbar waere, und lehnt damit `chef@firma.local`,
    `admin@ota.internal` und alles unter `.test` ab. OTA ist ein Werkzeug fuers
    interne Netz; dort sind solche Adressen der Normalfall, und Internetregeln
    darauf anzuwenden hiesse, die Haelfte der Anlagen auszusperren.

    Geprueft wird deshalb die **Form** — ein @-Zeichen, ein brauchbarer Teil
    davor und dahinter —, nicht die Erreichbarkeit. Ob jemand seine Post
    bekommt, entscheidet sein Mailserver und nicht dieses Feld.
    """
    import email_validator
    from email_validator import EmailNotValidError, validate_email

    # `.local` und `.internal` sind in Firmennetzen der Normalfall — die
    # Bibliothek lehnt sie ab, weil sie im Internet nicht zustellbar waeren.
    # Genau das ist hier aber egal. `localhost`, `arpa` und `onion` bleiben
    # draussen: Die sind auch intern keine Adresse.
    email_validator.SPECIAL_USE_DOMAIN_NAMES = ["arpa", "localhost", "onion"]

    text = str(wert or "").strip()
    if not text:
        raise ValueError("Eine E-Mail-Adresse wird gebraucht.")
    try:
        geprueft = validate_email(text, check_deliverability=False,
                                  globally_deliverable=False)
    except EmailNotValidError as exc:
        raise ValueError(f"Das ist keine E-Mail-Adresse: {exc}") from exc
    return str(geprueft.normalized)


Adresse = Annotated[str, BeforeValidator(_adresse)]


# In der Datenbank ist das Symbol NULL-bar: Alle Eintraege aus der Zeit vor
# den Symbolen haben dort nichts stehen, und ein `UPDATE` ueber alle Zeilen
# nur fuer einen Vorgabewert waere die teurere Antwort. Nach aussen ist es
# aber immer eine Zeichenkette — sonst muesste jede Stelle in der Oberflaeche
# zwischen „leer" und „nicht gesetzt" unterscheiden, und das ist dasselbe.
Symbol = Annotated[str, BeforeValidator(lambda v: v or "")]


class LoginIn(BaseModel):
    username: str
    password: str
    totp: str | None = None


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str


class PasswordIn(BaseModel):
    password: str


class LocaleIn(BaseModel):
    locale: str


class TotpSetupOut(BaseModel):
    # Das Geheimnis geht mit, damit es auch von Hand eingetippt werden kann —
    # nicht jede Umgebung laesst das Abscannen eines Codes zu.
    secret: str
    uri: str
    qr_svg: str


class TotpActivateIn(BaseModel):
    secret: str
    code: str


class TotpDisableIn(BaseModel):
    password: str
    code: str


class TotpCodesOut(BaseModel):
    codes: list[str]


class GroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    slug: str
    priority: int
    permissions: list[str] = []
    member_count: int = 0
    is_system: bool = False
    require_totp: bool = False
    laufwerk: bool = True
    # Verzeichnisgruppen, aus denen diese Gruppe Mitglieder bezieht.
    ldap_gruppen: list[str] = []
    # Nach dem Speichern einer geaenderten Kopplung: was der Abgleich ergab.
    abgleich: dict | None = None


class GroupIn(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    description: str | None = None
    priority: int = Field(default=100, ge=1, le=9999)
    permissions: list[str] = []
    require_totp: bool = False
    # Ein Gruppenlaufwerk für diese Gruppe? None: nicht anfassen (ältere Oberfläche).
    laufwerk: bool | None = None
    # None heisst: Kopplung nicht anfassen. Eine Oberflaeche, die das Feld
    # nicht kennt, soll sie nicht nebenbei loeschen.
    ldap_gruppen: list[str] | None = None


class SessionAdminOut(BaseModel):
    id: uuid.UUID
    username: str
    template_name: str
    template_icon: str
    klasse: str = "standard"
    platz_grenze_gb: int = 0
    status: str
    cores: float
    memory_bytes: int
    started_at: datetime
    last_seen_at: datetime
    app_count: int = 0


class MeOut(BaseModel):
    id: uuid.UUID
    username: str
    display_name: str | None
    is_admin: bool
    permissions: list[str]
    groups: list[str]
    locale: str
    # Nur wenn das stimmt, gilt `locale` vor der Standardsprache der Anlage.
    locale_gewaehlt: bool = False
    must_change_password: bool
    # Ist der zweite Faktor eingerichtet, und wie viele Rueckfallcodes sind
    # noch uebrig? Das Geheimnis selbst verlaesst den Server nie.
    totp_enabled: bool = False
    recovery_left: int = 0
    # Eine Gruppe verlangt den zweiten Faktor, er ist aber nicht eingerichtet.
    must_setup_totp: bool = False
    # Gesetzt, wenn das Konto in keiner Gruppe ist: der Text fuers Dashboard.
    ohne_gruppe_hinweis: str | None = None
    # Kommt IDE-AI in die eigenen Arbeitsplaetze? Dann bietet das Menue der
    # Kachel „KI-Werkzeuge neu einrichten" an.
    ide_ai: bool = False


class AppOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    slug: str
    name: str
    icon: str
    # **Die Adresse des Symbols, nicht das Symbol selbst.**
    #
    # Naheliegend waere gewesen, die Datenadresse hier mitzuschicken — sie
    # steht ja ohnehin in der Zeile. Gemessen: Ein Katalog mit sechzehn
    # Anwendungen wiegt so 140 KB, und das Dashboard laedt die Vorlagen
    # **alle 15 Sekunden** neu. Das waere ein knappes Megabyte je Minute und
    # offenem Tab, fuer Bilder, die sich nie aendern.
    #
    # Als Adresse holt der Browser jedes Symbol einmal und legt es beiseite.
    # Der Fingerabdruck im Anhang sorgt dafuer, dass nach einem Image-Update
    # trotzdem das neue kommt: andere Adresse, kein alter Zwischenspeicher.
    icon_url: str = ""
    registry_hint: str | None = None
    blocked_reason: str | None = None
    is_enabled: bool = True
    fixed_display: int | None = None
    group_ids: list[uuid.UUID] = []
    # NULL heisst: die Aufloesung des Arbeitsplatzes.
    x_res: int | None = None
    y_res: int | None = None

    @model_validator(mode="before")
    @classmethod
    def _adresse_bauen(cls, wert: Any) -> Any:
        """Setzt `icon_url`, solange der Datensatz noch greifbar ist.

        Als `before`-Validator und nicht als `computed_field`: Ein berechnetes
        Feld sieht nur das fertige Modell, und dort steht die Kennung der
        Vorlage nicht mehr — die haengt am Datensatz.
        """
        daten = getattr(wert, "icon_data", None)
        tid = getattr(wert, "template_id", None)
        slug = getattr(wert, "slug", None)
        if not (daten and tid and slug):
            return wert
        marke = hashlib.sha256(daten.encode("utf-8", "replace")).hexdigest()[:8]
        felder = ("slug", "name", "icon", "registry_hint", "blocked_reason",
                  "is_enabled", "fixed_display", "group_ids", "x_res", "y_res")
        werte: dict[str, Any] = {f: getattr(wert, f, None) for f in felder}
        werte["icon_url"] = f"/api/templates/{tid}/apps/{slug}/icon?v={marke}"
        return werte


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    slug: str
    friendly_name: str
    description: str
    icon: str
    categories: list[str]
    mode: str
    image_ref: str
    cores: float
    memory_bytes: int
    x_res: int
    y_res: int
    idle_minutes: int
    idle_action: str
    persistence_scope: str
    rights: dict
    env: dict
    start_script: str = ""
    skeleton_enforce: list[str] = []
    daten_ordner: list[str] = []
    user_shelf: bool = True
    group_shelf: bool = True
    # Geteilte Ordner unter /mnt/shares (routers/freigaben.py).
    share_shelf: bool = True
    # OTA-Git im Arbeitsplatz vorkonfigurieren (Kapitel 27).
    git_vorkonfig: bool = True
    # "selkies" (Vorgabe) oder "kasmvnc". Siehe `Template.stream_engine`.
    stream_engine: str = "selkies"
    klasse: str = "standard"
    platz_grenze_gb: int = 50
    net_profile_id: uuid.UUID | None = None
    is_enabled: bool
    apps: list[AppOut] = []
    group_ids: list[uuid.UUID] = []
    # Was fuer den anfragenden Nutzer tatsaechlich gilt.
    effective_cores: float | None = None
    effective_memory_bytes: int | None = None
    # Nur in der Antwort auf das Speichern: was mit vorhandenen Containern
    # geschah (geaenderte Ressourcen ziehen nach, 2026-10-08).
    ressourcen_hinweis: str | None = None
    # Wie der anfragende Mensch diesen Arbeitsplatz für sich nennt
    # (`EigenerName`). Leer heisst: wie die Vorlage.
    eigener_name: str | None = None


class EigenerNameIn(BaseModel):
    # Leer setzt auf den Namen der Vorlage zurück.
    name: str = Field(default="", max_length=80)


class DuplikatIn(BaseModel):
    # Leer heisst: „<Name> (Kopie)“.
    friendly_name: str = Field(default="", max_length=255)


class TemplateIn(BaseModel):
    friendly_name: str
    description: str = ""
    icon: str = "▣"
    categories: list[str] = []
    mode: str = "workspace"
    image_ref: str
    cores: float = Field(gt=0, le=64)
    memory_bytes: int = Field(gt=0)
    x_res: int = 1280
    y_res: int = 720
    idle_minutes: int = 60
    idle_action: str = "stop"
    # user: ein Zuhause je Nutzer · template: je Arbeitsplatz · daten: eigene
    # Einstellungen je Arbeitsplatz, Datenordner aus dem Zuhause des Nutzers
    # (laesst sich gleichzeitig mit anderen starten) · none: fluechtig
    persistence_scope: str = Field("user", pattern="^(user|template|daten|none)$")
    rights: dict = {}
    env: dict = {}
    start_script: str = ""
    skeleton_enforce: list[str] = []
    # Relativ zum Zuhause, ohne „..": Desktop, Documents, Projekte/kunde-a …
    daten_ordner: list[str] = Field([], max_length=40)

    @field_validator("daten_ordner")
    @classmethod
    def _daten_ordner_pruefen(cls, werte: list[str]) -> list[str]:
        sauber: list[str] = []
        for wert in werte:
            pfad = wert.strip().strip("/")
            teile = pfad.split("/")
            if (not pfad or len(pfad) > 200 or ".." in teile or "." in teile
                    or "" in teile or teile[0].startswith(".")):
                raise ValueError(f"„{wert}“ ist kein Ordner im Zuhause "
                                 "(relativ, ohne .., nicht versteckt).")
            if pfad not in sauber:
                sauber.append(pfad)
        return sauber
    user_shelf: bool = True
    group_shelf: bool = True
    # Geteilte Ordner unter /mnt/shares (routers/freigaben.py).
    share_shelf: bool = True
    # OTA-Git im Arbeitsplatz vorkonfigurieren (Kapitel 27).
    git_vorkonfig: bool = True
    # **Nicht angegeben heisst: aus dem Image ableiten.** OTAs eigenes
    # Basisimage setzt `SELKIES_HOME`, Kasm-Images nicht — daran erkennt der
    # Agent, welche Maschine drinsteckt. Ohne diese Ableitung bekaeme ein
    # Arbeitsplatz auf einem Kasm-Image seit der Umstellung stillschweigend
    # Selkies, der Agent wartete neunzig Sekunden auf einen Port, den niemand
    # oeffnet, und die Sitzung kaeme nie hoch.
    stream_engine: str | None = None
    # Die Arbeitsplatzklasse: "standard" oder "root" (Kapitel 25).
    klasse: str = Field("standard", pattern="^(standard|root)$")
    platz_grenze_gb: int = Field(50, ge=1, le=10_000)
    # Welches Netzprofil gilt. `None` heisst: die Vorgabe der Anlage.
    net_profile_id: uuid.UUID | None = None
    is_enabled: bool = True
    # `None` heisst „nicht mitgeschickt" und laesst die Zuweisung stehen; eine
    # leere Liste heisst „niemand mehr". Ohne diese Unterscheidung nimmt ein
    # PUT, das die Zuweisung gar nicht erwaehnt, sie allen weg — und der
    # Workspace verschwindet wortlos von jedem Dashboard. Genau das ist am
    # 2026-08-28 passiert.
    group_ids: list[uuid.UUID] | None = None


class NetzRegel(BaseModel):
    """Eine Zeile der Freigabeliste."""

    # IP, CIDR oder Name. Ein Name wird vom eigenen Resolver freigegeben,
    # sobald er ihn beantwortet — nicht aus einer Aufloesung von vorgestern.
    ziel: str
    # "443", "8080-8090", "80,443" oder "*"
    ports: str = "*"
    # tcp | udp | beide
    protokoll: str = "beide"
    # Pflicht. Eine Freigabe ohne Begruendung ist in einem Jahr eine, die
    # niemand zu entfernen wagt.
    notiz: str = ""


class NetProfileIn(BaseModel):
    name: str
    description: str = ""
    stufe: str = "internet"
    regeln: list[NetzRegel] = []
    begruendung: str = ""


class NetProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    description: str
    stufe: str
    regeln: list[NetzRegel]
    begruendung: str
    # Wie viele Arbeitsplaetze es benutzen — damit niemand eines loescht, das
    # noch irgendwo gilt.
    in_benutzung: int = 0


class BrandingIn(BaseModel):
    """Was ein Administrator am Gesicht der Anlage aendern darf.

    Beide Felder sind einzeln optional: Wer nur die Farbe dreht, schickt nur
    die Farbe, und der Name bleibt stehen.
    """

    name: str | None = None
    accent: str | None = None
    sprache: str | None = None


class BrandingOut(BaseModel):
    name: str
    accent: str
    # Der Fingerabdruck steckt im Pfad, damit ein neues Zeichen eine neue
    # Adresse bekommt und kein Browser das alte weiterzeigt.
    logo_url: str | None = None
    has_logo: bool = False
    # Die Standardsprache der Anlage (Einstellungen → Sprache).
    sprache: str = "de"


class WebAppOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    description: str
    icon: str
    url: str
    redirect_uri: str
    client_id: str
    is_enabled: bool
    sort_order: int
    group_ids: list[uuid.UUID] = []
    # Jeder Angemeldete darf hinein. Sonst nur die Gruppen — ohne Gruppe niemand.
    fuer_alle: bool = False
    # Von OTA selbst geführt ("git") — im Katalog nur zu sehen, nicht zu ändern.
    verwaltet: str | None = None
    # Nur beim Anlegen gefuellt. Danach steht es allein in Keycloak — ein
    # zweiter Ort waere ein zweiter Ort, an dem es verlorengehen kann.
    client_secret: str | None = None


class WebAppIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    slug: str = ""
    description: str = ""
    icon: str = "\u25c7"
    url: str = Field(min_length=8)
    redirect_uri: str = Field(min_length=8)
    is_enabled: bool = True
    sort_order: int = 0
    group_ids: list[uuid.UUID] | None = None
    # None: nicht anfassen. Neu angelegt ist eine Anwendung **nicht** fuer alle.
    fuer_alle: bool | None = None


class KcGruppenIn(BaseModel):
    """Wie die Gruppen eines Verzeichnisses gelesen werden.

    `form`: `auto`, `groupOfNames`, `groupOfUniqueNames` oder `posixGroup`.
    `auto` probiert alle und nimmt die erste, unter der Gruppen auftauchen —
    viele wissen nicht, welche Form ihr OpenLDAP benutzt.
    """
    gruppen_dn: str = Field(min_length=3)
    form: str = "auto"
    filter: str = ""


class VerzeichnisTaktIn(BaseModel):
    intervall: int


class KcVerzeichnisIn(BaseModel):
    """Eine Verzeichnisanbindung, wie sie die Oberfläche schickt.

    Das Kennwort geht nur hinein. Leer heisst „nicht anfassen" — nicht
    „löschen": Sonst verlöre eine Änderung an der Adresse nebenbei die
    Zugangsdaten, und das fiele erst bei der nächsten Anmeldung auf.
    """
    server_uri: str = Field(min_length=3)
    base_dn: str = Field(min_length=3)
    bind_dn: str = ""
    bind_password: str = ""
    user_filter: str = ""
    login_attribute: str = ""
    kind: str = "ad"
    is_enabled: bool = True


class OidcTokenIn(BaseModel):
    """Ein ID-Token von Keycloak als Nachweis, wer da anklopft.

    Ausdrücklich das ID-Token: Es ist die Aussage über eine Person, und nur
    dort steht seit Keycloak 26 die Kennung (`sub`).
    """
    id_token: str = Field(min_length=16)


class OnceRunOut(BaseModel):
    """Ein Lauf, wie ihn die Verwaltung sieht."""
    model_config = ConfigDict(from_attributes=True)

    username: str
    ran_at: datetime
    exit_code: int
    output: str


class OnceScriptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    body: str
    is_enabled: bool
    sort_order: int
    created_at: datetime
    # Zusammenfassung statt roher Liste: Was die Verwaltung wissen will, ist
    # „bei wie vielen ist es gelaufen und bei wem ging es schief".
    ran_count: int = 0
    failed: list[OnceRunOut] = []
    # Alle Laeufe, neueste zuerst — damit sich auch „bei wem lief es, und was
    # kam heraus" beantworten laesst, nicht nur das Scheitern.
    laeufe: list[OnceRunOut] = []


class OnceScriptIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    body: str = ""
    is_enabled: bool = True
    sort_order: int = 0


class OverrideIn(BaseModel):
    scope: str
    target_id: uuid.UUID
    cores: float | None = None
    memory_bytes: int | None = None


class OverrideOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    scope: str
    target_id: uuid.UUID
    cores: float | None
    memory_bytes: int | None


class AllocationOut(BaseModel):
    """Was fuer einen Nutzer bei einem Template gilt, samt Herkunft."""
    user_id: uuid.UUID
    username: str
    cores: float
    memory_bytes: int
    cores_from: str
    memory_from: str
    has_own_override: bool


class StreamOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    app_slug: str
    display_num: int
    status: str
    url: str = ""
    # Fuer das Merkmal in der Stream-Adresse (SessionViewer.mitStand).
    started_at: datetime | None = None


class AppIn(BaseModel):
    slug: str
    name: str
    icon: str = "▢"
    # Leer heisst hier **nicht** „Symbol loeschen", sondern „keins
    # mitgeschickt" — `set_apps` laesst ein gespeichertes dann stehen. Sonst
    # verlaere ein Katalog seine Symbole, sobald ihn jemand speichert, ohne
    # vorher das Image durchgesehen zu haben.
    icon_data: Symbol = ""
    exec_cmd: str
    exec_args: str = ""
    registry_hint: str | None = None
    blocked_reason: str | None = None
    is_enabled: bool = True
    # Fuer Einzelinstanz-Anwendungen, die das Image schon selbst startet.
    fixed_display: int | None = None
    # Leer heisst: fuer alle, die den Arbeitsplatz sehen.
    group_ids: list[uuid.UUID] = []
    # NULL heisst: die Aufloesung des Arbeitsplatzes.
    x_res: int | None = Field(default=None, ge=640, le=7680)
    y_res: int | None = Field(default=None, ge=480, le=4320)


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    template_id: uuid.UUID
    template_name: str
    template_icon: str
    template_mode: str
    username: str
    status: str
    cores: float
    memory_bytes: int
    started_at: datetime
    last_seen_at: datetime
    error: str | None = None
    url: str
    streams: list[StreamOut] = []
    # Welche Streaming-Maschine diese Session überträgt. Die Oberfläche
    # braucht das: Reconnect-Erkennung, Leerlaufuhr und Zwischenablage sind
    # gegen KasmVNCs Weboberfläche geschrieben und greifen bei Selkies nicht.
    stream_engine: str = "kasmvnc"
    # "root" heisst: Beenden haelt an, statt zu loeschen (Kapitel 25).
    klasse: str = "standard"
    # Welches Netzprofil fuer diese Sitzung gilt. Steht im Dashboard, weil
    # wer die Wirkung nicht kennt, sie als Fehler meldet — „das Intranet geht
    # nicht" ist sonst ein Ticket statt einer Einstellung.
    netzprofil: str = "Vorgabe"
    netzstufe: str = "internet"
    # Wie der Mensch, dem die Sitzung gehört, den Arbeitsplatz nennt.
    eigener_name: str | None = None


class SessionStartIn(BaseModel):
    template_id: uuid.UUID


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    username: str
    display_name: str | None
    email: str | None
    is_active: bool
    is_locked: bool
    auth_provider: str
    last_login_at: datetime | None
    # Alle Gruppen — und davon die von Hand vergebenen bzw. die aus dem
    # Verzeichnis. Eine Gruppe kann in beiden stehen.
    group_ids: list[uuid.UUID] = []
    hand_group_ids: list[uuid.UUID] = []
    verzeichnis_group_ids: list[uuid.UUID] = []


class UserIn(BaseModel):
    """Ein Konto, wie es die Verwaltung anlegt oder aendert.

    **Die E-Mail ist Pflicht.** Sie war es lange nicht, und das ging so lange
    gut, wie OTA das einzige war, das die Konten kannte. Seit sie an fremde
    Anwendungen weitergereicht wird, ist ein Konto ohne Adresse ein Konto, das
    sich dort nicht anmelden kann — gemessen an Open WebUI, das die Anmeldung
    mit „email is missing" abweist und dabei von einem falschen Passwort
    spricht. Aus einem Verzeichnis kommt sie ohnehin mit.
    """

    username: str = Field(min_length=2, max_length=128)
    display_name: str | None = None
    email: Adresse
    password: str | None = None
    # Seit 2026-10-08 entsteht ein Konto in Keycloak. Das Passwort vergibt die
    # Verwaltung; ob es beim ersten Anmelden geaendert werden muss, auch.
    passwort_wechseln: bool = True
    is_active: bool = True
    group_ids: list[uuid.UUID] = []


class BuildIn(BaseModel):
    # Leer bedeutet: das derzeitige Image der Vorlage als Basis nehmen.
    base_image: str = ""
    apt_packages: list[str] = []
    vscode_extensions: list[str] = []
    setup_script: str = ""
    # Nur fuer Einzelanwendungs-Images: der Aufruf der Anwendung. Leer heisst,
    # dass das Basisimage sein eigenes Startskript behaelt — was bei den
    # Kasm-Anwendungsimages stimmt und bei OTAs eigenen nicht: Deren
    # Platzhalter startet absichtlich nichts.
    start_command: str = ""
    comment: str = ""
    # Fremde Aufräumdienste für die Dauer des Builds anhalten. Standardmässig
    # an, weil ein Golden Image sonst auf diesem Host keine Minute überlebt.
    pause_foreign_cleanup: bool = True


class FreezeIn(BaseModel):
    comment: str = ""
    # Ausdrueckliche Bestaetigung, dass die als Geheimnis markierten Dateien
    # ins Image duerfen. Ohne sie wird abgelehnt — eine Vorschau, die man
    # uebergehen kann, ist Dekoration.
    trotz_geheimnissen: bool = False


class BuildOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    version: int
    base_image: str
    apt_packages: list[str]
    vscode_extensions: list[str]
    setup_script: str
    start_command: str
    comment: str
    status: str
    log: str
    image_ref: str | None
    size_bytes: int
    is_current: bool
    built_by: str | None
    started_at: datetime
    finished_at: datetime | None


class BackupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str
    username: str | None
    template_slug: str | None
    path: str | None
    size_bytes: int
    file_count: int
    status: str
    error: str | None
    log: str
    trigger: str
    actor: str | None
    started_at: datetime
    finished_at: datetime | None


class BackupRunIn(BaseModel):
    # Ohne Namen werden alle aktiven Nutzer gesichert.
    username: str | None = None
    include_container: bool = False
    # Nur die Datenbank sichern, ohne Profile.
    database_only: bool = False


class BackupPolicyIn(BaseModel):
    is_enabled: bool = False
    hour: int = Field(default=3, ge=0, le=23)
    minute: int = Field(default=30, ge=0, le=59)
    weekdays: list[int] = []
    include_profiles: bool = True
    include_containers: bool = False
    include_database: bool = True
    keep_daily: int = Field(default=7, ge=1, le=90)
    keep_weekly: int = Field(default=4, ge=0, le=52)


class BackupPolicyOut(BackupPolicyIn):
    model_config = ConfigDict(from_attributes=True)
    last_run_at: datetime | None = None
    last_result: str | None = None


class BackupStorageOut(BaseModel):
    path: str
    writable: bool
    # Liegt hier bereits ein Netzlaufwerk (NFS, CIFS) oder noch die lokale Platte?
    is_network: bool = False
    fstype: str = ""
    source: str = ""
    disk_total: int
    disk_free: int
    used_by_backups: int


class HostOut(BaseModel):
    cores: int
    memory_total: int
    memory_available: int
    disk_total: int
    disk_free: int
    docker_version: str = ""
    architecture: str = ""
    running_containers: int = 0
    # Ist Sysbox eingerichtet? Ohne gibt es keine Root-Arbeitsplätze.
    sysbox: bool = False


class HelpChapter(BaseModel):
    slug: str
    title: str
    section: str


class HelpPage(BaseModel):
    slug: str
    title: str
    markdown: str


class SettingsIn(BaseModel):
    # Optional, damit spaetere Einstellungen einzeln gesetzt werden koennen,
    # ohne die uebrigen mitzuschicken.
    auth_idle_minutes: int | None = None
    app_origins: list[str] | None = None
    # 0 heisst jeweils: keine Grenze.
    profile_quota_gb: int | None = None
    disk_floor_gb: int | None = None
    # Was ein Konto ohne jede Gruppe auf seinem Dashboard liest.
    ohne_gruppe_hinweis: str | None = Field(default=None, max_length=1000)
    # Zuhause und Ablage gelöschter Konten löschen, nach so vielen Tagen
    # (0 = sofort). Siehe konto_daten.py.
    konto_daten_loeschen: bool | None = None
    konto_daten_frist_tage: int | None = None
    # Größe eines geteilten Ordners, ab der Hinweise kommen (GB, 0 = keine).
    freigabe_gb: int | None = None
    # Gruppenlaufwerke für die ganze Anlage (settings_store.GRUPPENLAUFWERKE).
    gruppenlaufwerke: bool | None = None





class SkeletonDirIn(BaseModel):
    path: str = ""
    name: str
    # Leer heisst: im Skeleton des Workspace. Sonst im Teilbaum dieser
    # Anwendung.
    app: str = ""


class ImagePullIn(BaseModel):
    ref: str


class RecipeIn(BaseModel):
    name: str
    glyph: str = "▢"
    why: str = ""
    kind: str = "script"
    params: dict = {}
    # Leer heisst: aus kind und params erzeugen. Gefuellt heisst: so nehmen.
    script: str = ""


class RecipePreviewIn(BaseModel):
    kind: str
    params: dict = {}


class RecipeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    slug: str
    name: str
    glyph: str
    why: str
    kind: str
    params: dict
    script: str
    is_builtin: bool
    created_by: str | None


class SharedDirIn(BaseModel):
    path: str = ""
    name: str


class RegistryIn(BaseModel):
    url: str
    schema_version: str = "1.1"
    auto_update: bool = False


class RegistryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    url: str
    schema_version: str
    icon_url: str | None
    is_enabled: bool
    auto_update: bool
    last_fetched_at: datetime | None
    workspace_count: int
    fetch_error: str | None
    entry_count: int = 0
    imported_count: int = 0


class RegistryEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    sha: str
    friendly_name: str
    description: str
    categories: list
    architectures: list
    icon_url: str | None
    image_ref: str
    available_tags: list
    uncompressed_size_mb: int
    imported_template_id: uuid.UUID | None


class RegistryImportIn(BaseModel):
    sha: str
    # Leer heisst: die Fassung nehmen, die der Katalog vorschlaegt.
    tag: str | None = None
    cores: float = Field(default=2.0, gt=0, le=64)
    memory_bytes: int = Field(default=2 * 1024**3, gt=0)
