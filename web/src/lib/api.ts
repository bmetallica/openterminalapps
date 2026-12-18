/** Typisierter Zugriff auf die OTA-API. */

import type { Marke } from './branding'
import { anmeldePfad } from './routes'
import { t, tServer } from './i18n'

export type Me = {
  id: string
  username: string
  display_name: string | null
  is_admin: boolean
  permissions: string[]
  groups: string[]
  locale: string
  /** Selbst gewählt? Sonst gilt die Standardsprache der Anlage. */
  locale_gewaehlt?: boolean
  must_change_password: boolean
  /** Ist der zweite Faktor eingerichtet? Das Geheimnis selbst kommt nie hierher. */
  totp_enabled: boolean
  recovery_left: number
  /** Eine Gruppe verlangt den zweiten Faktor, er ist aber nicht eingerichtet. */
  must_setup_totp: boolean
  /** Gesetzt, wenn das Konto in keiner Gruppe ist: der Text fürs Dashboard. */
  ohne_gruppe_hinweis?: string | null
  /** Kommt IDE-AI in die eigenen Arbeitsplätze? */
  ide_ai?: boolean
}

export type App = {
  slug: string
  name: string
  /** Das Zeichen — Rückfall, wenn das Image kein Symbol mitbringt. */
  icon: string
  /**
   * Adresse des echten Symbols aus dem Paket, leer wenn es keins gibt.
   *
   * Bewusst eine Adresse und nicht das Bild selbst: Das Dashboard lädt die
   * Vorlagen alle 15 Sekunden neu, und ein Katalog mit sechzehn Symbolen als
   * Datenadressen wiegt 140 KB. So holt der Browser jedes Bild einmal.
   */
  icon_url: string
  registry_hint: string | null
  blocked_reason: string | null
  is_enabled: boolean
}

/** Ein Gruppenlaufwerk, wie es der angemeldete Mensch sieht. */
export type GroupDrive = {
  id: string
  name: string
}

/** Ein Konto, mit dem sich ein Ordner teilen lässt. */
export type Person = { id: string; username: string; anzeigename: string }

/** Ein geteilter Ordner (Kapitel 31): eigener oder mit mir geteilter. */
export type GeteilterOrdner = {
  id: string
  name: string
  /** Wo er im Arbeitsplatz liegt: /mnt/shares/<besitzer>/<name>. */
  pfad: string
  besitzer: Person
  eigen: boolean
  schreiben: boolean
  groesse: number
  gemessen_am: string | null
  ueber_grenze: boolean
  /** Nur bei eigenen. */
  empfaenger?: (Person & { schreiben: boolean })[]
}

export type FreigabenListe = {
  meine: GeteilterOrdner[]
  mit_mir: GeteilterOrdner[]
  /** 0: keine Grenze. */
  grenze_bytes: number
}

export type FreigabeHinweise = {
  grenze_bytes: number
  eigene: { id: string; name: string; groesse: number }[]
  /** Nur für die Verwaltung gefüllt. */
  verwaltung: { name: string; besitzer: string; groesse: number }[]
}

export type Template = {
  id: string
  slug: string
  friendly_name: string
  description: string
  icon: string
  categories: string[]
  /**
   * Welches Netzprofil gilt. `null` heisst: die Vorgabe der Anlage — Internet
   * ja, Firmennetz nein, Nachbarsitzung nein, Wirt nein.
   */
  net_profile_id: string | null
  /**
   * Welche Streaming-Maschine dieser Arbeitsplatz benutzt.
   *
   * `selkies` ist die Vorgabe — H.264 über WebRTC, der Weg von OTAs eigenem
   * Basisimage. `kasmvnc` bleibt für Images von Kasm nötig: Die bringen kein
   * Selkies mit, und ein Arbeitsplatz auf einem solchen Image bliebe sonst
   * schwarz.
   */
  stream_engine: 'kasmvnc' | 'selkies'
  /**
   * Die Arbeitsplatzklasse (Handbuch Kapitel 25). `root` heisst: root und
   * Docker im Container (unter Sysbox), und Beenden hält an, statt zu löschen.
   */
  klasse: 'standard' | 'root'
  /** Wie viel ein Root-Arbeitsplatz belegen darf (Container + Docker-Daten). */
  platz_grenze_gb: number
  mode: 'workspace' | 'single_app'
  image_ref: string
  cores: number
  memory_bytes: number
  x_res: number
  y_res: number
  idle_minutes: number
  idle_action: 'pause' | 'stop' | 'delete'
  persistence_scope: 'user' | 'template' | 'daten' | 'none'
  /** Nur bei „daten": Ordner aus dem gemeinsamen Zuhause. Leer = Vorgabe. */
  daten_ordner?: string[]
  rights: Record<string, boolean>
  /** Läuft bei jedem Sessionstart als Nutzer im Container. */
  start_script: string
  /** Pfade im Skeleton, die bei jedem Start überschreiben. */
  skeleton_enforce: string[]
  user_shelf: boolean
  group_shelf: boolean
  /** Geteilte Ordner unter /mnt/shares einhängen. */
  share_shelf?: boolean
  /** OTA-Git im Arbeitsplatz vorkonfigurieren (Kapitel 27). */
  git_vorkonfig?: boolean
  env: Record<string, string>
  is_enabled: boolean
  apps: App[]
  group_ids: string[]
  effective_cores: number | null
  effective_memory_bytes: number | null
  /** Nur in der Antwort auf das Speichern: was mit vorhandenen Containern geschah. */
  ressourcen_hinweis?: string | null
  /** Wie der angemeldete Mensch diesen Arbeitsplatz für sich nennt. `null`: wie die Vorlage. */
  eigener_name?: string | null
}

export type Stream = {
  app_slug: string
  display_num: number
  status: string
  url: string
  started_at?: string
}

export type Session = {
  id: string
  template_id: string
  template_name: string
  template_icon: string
  template_mode: string
  username: string
  /** `angehalten`: ein Root-Arbeitsplatz, der mit allem darin auf den nächsten Start wartet. */
  status: 'starting' | 'running' | 'paused' | 'stopped' | 'failed' | 'angehalten'
  cores: number
  memory_bytes: number
  started_at: string
  last_seen_at: string
  error: string | null
  url: string
  klasse: 'standard' | 'root'
  streams: Stream[]
  /**
   * Welche Streaming-Maschine überträgt: `kasmvnc` oder `selkies`.
   *
   * Der Viewer braucht das, weil Reconnect-Erkennung, Leerlaufuhr und
   * Zwischenablage gegen KasmVNCs Weboberfläche geschrieben sind — bei
   * Selkies gibt es die Elemente nicht, auf die sie zeigen.
   */
  stream_engine: 'kasmvnc' | 'selkies'
  /** Welches Netzprofil gilt — steht im Dashboard, damit die Wirkung kein Rätsel ist. */
  netzprofil: string
  netzstufe: NetzStufe
  /** Wie der Besitzer der Sitzung den Arbeitsplatz für sich nennt. */
  eigener_name?: string | null
}

export type MyStorage = {
  bytes: number
  quota_bytes: number
  /** null, wenn kein Kontingent gesetzt ist. */
  percent: number | null
  level: 'in Ordnung' | 'knapp' | 'voll' | 'ohne Grenze' | 'unbekannt'
}

export type Group = {
  id: string
  name: string
  slug: string
  priority: number
  permissions: string[]
  member_count: number
  is_system: boolean
  /** Mitglieder ohne zweiten Faktor können keinen Arbeitsplatz starten. */
  require_totp: boolean
  /** Bekommt die Gruppe ein Gruppenlaufwerk? */
  laufwerk?: boolean
  /** Verzeichnisgruppen, aus denen diese Gruppe Mitglieder bezieht. */
  ldap_gruppen: string[]
  /** Nach dem Speichern einer geänderten Kopplung: was der Abgleich ergab. */
  abgleich?: VerzeichnisAbgleich | null
}

/** Ein Lauf des Verzeichnisabgleichs. `gruppen`: je Gruppe [dazu, weg]. */
export type VerzeichnisAbgleich = {
  zeit?: string
  ok: boolean
  anlass?: string
  konten?: number
  geaendert?: number
  gruppen?: Record<string, [number, number]>
  deaktiviert?: string[]
  fehler?: string | null
}

export type VerzeichnisGruppen = {
  eingerichtet: boolean
  gruppen_dn?: string
  form?: string
  filter?: string
  gruppen: string[]
}

export type KopplungVorschau = {
  im_verzeichnis: number
  dazu: string[]
  weg: string[]
  noch_nie_angemeldet: string[]
}

export type User = {
  id: string
  username: string
  display_name: string | null
  email: string | null
  is_active: boolean
  is_locked: boolean
  auth_provider: string
  last_login_at: string | null
  group_ids: string[]
  /** Davon von Hand vergeben — nur diese ändert die Verwaltung. */
  hand_group_ids: string[]
  /** Davon aus dem Verzeichnis — ändert nur das Verzeichnis. */
  verzeichnis_group_ids: string[]
}

/** Was ein Konto in OTA hat — vor dem Verknüpfen angezeigt. */
export type KontoBericht = {
  id: string
  username: string
  angelegt: string | null
  letzte_anmeldung: string | null
  sitzungen: number
  laufend: number
  is_admin: boolean
}

/** Ein Konto aus dem Verzeichnis, das sich einem OTA-Konto zuordnen lässt. */
export type Domaenenkonto = {
  sub: string
  username: string
  name: string | null
  email: string | null
  aktiv: boolean
  /** Das Konto, das OTA bei seiner ersten Anmeldung angelegt hat. Es verschwindet. */
  ota_konto: KontoBericht | null
  ist_ziel: boolean
}

/** Softwaremonitoring (api/ota/software.py). */
export type SoftwareOrt = {
  session_id: string
  user: string
  vorlage: string
  klasse: string
  status: string
}
export type SoftwareAnwendung = {
  name: string
  titel: string
  quelle: string
  frei: boolean
  erstmals: string
}
export type SoftwareMeldung = {
  name: string
  titel: string
  quelle: string
  erstmals: string
  orte: (SoftwareOrt & { erstmals: string })[]
}
export type SoftwareStand = {
  letzte: { zeit: string; ok: boolean; anlass: string; container?: number; fehler?: string | string[] } | null
  intervall_minuten: number
  arbeitsplaetze: (SoftwareOrt & { zuletzt: string; anwendungen: SoftwareAnwendung[] })[]
  meldungen: SoftwareMeldung[]
  whitelist: { name: string; titel: string; quelle: string; von: string; am: string }[]
}

/** Ein Modell, das IDE-AI anbietet (api/ota/ide_ai.py). */
export type IdeAiModell = { id: string; titel: string; kontext: number; max_tokens: number }

/** Einstellungen → IDE-AI (api/ota/ide_ai.py, Handbuch Kapitel 28). */
export type IdeAiStand = {
  an: boolean
  url: string
  api_key_gesetzt: boolean
  gruppen: string[]
  modelle: IdeAiModell[]
  standard: string
  autocomplete: string
  temperatur: number | null
  werkzeuge: boolean
  zeitlimit: number
  regeln: string
  ohne_proxy: boolean
  /** Name und Kürzel des Servers oben. */
  name: string
  kuerzel: string
  /** Weitere KI-Server — wirken nur mit dem Durchgang. */
  weitere: IdeAiWeiterer[]
  /** Der KI-Durchgang (ota-ki) und die Nutzungsstatistik. */
  durchgang: boolean
  statistik: boolean
  frist_roh: number
  frist_stunden: number
  /** Neueste Fassungen in der Paketquelle; leer, wenn sie dort fehlen. */
  fassungen: { vscode?: string; jetbrains?: string }
  /** Nur zum Lesen. */
  ki_url: string
  durchgang_aktiv: boolean
  modelle_alle: { id: string; titel: string; server: string }[]
  /** Externe Dienste am zweiten Eingang des Durchgangs (ohne Schlüssel). */
  extern: { kuerzel: string; name: string; kopf: boolean; am: string }[]
  /** Am Host veröffentlichter Port, leer = nicht veröffentlicht. */
  extern_port: string
}

/** Ein weiterer KI-Server. Der Schlüssel kommt nie zurück. */
export type IdeAiWeiterer = {
  name: string
  kuerzel: string
  url: string
  modelle: IdeAiModell[]
  /** Wer ihn zusätzlich bekommt (Gruppenkennungen). Leer: alle. */
  gruppen: string[]
  api_key_gesetzt?: boolean
}

/** Verwaltung → KI-Nutzung (api/ota/ki_statistik.py). */
export type KiVerlauf = { schritt: number; quelle: string; reihen: Record<string, [string, number, number][]> }
export type KiNutzer = {
  user_id: string; name: string; anzeigename: string; bekannt: boolean
  anfragen: number; fehler: number; verbindungen: number; ein: number; aus: number
  dauer_mittel_ms: number; arbeitsplaetze: number; modell: string; zuletzt: string; funken: number[]
}
export type KiUebersicht = {
  von: string; bis: string; nutzer: KiNutzer[]; verlauf: KiVerlauf
  summe: { anfragen: number; fehler: number; verbindungen: number; ein: number; aus: number }
  statistik: boolean; durchgang: boolean; frist_roh: number; frist_stunden: number
}
export type KiAnteil = { anfragen: number; tokens: number }
export type KiBenannt = KiAnteil & { name: string }
/** Die Übersicht ohne Namen: Menschen und Arbeitsplätze nur als Grössen. */
/** Die Auswahl der Seite KI-Nutzung; `undefined` heisst „alle“. */
export type KiFilter = { modell?: string; anwendung?: string; quelle?: string }
export type KiAuswahl = {
  modelle: string[]; anwendungen: { werkzeug: string; name: string }[]
  quellen: { quelle: string; name: string }[]
}
/** Mit Filter und weniger als `mindestens` Menschen darin: nur der Hinweis. */
export type KiAnonymZuWenige = {
  von: string; bis: string; mindestens: number; gefiltert: true; zu_wenige: true; auswahl: KiAuswahl
  statistik: boolean; durchgang: boolean; frist_roh: number; frist_stunden: number
}
export type KiAnonym = {
  gefiltert: boolean; zu_wenige: false; auswahl: KiAuswahl
  anwendungen: (KiBenannt & { titel: string })[]
  von: string; bis: string; mindestens: number; verlauf: KiVerlauf
  summe: { anfragen: number; fehler: number; verbindungen: number; ein: number; aus: number
    dauer_mittel_ms: number; personen: number; arbeitsplaetze: number }
  personen: KiAnteil[]; arbeitsplaetze: KiAnteil[]; nicht_zuzuordnen: KiAnteil
  vorlagen: KiBenannt[]; modelle: KiBenannt[]; server: KiBenannt[]; tageszeit: KiAnteil[]
  statistik: boolean; durchgang: boolean; frist_roh: number; frist_stunden: number
}
export type KiAuskunft = { merkmal: string; vorgang: string; bis: string; grund: string }
export type DsgvoHinweis = {
  aktiv: boolean; sichtbar: boolean; darf_schreiben: boolean; text: string; geaendert_am: string | null
  werte: { frist_roh: number; frist_stunden: number; statistik: boolean; durchgang: boolean }
}
export type KiNutzerDetail = {
  von: string; bis: string
  nutzer: { user_id: string; name: string; anzeigename: string }
  arbeitsplaetze: { template_id: string; name: string; anfragen: number; fehler: number; verbindungen: number
    ein: number; aus: number; dauer_mittel_ms: number; zuletzt: string }[]
  modelle: { server: string; modell: string; anfragen: number; ein: number; aus: number }[]
  werkzeuge: { werkzeug: string; name?: string; anfragen: number }[]
  verlauf: KiVerlauf
  frist_roh: number
}
export type KiStatus = {
  durchgang: boolean; statistik: boolean; aktiv: boolean; fehler?: string
  /** Was ota-ki über sich meldet (alle zehn Sekunden). */
  lage?: { zeit?: string; anfragen?: number; verbindungen?: number; abgefangen?: number; fehler?: number }
  firewall?: { bereit?: boolean; ziele?: { ip: string; port: number }[]; fehler?: string }
}

/** Was der KI-Server anbietet. `kontext` nur, wenn er es verrät. */
export type IdeAiServerModell = { id: string; titel: string; beschreibung: string; kontext: number | null }

/** Einstellungen → KI-Werkzeuge → opencode (api/ota/opencode.py, Kapitel 38). */
export type OpencodeStand = {
  an: boolean
  gruppen: string[]
  standard: string
  klein: string
  prompt: string
  /** Gruppenkennung → Text */
  prompt_gruppen: Record<string, string>
  zusatz: string
  /** Weitere MCP-Server; die Schlüssel kommen nie zurück, nur `schluessel_gesetzt`. */
  mcp: OpencodeMcp[]
  /** Fassung von ota-opencode in der Paketquelle; leer, wenn sie fehlt. */
  fassung: string
  ki_url: string
  modelle: { id: string; titel: string }[]
  ki_standard: string
  prompt_warnung_tokens: number
  gruppen_namen: Record<string, string>
}

/** Ein weiterer MCP-Server für opencode (api/ota/opencode.py, Kapitel 38). */
export type OpencodeMcp = {
  name: string
  typ: 'entfernt' | 'lokal'
  an: boolean
  /** Leer: alle, die opencode bekommen. Sonst nur diese Gruppen; Admins immer. */
  gruppen: string[]
  url?: string
  kopf?: string
  praefix?: string
  freigeben?: boolean
  befehl?: string[]
  variable?: string
  schluessel_gesetzt?: boolean
  /** Nur beim Speichern, und nur wenn geändert: '' entfernt ihn. */
  schluessel?: string
}

export type OpencodeVorschau = { berechtigt: boolean; config: string; anweisungen: string; tokens_geschaetzt: number }

/** Eine gekoppelte Erweiterung (api/ota/erweiterungen.py, Kapitel 39). */
export type Erweiterung = {
  slug: string
  name: string
  adresse: string
  an: boolean
  gruppen: string[]
  prompt_an: boolean
  stand: string
  version: string
  beschreibung: string
  /** JSON-Schema des Formulars, das die Erweiterung mitbringt. */
  konfiguration_schema: { properties?: Record<string, ErweiterungFeld> }
  ansichten: { ort: string; titel: string; pfad: string }[]
  liefert: string[]
  pfade: string[]
  zuletzt_gesund: string | null
}

export type ErweiterungFeld = {
  type: 'string' | 'integer' | 'number' | 'boolean'
  title?: string
  description?: string
  minimum?: number
  maximum?: number
  enum?: string[]
  'x-geheim'?: boolean
}

/** Eine Ansicht einer Erweiterung, die OTA einbettet (Mein Konto, ⋯-Menü). */
export type ErweiterungAnsicht = { slug: string; name: string; ort: 'konto' | 'arbeitsplatz'; titel: string; url: string }

/** Einstellungen → Git (api/ota/git.py). */
export type GitStand = {
  an: boolean
  domain: string
  gruppen: string[]
  ota_url: string
  dienst: { container: string; gesund?: string | null; bild?: string }
  dns: string
  konten: number
  gesperrt: number
  tokens: number
  /** Branch-Schutz als Vorgabe für jedes Repository (einmal je Repository). */
  branchschutz: GitBranchschutz
  /** Wie viele Repositories ihn schon bekommen haben. */
  branchschutz_repos: number
  ergebnis?: unknown
}

export type GitBranchschutz = { an: boolean; freigaben: number; fuer_admins: boolean }

/** KI-Sicherheit (Handbuch Kapitel 41): Schutz vor Prompt Injection im KI-Durchgang. */
export type KiSicherheitEinstellungen = {
  an: boolean
  unsichtbar: boolean
  muster: boolean
  modell_an: boolean
  modell: string
  umfang: 'alle' | 'auffaellig'
  betriebsart: 'beobachten' | 'warnen' | 'sperren'
  zeitlimit: number
  /** Fallberichte: Ausschnitt um die Fundstelle, Werkzeug, Quelle (ab Werk aus). */
  fallberichte: boolean
  fallbericht_tage: number
}
export type KiSicherheitStand = KiSicherheitEinstellungen & {
  modelle: { id: string; titel: string; server: string }[]
  durchgang: boolean
  aktiv: boolean
  frist_tage: number
  fallbericht_tage_max: number
}
/** Ein Fallbericht in der Liste: ohne Inhalt. */
export type KiFall = {
  id: string
  stunde: string
  herkunft: string
  anwendung: string
  stufe: string
  quelle_art: string
  werkzeug: string
  typen: string[]
  aktion: string
  eingesehen: number
}
/** Ein geöffneter Fallbericht: nur mit Begründung, steht im Protokoll. */
export type KiFallVoll = Omit<KiFall, 'stunde'> & {
  zeit: string
  quelle: string
  laenge: number
  auszuege: { typ: string; text: string }[]
}
export type KiSicherheitProbe = { ms: number; urteil: boolean | null; richtig: boolean; fehler: string | null; antwort: string }
export type KiSicherheitTest = { modell: string; ok: boolean; angriff: KiSicherheitProbe; harmlos: KiSicherheitProbe }
export type KiSicherheitStatistik = {
  tage: number
  seit: string | null
  geprueft: Record<string, number>
  modell_geprueft: number
  faelle: { stufe: string; typ: string; aktionen: Record<string, number>; summe: number }[]
  summe_faelle: number
  /** Ein Fall je auffälligem Inhalt, nach Aktion. */
  faelle_nach_aktion: Record<string, number>
  /** Treffer je Typ: ein Inhalt kann mehrere Typen treffen. */
  summe_treffer: number
  verlauf: { tag: string; geprueft: number; faelle: number; gesperrt: number }[]
  anwendungen: { name: string; faelle: number }[]
  herkunft: { name: string; faelle: number }[]
  /** Fälle nach dem Werkzeug, dessen Ergebnis auffiel. */
  werkzeuge: { name: string; faelle: number }[]
  fehler: Record<string, number>
  hinweise: Record<string, number>
  lage: { an?: boolean; im_hintergrund?: number; gemerkt?: number }
}

export type Permission = { key: string; text: string }

/** Was eine Sitzung im Netz darf. Durchgesetzt wird es im Router, nicht hier. */
export type NetzRegel = {
  /** IP, CIDR oder Name. Ein Name wird freigegeben, sobald der eigene Resolver ihn beantwortet. */
  ziel: string
  /** "443", "80,443", "8080-8090" oder "*" */
  ports: string
  protokoll: 'tcp' | 'udp' | 'beide'
  /** Pflicht. Eine Freigabe ohne Begründung entfernt später niemand mehr. */
  notiz: string
}

export type NetzStufe = 'abgeschottet' | 'internet' | 'aus'

/**
 * Eine Zeile des Grundregelsatzes: was **jede** Sitzung erreichen darf, damit
 * OTA funktioniert. Abgeleitet aus der Umgebung und dem Aufbau — hier zu
 * sehen, aber nicht zu ändern.
 */
export type Grundregel = {
  ziel: string
  ports: string
  protokoll: string
  herkunft: string
  grund: string
}

export type NetzProfil = {
  id: string
  name: string
  description: string
  stufe: NetzStufe
  regeln: NetzRegel[]
  begruendung: string
  in_benutzung: number
}

/** Eine Portfreigabe über den Wirt — die „+ NAT"-Funktion. */
export type NetzFreigabe = {
  id: string
  user_id: string
  template_id: string
  user: string
  template: string
  aussen: number
  innen: number
  protokoll: string
  notiz: string
  expires_at: string | null
  abgelaufen: boolean
  /** Greift sie gerade? Ohne laufenden Arbeitsplatz wartet sie auf den nächsten Start. */
  aktiv: boolean
}

/** Eine Zeile der Netzübersicht: wer arbeitet gerade unter welcher Adresse. */
export type NetzZeile = {
  session_id: string
  user_id: string
  template_id: string
  user: string
  template: string
  subnetz: string
  adresse: string
  stufe: NetzStufe
  profil: string
  bytes: number
  verworfen: number
  forwards: NetzFreigabe[]
}

export type GlobalSettings = {
  auth_idle_minutes: number
  auth_idle_steps: number[]
  /** 0 heisst jeweils: keine Grenze. */
  profile_quota_gb: number
  disk_floor_gb: number
  /** Wohin Web-Anwendungen ihre Anmeldung schicken dürfen. Leer: nirgends. */
  app_origins: string[]
  /** Was ein Konto ohne jede Gruppe auf seinem Dashboard liest. */
  ohne_gruppe_hinweis: string
  /** Zuhause und Ablage gelöschter Konten löschen, nach so vielen Tagen (0 = sofort). */
  konto_daten_loeschen: boolean
  konto_daten_frist_tage: number
  /** Ab welcher Größe ein geteilter Ordner Hinweise auslöst (GB, 0 = keine Grenze). */
  freigabe_gb: number
  freigabe_stufen: number[]
  /** Gruppenlaufwerke für die ganze Anlage. */
  gruppenlaufwerke: boolean
}

/** Ein Programm, wie es im Image gefunden wurde. */
export type DiscoveredApp = {
  slug: string
  name: string
  icon: string
  /**
   * Das Symbol als Datenadresse — hier **doch** das Bild selbst.
   *
   * Beim Durchsehen ist das richtig: Die Liste wird einmal geholt, das Bild
   * ist noch nirgends gespeichert und hat deshalb auch keine Adresse. Erst
   * beim Speichern wandert es in den Katalog, und ab da gibt es `icon_url`.
   */
  icon_data: string
  exec_cmd: string
  exec_args: string
  categories: string[]
  /** Braucht ein Terminal um sich herum — startet sonst auf leerem Bildschirm. */
  needs_terminal: boolean
  binary: string
  /** Steht schon im Katalog dieses Workspace? */
  in_catalog: boolean
  is_enabled: boolean
  fixed_display: number | null
  /** Leer heisst: für alle sichtbar, die den Arbeitsplatz sehen. */
  group_ids: string[]
  /** null heisst: die Auflösung des Arbeitsplatzes. */
  x_res: number | null
  y_res: number | null
  /** Im Katalog, aber im Image nicht mehr vorhanden. */
  missing: boolean
}

/** Was das Image über einen Paketnamen weiss. */
export type Registry = {
  id: string
  name: string
  url: string
  schema_version: string
  icon_url: string | null
  is_enabled: boolean
  auto_update: boolean
  last_fetched_at: string | null
  workspace_count: number
  fetch_error: string | null
  entry_count: number
  imported_count: number
}

export type RegistryEntry = {
  sha: string
  friendly_name: string
  description: string
  categories: string[]
  architectures: string[]
  icon_url: string | null
  image_ref: string
  available_tags: string[]
  uncompressed_size_mb: number
  /** Gesetzt, sobald daraus eine Vorlage entstanden ist. */
  imported_template_id: string | null
}

export type TotpSetup = { secret: string; uri: string; qr_svg: string }

export type RecipeKind = 'apt_repo' | 'deb_url' | 'tarball' | 'appimage' | 'script'

export type Recipe = {
  id: string
  slug: string
  name: string
  glyph: string
  why: string
  kind: RecipeKind
  params: Record<string, unknown>
  script: string
  /** Mitgeliefert: nicht änderbar, aber kopierbar. */
  is_builtin: boolean
  created_by: string | null
}

export type SharedEntry = {
  name: string
  is_dir: boolean
  size_bytes: number
  /** Unix-Zeit in Sekunden. */
  modified: number
}

/** Ein Skript, das je Nutzer genau einmal läuft. */
export type OnceScript = {
  id: string
  name: string
  body: string
  is_enabled: boolean
  sort_order: number
  created_at: string
  ran_count: number
  failed: { username: string; ran_at: string; exit_code: number; output: string }[]
  /** Alle Läufe, neueste zuerst (höchstens 100). */
  laeufe?: { username: string; ran_at: string; exit_code: number; output: string }[]
}

export type OnceScriptIn = {
  name: string
  body: string
  is_enabled: boolean
  sort_order: number
}

/** Zustand des Identity Providers (auth-roadmap.md, Etappe A). */
export type KeycloakStatus = {
  betriebsart: string
  adresse: string
  realm: string
  erreichbar: boolean
  fehler: string | null
  version: string | null
  faehigkeiten: Record<string, boolean>
}

/** Die Verzeichnisanbindung, wie Keycloak sie führt. */
export type KcVerzeichnis = {
  eingerichtet: boolean
  server_uri?: string
  base_dn?: string
  bind_dn?: string
  user_filter?: string
  login_attribute?: string
  kind?: string
  hat_kennwort?: boolean
  is_enabled?: boolean
}

export type KcVerzeichnisIn = {
  server_uri: string
  base_dn: string
  bind_dn: string
  bind_password: string
  user_filter: string
  login_attribute: string
  kind: string
  is_enabled: boolean
}

/** Eine fremde Web-Anwendung im Katalog. */
export type WebApp = {
  id: string
  slug: string
  name: string
  description: string
  icon: string
  url: string
  redirect_uri: string
  client_id: string
  is_enabled: boolean
  sort_order: number
  group_ids: string[]
  /** Jeder Angemeldete darf hinein. Sonst nur die Gruppen — ohne Gruppe niemand. */
  fuer_alle: boolean
  /** Von OTA selbst geführt, z. B. "git" — im Katalog nicht änderbar. */
  verwaltet?: string | null
  /** Nur beim Anlegen gefüllt — danach steht es allein in Keycloak. */
  client_secret: string | null
}

export type WebAppIn = {
  name: string
  slug?: string
  description: string
  icon: string
  url: string
  redirect_uri: string
  is_enabled: boolean
  sort_order: number
  group_ids?: string[] | null
  fuer_alle?: boolean | null
}

export type SharedListing = {
  path: string
  entries: SharedEntry[]
  total_bytes: number
}

export type HostImage = {
  ref: string
  size_bytes: number
  /** 'ota' = selbst gebaut, 'kasm' = gehört dem anderen System, 'fremd' = sonst. */
  origin: 'ota' | 'kasm' | 'fremd'
  used_by: string[]
}

export type PullJob = {
  id: string
  ref: string
  status: 'running' | 'ok' | 'failed'
  detail: string
  size_bytes: number
}

export type PackageCheck = {
  name: string
  available: boolean
  candidate: string
  /** Vorhanden, aber nur als Verweis auf ein Snap — im Container nutzlos. */
  snap_stub: boolean
  suggestions: string[]
}

export type Build = {
  id: string
  version: number
  base_image: string
  apt_packages: string[]
  vscode_extensions: string[]
  setup_script: string
  start_command: string
  comment: string
  status: 'queued' | 'building' | 'ok' | 'failed'
  log: string
  image_ref: string | null
  size_bytes: number
  is_current: boolean
  built_by: string | null
  started_at: string
  finished_at: string | null
}

export type FreezePreview = {
  aenderungen: { art: string; pfad: string; geheimnis: boolean }[]
  gesamt: number
  gekuerzt: boolean
  uebersprungen: number
  geheimnisse: string[]
  /** Wird vor dem Einfrieren aus dem Container entfernt. */
  entfernt: string[]
  session_id: string
}


export type SkeletonEntry = {
  name: string
  pfad: string
  verzeichnis: boolean
  bytes: number
}

export type HelpChapter = { slug: string; title: string; section: string }
export type HelpPage = { slug: string; title: string; markdown: string }

export type AdminSession = {
  id: string
  username: string
  template_name: string
  template_icon: string
  status: string
  cores: number
  memory_bytes: number
  started_at: string
  last_seen_at: string
  app_count: number
}

/** Ein Arbeitsplatz in der Liste unter Betrieb — laufend oder angehalten. */
export type Arbeitsplatz = {
  id: string
  username: string
  display_name: string
  template_name: string
  eigener_name: string | null
  template_icon: string
  template_slug: string
  klasse: 'standard' | 'root'
  platz_grenze_gb: number
  status: string
  hat_container: boolean
  started_at: string
  last_seen_at: string
  ended_at: string | null
  end_reason: string | null
  fehler?: string | null
  cores: number
  memory_bytes: number
  app_count: number
}

export type Platz = { schicht?: number; docker?: number; gesamt: number | null }

export type NewsBeitrag = {
  id: string
  titel: string
  text: string
  angeheftet: boolean
  /** Steht immer oben, rot umrandet; jeder bestätigt ihn mit „Gelesen“. */
  wichtig: boolean
  entwurf: boolean
  autor: string
  /** Wann dieser Mensch den wichtigen Beitrag bestätigt hat. */
  bestaetigt_am: string | null
  erstellt_am: string
  geaendert_am: string
  veroeffentlicht_am: string | null
  /** Eine Umfrage im Beitrag, sonst null. */
  umfrage?: Umfrage | null
}
export type NewsIn = Pick<NewsBeitrag, 'titel' | 'text' | 'angeheftet' | 'wichtig' | 'entwurf'> & {
  umfrage?: UmfrageIn | null
}

/** Eine Frage einer Umfrage: eigene Antwortmöglichkeiten oder Freitext. */
export type UmfrageFrage = {
  id?: string
  text: string
  art: 'auswahl' | 'freitext'
  optionen: string[]
  mehrfach: boolean
}
export type UmfrageIn = {
  tag: string
  fragen: UmfrageFrage[]
  ende_am: string | null
  geschlossen: boolean
}
/** Je Frage: Nummern der gewählten Möglichkeiten oder der Freitext. */
export type UmfrageAntworten = Record<string, number[] | string>
export type Umfrage = UmfrageIn & {
  id: string
  offen: boolean
  /** Die eigene Antwort, nur für den Menschen selbst. */
  meine: UmfrageAntworten | null
  /** Nur für die Verwaltung. */
  teilnahmen?: number
}
export type UmfrageTag = { tag: string; umfragen: number; antworten: number }
export type UmfrageErgebnis = {
  tag: string
  umfragen: {
    id: string
    titel: string
    news_id: string | null
    offen: boolean
    teilnahmen: number
    fragen: {
      id: string
      text: string
      art: 'auswahl' | 'freitext'
      mehrfach: boolean
      beantwortet: number
      optionen?: { text: string; anzahl: number; prozent: number }[]
      texte?: string[]
    }[]
  }[]
}

/** Wie weit ein laufender Start ist (GET /sessions/fortschritt). */
export type StartStand = {
  aktiv: true
  art: 'neu' | 'fortsetzen'
  schritte: string[]
  schritt: string
  anteil: number
  sekunden: number
}

/* Live-Auslastung (Betrieb → Arbeitsplätze). `null` heisst: noch keine zweite
   Messung, aus der sich eine Rate bilden liesse. */
export type Auslastung = {
  kerne: number | null
  kerne_deckel: number | null
  kerne_gewicht: number | null
  gedrosselt: number | null
  speicher: number
  speicher_grenze: number | null
  prozesse: number
  rx: number | null
  tx: number | null
}
export type WirtAuslastung = {
  kerne: number
  kerne_belegt: number | null
  last: number | null
  speicher: number
  speicher_frei: number
}

export type AuditEntry = {
  ts: string
  actor: string | null
  action: string
  object_type: string | null
  object_id: string | null
  ip: string | null
  detail: Record<string, unknown>
}

export type Backup = {
  id: string
  kind: 'profile' | 'container' | 'database'
  username: string | null
  template_slug: string | null
  path: string | null
  size_bytes: number
  file_count: number
  status: 'running' | 'ok' | 'failed'
  error: string | null
  log: string
  trigger: 'manual' | 'schedule' | 'pre_restore'
  actor: string | null
  started_at: string
  finished_at: string | null
}

export type BackupPolicy = {
  is_enabled: boolean
  hour: number
  minute: number
  weekdays: number[]
  include_profiles: boolean
  include_containers: boolean
  include_database: boolean
  keep_daily: number
  keep_weekly: number
  last_run_at?: string | null
  last_result?: string | null
}

export type BackupStorage = {
  path: string
  writable: boolean
  is_network: boolean
  fstype: string
  source: string
  disk_total: number
  disk_free: number
  used_by_backups: number
}

export type Host = {
  cores: number
  memory_total: number
  memory_available: number
  disk_total: number
  disk_free: number
  docker_version: string
  architecture: string
  running_containers: number
  /** Ist Sysbox eingerichtet? Ohne gibt es keine Root-Arbeitsplätze. */
  sysbox: boolean
}

export type Allocation = {
  user_id: string
  username: string
  cores: number
  memory_bytes: number
  cores_from: string
  memory_from: string
  has_own_override: boolean
}

// ------------------------------------------------- Paketquellen (Kapitel 26)
export type KontoArt = {
  art: 'lokal' | 'zentral' | 'verzeichnis'; notfall: boolean; verwaltung?: string
}
export type RepoModus = 'aus' | 'zuerst' | 'nur'
export type SelkiesStand = {
  im_image: string; in_quelle: string; anwendbar: boolean; fehler?: string; modus?: string
}
export type RepoEinstellungen = {
  modus: RepoModus; bau_snapshot: string; alter_gelb: number; alter_rot: number
}
export type RepoAuftrag = {
  art: string; laeuft: boolean; protokoll?: string
  start: string | null; ende: string | null; ergebnis: string
}
export type RepoSpiegel = {
  name: string; quelle: string; pakete: number; angelegt: boolean; aktuell: string
}
export type RepoSnapshot = { zeit: string; notiz: string; von: string; teile: string[] }
export type RepoStatus = {
  filter: string; vollspiegel: boolean; spiegel: RepoSpiegel[]
  eigene_pakete: number; schluessel: string; belegt: number; frei: number
  letzter_abgleich: { zeit: string; spiegel: Record<string, number> } | null
  auftrag: RepoAuftrag; veroeffentlicht: string[]
  snapshots: Record<string, RepoSnapshot>
  dateien: { pfad: string; groesse: number }[]
}
export type RepoUebersicht = {
  aktiv: boolean; spiegel?: boolean; erreichbar?: boolean; fehler?: string
  status?: RepoStatus; alter_tage?: number | null
  einstellungen: RepoEinstellungen
}
export type RepoPaket = {
  schluessel: string; name: string; version: string; arch: string
  groesse?: number; sha256?: string; von?: string; zeit?: string
}
export type RepoKurz = {
  aktiv: boolean; spiegel?: boolean; erreichbar?: boolean; alter_tage?: number | null; gelb?: number; rot?: number
}

/** Fehler mit der Meldung, die die API geliefert hat — nicht "Fehler 500". */
export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

/* Meldungen des Servers laufen durch dieselbe Übersetzung wie die Oberfläche.
   Das geht auf, weil der deutsche Satz der Schlüssel ist: Was im Wörterbuch
   steht, erscheint übersetzt; alles andere bleibt, wie der Server es sagt. */
/* Läuft die Anmeldung ab (Frist in Einstellungen → Anmeldung, oder Keycloak
   beendet die Sitzung), antwortet die API mit 401. Bis zum 2026-11-02 zeigte
   die Oberfläche das nur als Fehler, bis jemand neu lud. Jetzt geht es sofort
   zur Anmeldung — aber nur, wenn vorher jemand angemeldet war, und nie für
   die Anmeldung selbst (/auth/…): Dort heisst 401 „falsches Passwort“ oder
   „noch nicht angemeldet“. */
let angemeldet = false
let weiterleitung = false
export function alsAngemeldet(ja: boolean): void { angemeldet = ja }

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch(`/api${path}`, {
      credentials: 'same-origin',
      // Bei FormData setzt der Browser den Content-Type samt Grenzmarke
      // selbst. Einen eigenen zu setzen macht die Übertragung unbrauchbar.
      headers: init.body && !(init.body instanceof FormData)
        ? { 'Content-Type': 'application/json' } : undefined,
      ...init,
    })
  } catch {
    throw new ApiError(0, t('Keine Verbindung zum Server. Läuft OTA noch?'))
  }

  if (res.status === 401 && angemeldet && !path.startsWith('/auth/') && !weiterleitung) {
    weiterleitung = true
    window.location.replace(anmeldePfad())
  }
  if (res.status === 204) return undefined as T

  const text = await res.text()
  let data: unknown = null
  try { data = text ? JSON.parse(text) : null } catch { /* kein JSON */ }

  if (!res.ok) {
    const detail =
      (data && typeof data === 'object' && 'detail' in data && typeof data.detail === 'string')
        ? data.detail
        : t('Unerwarteter Fehler ({code})', { code: res.status })
    throw new ApiError(res.status, tServer(detail))
  }
  return data as T
}

/** Eine Datei herunterladen statt JSON lesen — mit denselben Fehlermeldungen. */
async function herunterladen(path: string, body?: unknown): Promise<{ blob: Blob; datei: string }> {
  let res: Response
  try {
    res = await fetch(`/api${path}`, body === undefined ? { credentials: 'same-origin' } : {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, t('Keine Verbindung zum Server. Läuft OTA noch?'))
  }
  if (!res.ok) {
    let detail = t('Unerwarteter Fehler ({code})', { code: res.status })
    try {
      const d = await res.json()
      if (d && typeof d.detail === 'string') detail = tServer(d.detail)
    } catch { /* kein JSON */ }
    throw new ApiError(res.status, detail)
  }
  const kopf = res.headers.get('content-disposition') || ''
  const datei = /filename="([^"]+)"/.exec(kopf)?.[1] || 'download'
  return { blob: await res.blob(), datei }
}

/** Datenschutz (Kapitel 42): Lagebild, Berechtigungen, Prüfprotokoll, Auskunft. */
export type DsPunkt = { id: string; an: boolean; werte: Record<string, any> }
export type DsLage = { punkte: DsPunkt[]; hinweise: string[] }
export type DsRechte = {
  gruppen: { name: string; beschreibung: string; system: boolean; rechte: string[];
    mitglieder: { name: string; konto: string; aktiv: boolean }[] }[]
  je_recht: { recht: string; anzahl: number }[]
}
export type DsEintrag = { ts: string; wer: string | null; aktion: string; objekt_art: string | null;
  objekt: string | null; ip: string | null; detail: Record<string, any>; konto: string | null }
export type DsProtokoll = { gesamt: number; seite: number; je_seite: number; eintraege: DsEintrag[] }
export type DsPerson = { id: string; konto: string; name: string; email: string; aktiv: boolean }
export type DsFilter = { von?: string; bis?: string; art?: string; wer?: string; person?: string }
function dsQuery(f: DsFilter): string {
  return Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join('&')
}

export type GitGeheimnisseEinstellungen = { an: boolean; betriebsart: 'beobachten' | 'warnen' | 'sperren'; uebergehen: boolean }
export type GitGeheimnisseStand = GitGeheimnisseEinstellungen & {
  git_an: boolean
  frist_tage: number
  abgleich?: { pushes?: number; verweise?: number; repos?: number; laeuft?: boolean; fehler?: string }
}
export type GitGeheimnisseStatistik = GitGeheimnisseStand & {
  tage: number
  seit: string | null
  geprueft: number
  faelle: number
  nach_aktion: Record<string, number>
  gekuerzt: number
  treffer: { typ: string; anzahl: number }[]
  summe_treffer: number
  verlauf: { tag: string; geprueft: number; faelle: number; gesperrt: number }[]
}

export type SyslogEinstellungen = {
  an: boolean
  host: string
  port: number
  protokoll: 'udp' | 'tcp' | 'tls'
  rahmung: 'laenge' | 'zeilenumbruch'
  ca: string
  facility: string
  absender: string
  umfang: 'alle' | 'ohne_alltag'
}
export type SyslogStand = SyslogEinstellungen & {
  lage: { gesendet: number; zuletzt: string | null; fehler: string | null; fehler_seit: string | null }
  rueckstand: number
  facilities: string[]
}
export type SyslogTest = { ok: boolean; ms: number; fehler?: string; udp?: boolean }

export const api = {
  login: (username: string, password: string, totp?: string) =>
    call<Me>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password, totp }) }),
  logout: () => call<void>('/auth/logout', { method: 'POST' }),
  /** Für /login: Gibt es noch lokale Konten außer dem Notfallkonto? */
  anmeldung: () => call<{ lokale_konten: boolean }>('/auth/anmeldung'),
  /** Ein lokales Konto zieht mit seinem Passwort zur zentralen Anmeldung um. */
  umziehen: (password: string) =>
    call<{ status: string; weiter: string }>('/auth/umziehen', {
      method: 'POST', body: JSON.stringify({ password }),
    }),
  /** Was für ein Konto: lokal (Notfallkonto), zentral oder aus dem Verzeichnis. */
  konto: () => call<KontoArt>('/auth/konto'),
  me: () => call<Me>('/auth/me'),
  setLocale: (locale: string) =>
    call<Me>('/auth/locale', { method: 'PUT', body: JSON.stringify({ locale }) }),
  totpSetup: () => call<TotpSetup>('/auth/totp/setup', { method: 'POST' }),
  totpActivate: (secret: string, code: string) =>
    call<{ codes: string[] }>('/auth/totp/activate', {
      method: 'POST', body: JSON.stringify({ secret, code }),
    }),
  totpRenewCodes: (password: string) =>
    call<{ codes: string[] }>('/auth/totp/recovery', {
      method: 'POST', body: JSON.stringify({ password }),
    }),
  totpDisable: (password: string, code: string) =>
    call<{ status: string }>('/auth/totp', {
      method: 'DELETE', body: JSON.stringify({ password, code }),
    }),
  changePassword: (current_password: string, new_password: string) =>
    call<{ status: string }>('/auth/password', {
      method: 'POST', body: JSON.stringify({ current_password, new_password }),
    }),

  templates: () => call<Template[]>('/templates'),

  help: (lang: string) => call<HelpChapter[]>(`/help?lang=${lang}`),
  helpPage: (slug: string, lang: string) => call<HelpPage>(`/help/${slug}?lang=${lang}`),
  createTemplate: (body: unknown) =>
    call<Template>('/templates', { method: 'POST', body: JSON.stringify(body) }),
  updateTemplate: (id: string, body: unknown) =>
    call<Template>(`/templates/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteTemplate: (id: string) =>
    call<{ status: string }>(`/templates/${id}`, { method: 'DELETE' }),
  duplicateTemplate: (id: string, friendly_name = '') =>
    call<Template>(`/templates/${id}/duplizieren`, {
      method: 'POST', body: JSON.stringify({ friendly_name }),
    }),
  /** Den Arbeitsplatz für sich selbst umbenennen; leer setzt zurück. */
  setMeinName: (id: string, name: string) =>
    call<{ eigener_name: string | null }>(`/templates/${id}/mein-name`, {
      method: 'PUT', body: JSON.stringify({ name }),
    }),
  allocations: (id: string) => call<Allocation[]>(`/templates/${id}/allocations`),
  setOverride: (id: string, body: unknown) =>
    call<{ status: string }>(`/templates/${id}/overrides`, {
      method: 'PUT', body: JSON.stringify(body),
    }),

  sessions: (allUsers = false) =>
    call<Session[]>(`/sessions${allUsers ? '?all_users=true' : ''}`),
  startSession: (template_id: string) =>
    call<Session>('/sessions', { method: 'POST', body: JSON.stringify({ template_id }) }),
  startFortschritt: (template_id: string) =>
    call<{ aktiv: false } | StartStand>(`/sessions/fortschritt?template_id=${template_id}`),
  sessionAction: (id: string, action: 'pause' | 'unpause' | 'stop') =>
    call<Session>(`/sessions/${id}/${action}`, { method: 'POST' }),
  deleteSession: (id: string) =>
    call<{ status: string }>(`/sessions/${id}`, { method: 'DELETE' }),
  heartbeat: (id: string) =>
    call<{ status: string }>(`/sessions/${id}/heartbeat`, { method: 'POST' }),
  startApp: (id: string, slug: string) =>
    call<Session>(`/sessions/${id}/apps/${slug}`, { method: 'POST' }),
  stopApp: (id: string, slug: string) =>
    call<Session>(`/sessions/${id}/apps/${slug}`, { method: 'DELETE' }),
  onceScripts: (templateId: string) =>
    call<OnceScript[]>(`/templates/${templateId}/once`),
  addOnceScript: (templateId: string, body: OnceScriptIn) =>
    call<OnceScript>(`/templates/${templateId}/once`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  saveOnceScript: (templateId: string, id: string, body: OnceScriptIn) =>
    call<OnceScript>(`/templates/${templateId}/once/${id}`, {
      method: 'PUT', body: JSON.stringify(body),
    }),
  removeOnceScript: (templateId: string, id: string) =>
    call<{ status: string }>(`/templates/${templateId}/once/${id}`, { method: 'DELETE' }),
  runOnceAgain: (templateId: string, id: string, nurGescheiterte = false) =>
    call<{ status: string; count: number }>(
      `/templates/${templateId}/once/${id}/again?nur_gescheiterte=${nurGescheiterte}`,
      { method: 'POST' }),

  discoverApps: (templateId: string) =>
    call<DiscoveredApp[]>(`/templates/${templateId}/apps/discover`),

  sharedList: (path = '') =>
    call<SharedListing>(`/shared?path=${encodeURIComponent(path)}`),
  sharedUpload: (path: string, file: File) => {
    // FormData statt JSON: Der Browser setzt die Grenze zwischen den Teilen
    // selbst. Ein eigener Content-Type hier würde sie überschreiben und die
    // Datei unbrauchbar machen — deshalb wird er bewusst nicht gesetzt.
    const body = new FormData()
    body.append('file', file)
    return call<{ name: string; size_bytes: number }>(
      `/shared/upload?path=${encodeURIComponent(path)}`, { method: 'POST', body })
  },
  sharedMkdir: (path: string, name: string) =>
    call<{ name: string }>('/shared/dir', {
      method: 'POST', body: JSON.stringify({ path, name }),
    }),
  sharedRemove: (path: string) =>
    call<{ status: string }>(`/shared?path=${encodeURIComponent(path)}`, { method: 'DELETE' }),

  // Die eigene Ablage. Derselbe Schnitt, ein anderer Ort — und ohne
  // Empfänger: Wem sie gehört, steht im Cookie und nicht in der Adresse.
  filesList: (path = '') =>
    call<SharedListing>(`/files?path=${encodeURIComponent(path)}`),
  filesUpload: (path: string, file: File) => {
    const body = new FormData()
    body.append('file', file)
    return call<{ name: string; size_bytes: number }>(
      `/files/upload?path=${encodeURIComponent(path)}`, { method: 'POST', body })
  },
  filesMkdir: (path: string, name: string) =>
    call<{ name: string }>('/files/dir', {
      method: 'POST', body: JSON.stringify({ path, name }),
    }),
  filesRemove: (path: string) =>
    call<{ status: string }>(`/files?path=${encodeURIComponent(path)}`, { method: 'DELETE' }),

  // Gruppenlaufwerke. Anders als bei der eigenen Ablage steht der Empfänger
  // hier in der Adresse — es gibt ja mehrere. Ob jemand hineindarf,
  // entscheidet die Mitgliedschaft, und das prüft die API bei jedem Aufruf.
  myGroupDrives: () => call<GroupDrive[]>('/groupfiles'),
  groupList: (gid: string, path = '') =>
    call<SharedListing>(`/groupfiles/${gid}?path=${encodeURIComponent(path)}`),
  groupUpload: (gid: string, path: string, file: File) => {
    const body = new FormData()
    body.append('file', file)
    return call<{ name: string; size_bytes: number }>(
      `/groupfiles/${gid}/upload?path=${encodeURIComponent(path)}`,
      { method: 'POST', body })
  },
  groupMkdir: (gid: string, path: string, name: string) =>
    call<{ name: string }>(`/groupfiles/${gid}/dir`, {
      method: 'POST', body: JSON.stringify({ path, name }),
    }),
  groupRemove: (gid: string, path: string) =>
    call<{ status: string }>(
      `/groupfiles/${gid}?path=${encodeURIComponent(path)}`, { method: 'DELETE' }),

  // Geteilte Ordner. Wer hineindarf, prüft die API bei jedem Aufruf.
  freigaben: () => call<FreigabenListe>('/freigaben'),
  freigabeHinweise: () => call<FreigabeHinweise>('/freigaben/hinweise'),
  freigabePersonen: (q: string) =>
    call<Person[]>(`/freigaben/personen?q=${encodeURIComponent(q)}`),
  freigabeAnlegen: (name: string) =>
    call<GeteilterOrdner>('/freigaben', { method: 'POST', body: JSON.stringify({ name }) }),
  freigabeUmbenennen: (id: string, name: string) =>
    call<GeteilterOrdner>(`/freigaben/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  freigabeTeilen: (id: string, empfaenger: { user_id: string; schreiben: boolean }[]) =>
    call<GeteilterOrdner>(`/freigaben/${id}/empfaenger`, {
      method: 'PUT', body: JSON.stringify(empfaenger),
    }),
  freigabeLoeschen: (id: string) =>
    call<{ status: string }>(`/freigaben/${id}`, { method: 'DELETE' }),
  freigabeVerlassen: (id: string) =>
    call<{ status: string }>(`/freigaben/${id}/mich`, { method: 'DELETE' }),
  freigabeList: (id: string, path = '') =>
    call<SharedListing>(`/freigaben/${id}/dateien?path=${encodeURIComponent(path)}`),
  freigabeUpload: (id: string, path: string, file: File) => {
    const body = new FormData()
    body.append('file', file)
    return call<{ name: string; size_bytes: number }>(
      `/freigaben/${id}/hochladen?path=${encodeURIComponent(path)}`, { method: 'POST', body })
  },
  freigabeMkdir: (id: string, path: string, name: string) =>
    call<{ name: string }>(`/freigaben/${id}/ordner`, {
      method: 'POST', body: JSON.stringify({ path, name }),
    }),
  freigabeRemove: (id: string, path: string) =>
    call<{ status: string }>(
      `/freigaben/${id}/dateien?path=${encodeURIComponent(path)}`, { method: 'DELETE' }),

  webApps: () => call<WebApp[]>('/webapps'),
  addWebApp: (b: WebAppIn) =>
    call<WebApp>('/webapps', { method: 'POST', body: JSON.stringify(b) }),
  saveWebApp: (id: string, b: WebAppIn) =>
    call<WebApp>(`/webapps/${id}`, { method: 'PUT', body: JSON.stringify(b) }),
  removeWebApp: (id: string) =>
    call<{ status: string }>(`/webapps/${id}`, { method: 'DELETE' }),
  newWebAppSecret: (id: string) =>
    call<{ client_secret: string }>(`/webapps/${id}/geheimnis`, { method: 'POST' }),

  keycloakStatus: () => call<KeycloakStatus>('/admin/identity/keycloak'),
  kcVerzeichnis: () => call<KcVerzeichnis>('/admin/identity/keycloak/verzeichnis'),
  kcVerzeichnisSetzen: (b: KcVerzeichnisIn) =>
    call<KcVerzeichnis>('/admin/identity/keycloak/verzeichnis', {
      method: 'PUT', body: JSON.stringify(b),
    }),
  kcVerzeichnisTest: (b: KcVerzeichnisIn) =>
    call<{ verbindung: boolean; anmeldung: boolean; hinweise: string[] }>(
      '/admin/identity/keycloak/verzeichnis/test', { method: 'POST', body: JSON.stringify(b) }),
  kcVerzeichnisWeg: () =>
    call<KcVerzeichnis>('/admin/identity/keycloak/verzeichnis', { method: 'DELETE' }),
  verzeichnisGruppen: () =>
    call<VerzeichnisGruppen>('/admin/identity/keycloak/verzeichnis/gruppen'),
  verzeichnisGruppenSetzen: (b: { gruppen_dn: string; form: string; filter: string }) =>
    call<VerzeichnisGruppen>('/admin/identity/keycloak/verzeichnis/gruppen', {
      method: 'PUT', body: JSON.stringify(b),
    }),
  verzeichnisGruppenWeg: () =>
    call<VerzeichnisGruppen>('/admin/identity/keycloak/verzeichnis/gruppen', { method: 'DELETE' }),
  verzeichnisTakt: () =>
    call<{ intervall: number; stufen: number[]; letzter: VerzeichnisAbgleich | null }>(
      '/admin/identity/verzeichnis/abgleich'),
  verzeichnisTaktSetzen: (intervall: number) =>
    call<{ intervall: number; stufen: number[]; letzter: VerzeichnisAbgleich | null }>(
      '/admin/identity/verzeichnis/abgleich', { method: 'PUT', body: JSON.stringify({ intervall }) }),
  verzeichnisAbgleichen: () =>
    call<VerzeichnisAbgleich>('/admin/identity/verzeichnis/abgleich', { method: 'POST' }),
  kopplungVorschau: (groupId: string, ldap: string[]) =>
    call<KopplungVorschau>(
      `/admin/groups/${groupId}/vorschau?ldap=${encodeURIComponent(ldap.join(','))}`),
  kcVerzeichnisAbgleich: (voll = false) =>
    call<{ added?: number; updated?: number; failed?: number; status?: string }>(
      `/admin/identity/keycloak/verzeichnis/abgleich?voll=${voll}`, { method: 'POST' }),

  registries: () => call<Registry[]>('/admin/registries'),
  suggestedRegistries: () =>
    call<{ name: string; url: string }[]>('/admin/registries/suggested'),
  addRegistry: (url: string) =>
    call<Registry>('/admin/registries', { method: 'POST', body: JSON.stringify({ url }) }),
  refreshRegistry: (id: string) =>
    call<Registry>(`/admin/registries/${id}/refresh`, { method: 'POST' }),
  removeRegistry: (id: string) =>
    call<{ status: string }>(`/admin/registries/${id}`, { method: 'DELETE' }),
  registryEntries: (id: string) =>
    call<RegistryEntry[]>(`/admin/registries/${id}/entries`),
  importRegistryEntry: (id: string, sha: string, tag?: string) =>
    call<{ template_id: string; slug: string; image_ref: string; status: string }>(
      `/admin/registries/${id}/import`,
      { method: 'POST', body: JSON.stringify({ sha, tag }) }),

  recipes: () => call<Recipe[]>('/admin/recipes'),
  previewRecipe: (kind: string, params: Record<string, unknown>) =>
    call<{ script: string }>('/admin/recipes/preview', {
      method: 'POST', body: JSON.stringify({ kind, params }),
    }),
  createRecipe: (body: unknown) =>
    call<Recipe>('/admin/recipes', { method: 'POST', body: JSON.stringify(body) }),
  updateRecipe: (id: string, body: unknown) =>
    call<Recipe>(`/admin/recipes/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteRecipe: (id: string) =>
    call<{ status: string }>(`/admin/recipes/${id}`, { method: 'DELETE' }),

  checkPackages: (templateId: string, names: string[]) =>
    call<PackageCheck[]>(
      `/templates/${templateId}/packages?names=${encodeURIComponent(names.join(','))}`),

  // `app` wählt den Teilbaum einer einzelnen Anwendung. Leer heisst: das
  // Skeleton des Workspace selbst.
  skeletonList: (templateId: string, path = '', app = '') =>
    call<{ pfad: string; eintraege: SkeletonEntry[] }>(
      `/templates/${templateId}/skeleton?path=${encodeURIComponent(path)}`
      + `&app=${encodeURIComponent(app)}`),
  skeletonUpload: (templateId: string, path: string, file: File, app = '') => {
    const body = new FormData()
    body.append('file', file, file.name)
    return call<unknown>(
      `/templates/${templateId}/skeleton/upload?path=${encodeURIComponent(path)}`
      + `&app=${encodeURIComponent(app)}`,
      { method: 'POST', body })
  },
  skeletonMkdir: (templateId: string, path: string, name: string, app = '') =>
    call<unknown>(`/templates/${templateId}/skeleton/dir`, {
      method: 'POST', body: JSON.stringify({ path, name, app }),
    }),
  skeletonRemove: (templateId: string, path: string, app = '') =>
    call<{ status: string }>(
      `/templates/${templateId}/skeleton?path=${encodeURIComponent(path)}`
      + `&app=${encodeURIComponent(app)}`,
      { method: 'DELETE' }),

  builds: (templateId: string) => call<Build[]>(`/templates/${templateId}/builds`),
  freezePreview: (templateId: string) =>
    call<FreezePreview>(`/templates/${templateId}/freeze/preview`),
  freeze: (templateId: string, body: { comment?: string; trotz_geheimnissen?: boolean }) =>
    call<Build>(`/templates/${templateId}/freeze`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  build: (templateId: string, id: string) =>
    call<Build>(`/templates/${templateId}/builds/${id}`),
  /** Welches Selkies im Image der Vorlage steckt und welches die Paketquelle anbietet. */
  templateSelkies: (templateId: string) =>
    call<SelkiesStand>(`/templates/${templateId}/selkies`),
  startBuild: (templateId: string, body: {
    apt_packages: string[]; vscode_extensions?: string[]
    setup_script?: string; start_command?: string; comment?: string
  }) => call<Build>(`/templates/${templateId}/builds`, {
    method: 'POST', body: JSON.stringify(body),
  }),
  activateBuild: (templateId: string, id: string) =>
    call<Build>(`/templates/${templateId}/builds/${id}/activate`, { method: 'POST' }),
  deleteBuild: (templateId: string, id: string) =>
    call<{ status: string }>(`/templates/${templateId}/builds/${id}`,
      { method: 'DELETE' }),

  setApps: (templateId: string, apps: unknown[]) =>
    call<Template>(`/templates/${templateId}/apps`, {
      method: 'PUT', body: JSON.stringify(apps),
    }),

  host: () => call<Host>('/admin/host'),
  images: () => call<HostImage[]>('/admin/images'),
  pullImage: (ref: string) =>
    call<PullJob>('/admin/images/pull', { method: 'POST', body: JSON.stringify({ ref }) }),
  pullStatus: (jobId: string) => call<PullJob>(`/admin/images/pull/${jobId}`),
  removeImage: (ref: string) =>
    call<{ status: string }>(`/admin/images?ref=${encodeURIComponent(ref)}`, { method: 'DELETE' }),
  users: () => call<User[]>('/admin/users'),
  groups: () => call<Group[]>('/admin/groups'),
  audit: (limit = 100) => call<AuditEntry[]>(`/admin/audit?limit=${limit}`),
  permissions: () => call<Permission[]>('/admin/permissions'),

  settings: () => call<GlobalSettings>('/admin/settings'),
  myStorage: () => call<MyStorage>('/auth/storage'),

  resetTotp: (userId: string) =>
    call<{ status: string }>(`/admin/users/${userId}/reset-totp`, { method: 'POST' }),

  profileUsage: (username: string) =>
    call<{ username: string; bytes: number; gemessen: string }>(
      `/admin/users/${encodeURIComponent(username)}/usage`),

  saveSettings: (body: Partial<GlobalSettings>) =>
    call<GlobalSettings>('/admin/settings', { method: 'PUT', body: JSON.stringify(body) }),

  // Das Gesicht der Anlage. Lesen darf jeder — die Anmeldemaske braucht es,
  // bevor irgendwer angemeldet ist (`lib/branding.ts`).
  netProfiles: () => call<NetzProfil[]>('/netprofiles'),
  createNetProfile: (body: Omit<NetzProfil, 'id' | 'in_benutzung'>) =>
    call<NetzProfil>('/netprofiles', { method: 'POST', body: JSON.stringify(body) }),
  saveNetProfile: (id: string, body: Omit<NetzProfil, 'id' | 'in_benutzung'>) =>
    call<NetzProfil>(`/netprofiles/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteNetProfile: (id: string) =>
    call<{ status: string }>(`/netprofiles/${id}`, { method: 'DELETE' }),

  netzGrundregeln: () => call<Grundregel[]>('/firewall/grundregeln'),
  netzGlobal: () => call<NetzRegel[]>('/firewall/global'),
  saveNetzGlobal: (regeln: NetzRegel[]) =>
    call<NetzRegel[]>('/firewall/global', { method: 'PUT', body: JSON.stringify(regeln) }),
  netzUebersicht: () => call<NetzZeile[]>('/firewall/uebersicht'),
  netzFreigaben: () => call<NetzFreigabe[]>('/firewall/forwards'),
  createNetzFreigabe: (body: {
    user_id: string; template_id: string; innen: number
    protokoll: string; notiz: string; tage: number
  }) => call<NetzFreigabe>('/firewall/forwards', { method: 'POST', body: JSON.stringify(body) }),
  deleteNetzFreigabe: (id: string) =>
    call<{ status: string }>(`/firewall/forwards/${id}`, { method: 'DELETE' }),

  branding: () => call<Marke>('/branding'),
  saveBranding: (body: { name?: string; accent?: string; sprache?: 'de' | 'en' }) =>
    call<Marke>('/branding', { method: 'PUT', body: JSON.stringify(body) }),
  uploadLogo: (datei: File) => {
    const body = new FormData()
    body.append('datei', datei, datei.name)
    return call<Marke>('/branding/logo', { method: 'POST', body })
  },
  clearLogo: () => call<Marke>('/branding/logo', { method: 'DELETE' }),
  adminSessions: () => call<AdminSession[]>('/admin/sessions'),
  /** IDE-AI im laufenden Arbeitsplatz neu einrichten — wartet auf die Pakete. */
  ideAiNeu: (id: string) =>
    call<{ ok: boolean; meldungen: string[] }>(`/sessions/${id}/ide-ai-neu`, { method: 'POST' }),
  neuAufsetzen: (id: string, dockerDaten: boolean) =>
    call<Session>(`/sessions/${id}/neu-aufsetzen${dockerDaten ? '?docker=true' : ''}`,
      { method: 'POST' }),
  arbeitsplaetze: () => call<Arbeitsplatz[]>('/admin/arbeitsplaetze'),
  arbeitsplatzPlatz: (id: string) => call<Platz>(`/admin/arbeitsplaetze/${id}/platz`),
  news: () => call<{ beitraege: NewsBeitrag[]; gelesen_bis: string; darf_schreiben: boolean }>('/news'),
  newsUngelesen: () => call<{ anzahl: number; wichtig: number }>('/news/ungelesen'),
  newsGelesen: () => call<{ anzahl: number; wichtig: number }>('/news/gelesen', { method: 'POST' }),
  newsBestaetigen: (id: string, ja: boolean) =>
    call<{ wichtig: number }>(`/news/${id}/bestaetigt`, { method: ja ? 'POST' : 'DELETE' }),
  newsAnlegen: (b: NewsIn) => call<NewsBeitrag>('/news', { method: 'POST', body: JSON.stringify(b) }),
  newsAendern: (id: string, b: NewsIn) =>
    call<NewsBeitrag>(`/news/${id}`, { method: 'PUT', body: JSON.stringify(b) }),
  newsLoeschen: (id: string) => call<{ status: string }>(`/news/${id}`, { method: 'DELETE' }),
  umfrageAntworten: (newsId: string, antworten: UmfrageAntworten) =>
    call<{ meine: UmfrageAntworten }>(`/news/${newsId}/umfrage`, {
      method: 'PUT', body: JSON.stringify({ antworten }),
    }),
  umfrageZurueckziehen: (newsId: string) =>
    call<{ meine: null }>(`/news/${newsId}/umfrage`, { method: 'DELETE' }),
  umfrageTags: () => call<UmfrageTag[]>('/news/umfragen'),
  umfrageErgebnisse: (tag: string) =>
    call<UmfrageErgebnis>(`/news/umfragen/ergebnisse?tag=${encodeURIComponent(tag)}`),
  umfrageLoeschen: (id: string) =>
    call<{ status: string }>(`/news/umfragen/${id}`, { method: 'DELETE' }),
  auslastung: () => call<{ wirt: WirtAuslastung; arbeitsplaetze: Record<string, Auslastung> }>(
    '/admin/arbeitsplaetze/auslastung'),
  arbeitsplatzStarten: (id: string) =>
    call<{ status: string }>(`/admin/arbeitsplaetze/${id}/starten`, { method: 'POST' }),
  arbeitsplatzAnhalten: (id: string) =>
    call<{ status: string }>(`/admin/arbeitsplaetze/${id}/anhalten`, { method: 'POST' }),
  arbeitsplatzLoeschen: (id: string) =>
    call<{ status: string }>(`/admin/arbeitsplaetze/${id}`, { method: 'DELETE' }),
  /** Kein `call`: Die Antwort ist eine Datei, kein JSON. */
  terminalProtokollUrl: (id: string, format: 'txt' | 'csv') =>
    `/api/admin/arbeitsplaetze/${id}/terminal-protokoll?format=${format}`,

  // Paketquellen (Kapitel 26) — nur Administratoren.
  repo: () => call<RepoUebersicht>('/paketquellen'),
  repoKurz: () => call<RepoKurz>('/paketquellen/kurz'),
  repoEinstellungen: (body: RepoEinstellungen) =>
    call<{ status: string }>('/paketquellen/einstellungen', { method: 'PUT', body: JSON.stringify(body) }),
  repoAbgleich: () => call<{ status: string }>('/paketquellen/abgleich', { method: 'POST' }),
  repoDateien: () => call<{ status: string }>('/paketquellen/dateien', { method: 'POST' }),
  repoAuftrag: () => call<RepoAuftrag>('/paketquellen/auftrag'),
  repoPakete: () => call<RepoPaket[]>('/paketquellen/pakete'),
  repoHochladen: (datei: File) => {
    const body = new FormData()
    body.append('datei', datei, datei.name)
    return call<RepoPaket>('/paketquellen/pakete', { method: 'POST', body })
  },
  repoPaketLoeschen: (schluessel: string) =>
    call<{ status: string }>(`/paketquellen/pakete/${encodeURIComponent(schluessel)}`, { method: 'DELETE' }),
  repoSnapshot: (name: string, notiz: string) =>
    call<{ name: string }>('/paketquellen/snapshots', {
      method: 'POST', body: JSON.stringify({ name, notiz }),
    }),
  repoSnapshotLoeschen: (name: string) =>
    call<{ status: string }>(`/paketquellen/snapshots/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  repoZurueckdrehen: (name: string) =>
    call<{ status: string }>(`/paketquellen/snapshots/${encodeURIComponent(name)}/zurueckdrehen`,
      { method: 'POST' }),

  backups: () => call<Backup[]>('/backups'),
  backupStorage: () => call<BackupStorage>('/backups/storage'),
  backupPolicy: () => call<BackupPolicy>('/backups/policy'),
  saveBackupPolicy: (body: BackupPolicy) =>
    call<BackupPolicy>('/backups/policy', { method: 'PUT', body: JSON.stringify(body) }),
  runBackup: (body: {
    username?: string | null
    include_container?: boolean
    database_only?: boolean
  }) => call<{ status: string }>('/backups/run', { method: 'POST', body: JSON.stringify(body) }),
  restoreIntoSession: (id: string) =>
    call<{ status: string }>(`/backups/${id}/restore-into-session`, { method: 'POST' }),
  restoreBackup: (id: string) =>
    call<{ status: string }>(`/backups/${id}/restore`, { method: 'POST' }),
  deleteBackup: (id: string) =>
    call<{ status: string }>(`/backups/${id}`, { method: 'DELETE' }),
  createUser: (body: unknown) =>
    call<User>('/admin/users', { method: 'POST', body: JSON.stringify(body) }),
  updateUser: (id: string, body: unknown) =>
    call<User>(`/admin/users/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteUser: (id: string) =>
    call<{ status: string }>(`/admin/users/${id}`, { method: 'DELETE' }),
  git: () => call<GitStand>('/admin/git'),
  gitEinstellen: (body: { domain?: string; gruppen?: string[]; ota_url?: string; branchschutz?: Partial<GitBranchschutz> }) =>
    call<GitStand>('/admin/git', { method: 'PUT', body: JSON.stringify(body) }),
  gitAn: () => call<GitStand>('/admin/git/an', { method: 'POST' }),
  gitAus: () => call<GitStand>('/admin/git/aus', { method: 'POST' }),
  opencode: () => call<OpencodeStand>('/admin/opencode'),
  opencodeEinstellen: (body: Partial<OpencodeStand>) =>
    call<OpencodeStand>('/admin/opencode', { method: 'PUT', body: JSON.stringify(body) }),
  opencodeVorschau: (user_id: string | null, entwurf: Partial<OpencodeStand>) =>
    call<OpencodeVorschau>('/admin/opencode/vorschau', { method: 'POST', body: JSON.stringify({ user_id, entwurf }) }),
  erweiterungen: () => call<Erweiterung[]>('/admin/erweiterungen'),
  erweiterungKoppeln: (adresse: string, schluessel: string) =>
    call<Erweiterung>('/admin/erweiterungen', { method: 'POST', body: JSON.stringify({ adresse, schluessel }) }),
  erweiterungEinstellen: (slug: string, body: Partial<Pick<Erweiterung, 'an' | 'gruppen' | 'prompt_an'>>) =>
    call<Erweiterung>(`/admin/erweiterungen/${slug}`, { method: 'PUT', body: JSON.stringify(body) }),
  erweiterungEntfernen: (slug: string) => call<{ status: string }>(`/admin/erweiterungen/${slug}`, { method: 'DELETE' }),
  erweiterungKonfiguration: (slug: string) => call<Record<string, unknown>>(`/admin/erweiterungen/${slug}/konfiguration`),
  erweiterungKonfigurieren: (slug: string, werte: Record<string, unknown>) =>
    call<Record<string, unknown>>(`/admin/erweiterungen/${slug}/konfiguration`, { method: 'PUT', body: JSON.stringify(werte) }),
  erweiterungTesten: (slug: string) => call<Record<string, unknown>>(`/admin/erweiterungen/${slug}/testen`, { method: 'POST' }),
  erweiterungStatistik: (slug: string) => call<Record<string, number>>(`/admin/erweiterungen/${slug}/statistik`),
  erweiterungAnsichten: () => call<ErweiterungAnsicht[]>('/erweiterungen/ansichten'),
  ideAi: () => call<IdeAiStand>('/admin/ide-ai'),
  ideAiEinstellen: (body: Record<string, unknown>) =>
    call<IdeAiStand>('/admin/ide-ai', { method: 'PUT', body: JSON.stringify(body) }),
  ideAiModelle: (url: string, api_key?: string, kuerzel?: string) =>
    call<IdeAiServerModell[]>('/admin/ide-ai/modelle', { method: 'POST', body: JSON.stringify({ url, api_key, kuerzel }) }),
  ideAiTesten: (modell: string, kuerzel?: string) =>
    call<{ ok: boolean; ms: number; antwort: string; denkt: boolean; abbruch: string }>(
      '/admin/ide-ai/testen', { method: 'POST', body: JSON.stringify({ modell, kuerzel }) }),
  kiNutzung: (von: string, bis: string, tz: string, f: KiFilter = {}) => {
    const q = new URLSearchParams({ von, bis, tz })
    for (const k of ['modell', 'anwendung', 'quelle'] as const) if (f[k] !== undefined) q.set(k, f[k] as string)
    return call<KiAnonym | KiAnonymZuWenige>(`/admin/ki-nutzung?${q}`)
  },
  /** Personenbezogene Auskunft: die Begründung landet im Prüfprotokoll. */
  kiAuskunft: (grund: string) =>
    call<KiAuskunft>('/admin/ki-nutzung/auskunft', { method: 'POST', body: JSON.stringify({ grund }) }),
  kiPersonen: (merkmal: string, von: string, bis: string, tz: string) =>
    call<KiUebersicht>(`/admin/ki-nutzung/personen?${new URLSearchParams({ von, bis, tz })}`,
      { headers: { 'X-OTA-Auskunft': merkmal } }),
  kiNutzer: (merkmal: string, id: string, von: string, bis: string, tz: string) =>
    call<KiNutzerDetail>(`/admin/ki-nutzung/nutzer/${encodeURIComponent(id)}?${new URLSearchParams({ von, bis, tz })}`,
      { headers: { 'X-OTA-Auskunft': merkmal } }),
  kiMeine: (von: string, bis: string, tz: string) =>
    call<KiNutzerDetail>(`/ki-nutzung/meine?${new URLSearchParams({ von, bis, tz })}`),
  dsgvo: () => call<DsgvoHinweis>('/dsgvo'),
  dsgvoSetzen: (text: string) => call<DsgvoHinweis>('/dsgvo', { method: 'PUT', body: JSON.stringify({ text }) }),
  kiStatus: () => call<KiStatus>('/admin/ki-nutzung/status'),
  auskunft: (id: string, grund: string) => herunterladen(`/admin/users/${id}/auskunft`, { grund }),
  // Datenschutz (Kapitel 42)
  dsLage: () => call<DsLage>('/datenschutz/lage'),
  dsRechte: () => call<DsRechte>('/datenschutz/rechte'),
  dsProtokoll: (f: DsFilter, seite: number) => call<DsProtokoll>(`/datenschutz/protokoll?${dsQuery(f)}&seite=${seite}`),
  dsProtokollCsv: (f: DsFilter) => herunterladen(`/datenschutz/protokoll.csv?${dsQuery(f)}`),
  dsPersonen: (q: string) => call<DsPerson[]>(`/datenschutz/personen?q=${encodeURIComponent(q)}`),
  dsAuskunft: (id: string, grund: string) => herunterladen(`/datenschutz/auskunft/${encodeURIComponent(id)}`, { grund }),
  gitGeheimnisse: () => call<GitGeheimnisseStand>('/admin/git/geheimnisse'),
  gitGeheimnisseEinstellen: (body: Partial<GitGeheimnisseEinstellungen>) =>
    call<GitGeheimnisseStand>('/admin/git/geheimnisse', { method: 'PUT', body: JSON.stringify(body) }),
  gitGeheimnisseStatistik: (tage: number) => call<GitGeheimnisseStatistik>(`/admin/git/geheimnisse/statistik?tage=${tage}`),
  gitGeheimnisseLoeschen: () => call<{ zeilen: number }>('/admin/git/geheimnisse/statistik', { method: 'DELETE' }),
  syslog: () => call<SyslogStand>('/admin/syslog'),
  syslogEinstellen: (body: Partial<SyslogEinstellungen>) =>
    call<SyslogStand>('/admin/syslog', { method: 'PUT', body: JSON.stringify(body) }),
  syslogTest: (body: Partial<SyslogEinstellungen>) =>
    call<SyslogTest>('/admin/syslog/test', { method: 'POST', body: JSON.stringify(body) }),
  kiSicherheit: () => call<KiSicherheitStand>('/admin/ki-sicherheit'),
  kiSicherheitEinstellen: (body: Partial<KiSicherheitEinstellungen>) =>
    call<KiSicherheitStand>('/admin/ki-sicherheit', { method: 'PUT', body: JSON.stringify(body) }),
  kiSicherheitTest: (modell: string) =>
    call<KiSicherheitTest>('/admin/ki-sicherheit/test', { method: 'POST', body: JSON.stringify({ modell }) }),
  kiSicherheitStatistik: (tage: number) => call<KiSicherheitStatistik>(`/admin/ki-sicherheit/statistik?tage=${tage}`),
  kiSicherheitLoeschen: () => call<{ zeilen: number }>('/admin/ki-sicherheit/statistik', { method: 'DELETE' }),
  kiFaelle: (tage: number) => call<{ an: boolean; frist_tage: number; faelle: KiFall[] }>(`/admin/ki-sicherheit/faelle?tage=${tage}`),
  kiFallEinsehen: (id: string, grund: string) =>
    call<KiFallVoll>(`/admin/ki-sicherheit/faelle/${encodeURIComponent(id)}/einsehen`, { method: 'POST', body: JSON.stringify({ grund }) }),
  kiFallLoeschen: (id: string) => call<{ geloescht: number }>(`/admin/ki-sicherheit/faelle/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  kiFaelleLoeschen: () => call<{ geloescht: number }>('/admin/ki-sicherheit/faelle', { method: 'DELETE' }),
  ideAiExternAnlegen: (name: string, kopf: boolean) =>
    call<{ kuerzel: string; schluessel: string; stand: IdeAiStand }>('/admin/ide-ai/extern',
      { method: 'POST', body: JSON.stringify({ name, kopf }) }),
  ideAiExternLoeschen: (kuerzel: string) =>
    call<IdeAiStand>(`/admin/ide-ai/extern/${encodeURIComponent(kuerzel)}`, { method: 'DELETE' }),
  kiNutzungLoeschen: () => call<{ anfragen: number; stunden: number }>('/admin/ki-nutzung', { method: 'DELETE' }),
  gitAbgleich: () => call<Record<string, unknown>>('/admin/git/abgleich', { method: 'POST' }),
  software: () => call<SoftwareStand>('/admin/software'),
  softwareMeldungen: () => call<SoftwareMeldung[]>('/admin/software/meldungen'),
  softwareErfassen: () =>
    call<NonNullable<SoftwareStand['letzte']>>('/admin/software/erfassen', { method: 'POST' }),
  softwareFreigeben: (namen: string[]) =>
    call<{ neu: string[] }>('/admin/software/whitelist', { method: 'POST', body: JSON.stringify({ namen }) }),
  softwareErstbefuellen: () =>
    call<{ neu: string[] }>('/admin/software/whitelist/erstbefuellen', { method: 'POST' }),
  softwareEntziehen: (name: string) =>
    call<{ entfernt: string }>(`/admin/software/whitelist/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  domaenenkonten: (id: string, q: string) =>
    call<Domaenenkonto[]>(`/admin/users/${id}/domaenenkonten?q=${encodeURIComponent(q)}`),
  domaenenkontoZuordnen: (id: string, sub: string) =>
    call<{ username: string; vorher: string; entfernt: KontoBericht | null }>(
      `/admin/users/${id}/domaenenkonto`, { method: 'POST', body: JSON.stringify({ sub }) }),
  createGroup: (body: unknown) =>
    call<Group>('/admin/groups', { method: 'POST', body: JSON.stringify(body) }),
  updateGroup: (id: string, body: unknown) =>
    call<Group>(`/admin/groups/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteGroup: (id: string) =>
    call<{ status: string }>(`/admin/groups/${id}`, { method: 'DELETE' }),
}
