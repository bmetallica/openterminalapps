import { useCallback, useEffect, useRef, useState } from 'react'
import { Dashboard } from './screens/Dashboard'
import { Login } from './screens/Login'
import { Monitor } from './screens/Monitor'
import { People } from './screens/People'
import { WebApps } from './screens/WebApps'
import { Workspaces } from './screens/Workspaces'
import { Help } from './screens/Help'
import { News } from './screens/News'
import { WichtigFahne } from './components/WichtigFahne'
import { Dsgvo } from './screens/Dsgvo'
import { MeineKiNutzung } from './screens/KiNutzung'
import { Netz } from './screens/Netz'
import { Settings } from './screens/Settings'
import { Images } from './screens/Images'
import { Storage, size } from './screens/Storage'
import { Freigaben } from './screens/Freigaben'
import { Account } from './screens/Account'
import { useMarke } from './lib/branding'
import { Registries } from './screens/Registries'
import { Paketquellen } from './screens/Paketquellen'
import { Softwaremonitoring } from './screens/Softwaremonitoring'
import { KiSicherheit } from './screens/KiSicherheit'
import { StandaloneViewer } from './screens/StandaloneViewer'
import { anmeldePfad, openInTab, parseRoute, viewPath, type Route } from './lib/routes'
import { ApiError, alsAngemeldet, api, type ErweiterungAnsicht, type FreigabeHinweise, type Host, type Me, type Session, type Stream, type Template } from './lib/api'
import { Erinnerungen, GEDAECHTNIS } from './screens/Erinnerungen'
import { Datenschutz } from './screens/Datenschutz'
import { gb } from './lib/format'
import { setKontoLang, setLang, t, useLang, type Lang } from './lib/i18n'
import { setTheme, useTheme, type Theme } from './lib/theme'
import './styles/app.css'

type View = 'dashboard' | 'news' | 'workspaces' | 'webapps' | 'images' | 'registries' | 'paketquellen' | 'storage'
  | 'files' | 'freigaben' | 'people' | 'monitor' | 'software' | 'kisicherheit' | 'netz' | 'settings' | 'account' | 'help' | 'erinnerungen' | 'dsgvo' | 'meineki' | 'datenschutz'
type Toast = { id: number; msg: string; tone: 'ok' | 'bad' }

const NAV: { id: View; glyph: string; cap: string; adminOnly: boolean }[] = [
  { id: 'dashboard', glyph: '▣', cap: 'Start', adminOnly: false },
  // Meldungen der Verwaltung an alle. Gleich unter Start, weil man dort
  // nachschaut, ob es etwas Neues gibt — ein Punkt zeigt es an.
  { id: 'news', glyph: '✦', cap: 'News', adminOnly: false },
  { id: 'workspaces', glyph: '⬡', cap: 'Workspaces', adminOnly: true },
  // Fremde Web-Anwendungen. Eigener Punkt und nicht ein Reiter bei den
  // Workspaces: Das eine läuft hier, das andere woanders — und wer es
  // anlegt, bestimmt, wohin Identitäten fliessen (auth-roadmap.md §5d).
  { id: 'webapps', glyph: '◇', cap: 'Anwendungen', adminOnly: true },
  { id: 'images', glyph: '⬢', cap: 'Images', adminOnly: true },
  { id: 'registries', glyph: '◇', cap: 'Registries', adminOnly: true },
  // Die eigene Paketquelle (Kapitel 26). Auch ausgeschaltet sichtbar: Die
  // Seite sagt dann, wie man sie einschaltet — ein Zusatz, von dem man nichts
  // weiss, wird nie eingeschaltet.
  { id: 'paketquellen', glyph: '⊞', cap: 'Paketquellen', adminOnly: true },
  // Zwei Ablagen, zwei Zwecke — deshalb zwei Einträge.
  //
  // Die eigene gehört jedem, auch Administratoren: Sie ist der Weg, Dateien
  // in den eigenen Container und wieder heraus zu bekommen. Die gemeinsame
  // ist der Weg der Verwaltung zu allen; wer sie nicht verwaltet, hat dort
  // nichts zu bestellen und sieht sie ohnehin in seinem Container.
  { id: 'files', glyph: '▤', cap: 'Meine Ablage', adminOnly: false },
  // Ordner, die Menschen selbst mit anderen teilen (Kapitel 31). Eigener
  // Punkt: Hier wird nicht abgelegt, sondern entschieden, wer was sieht.
  { id: 'freigaben', glyph: '⧉', cap: 'Geteilte Ordner', adminOnly: false },
  // Die eigenen KI-Zahlen — solange die Statistik läuft. Selbstauskunft,
  // deshalb für jeden und ohne Begründung.
  { id: 'meineki', glyph: '◐', cap: 'Meine KI-Nutzung', adminOnly: false },
  { id: 'storage', glyph: '▦', cap: 'Gemeinsame Ablage', adminOnly: true },
  { id: 'people', glyph: '◔', cap: 'Nutzer', adminOnly: true },
  { id: 'monitor', glyph: '◈', cap: 'Betrieb', adminOnly: true },
  // Welche Anwendung in welchem Arbeitsplatz steckt, und was nicht auf der
  // Whitelist steht (Kapitel 11). Gegen Wildwuchs, nicht gegen Menschen.
  { id: 'software', glyph: '◫', cap: 'Software', adminOnly: true },
  // Was der KI-Durchgang an Prompt Injection erkannt hat (Kapitel 41). Nur
  // Zähler, keine Inhalte, keine Personen.
  { id: 'kisicherheit', glyph: '◬', cap: 'Sicherheit', adminOnly: true },
  // Eigener Punkt und kein Winkel in „Einstellungen": Hier steht, wer gerade
  // unter welcher Adresse arbeitet — das schaut man im Betrieb nach, nicht
  // beim Einrichten.
  { id: 'netz', glyph: '⌗', cap: 'Netz', adminOnly: true },
  { id: 'settings', glyph: '⚙', cap: 'Einstellungen', adminOnly: true },
  // Das Handbuch steht allen offen. Welche Kapitel jemand sieht, entscheidet
  // die API anhand der Rechte — Betriebs- und Verwaltungskapitel bleiben
  // Administratoren vorbehalten.
  { id: 'help', glyph: '?', cap: 'Hilfe', adminOnly: false },
  // Der Datenschutzhinweis. Für alle, solange die KI-Nutzungsstatistik
  // läuft; die Verwaltung sieht ihn immer, um den Text vorher anzupassen.
  { id: 'dsgvo', glyph: '§', cap: 'DSGVO', adminOnly: false },
  // Die Sicht der/des Datenschutzbeauftragten (Kapitel 42): Recht
  // `datenschutz.pruefen`, auch für die Verwaltung.
  { id: 'datenschutz', glyph: '⚖', cap: 'Datenschutz', adminOnly: false },
]

/* Das eigene Konto sitzt unten bei „Abmelden", nicht oben bei den Ansichten:
   Es ist nichts, was man beim Arbeiten braucht, sondern etwas, das zur
   eigenen Person gehört. */

export default function App() {
  useLang()
  const marke = useMarke()
  // Die Adresse wird einmal gelesen und dann festgehalten. Innerhalb der
  // Anwendung wird nicht navigiert — sie hat genau drei Einstiege, und alle
  // drei stehen beim Laden fest.
  const [route] = useState<Route>(() => parseRoute())
  const [me, setMe] = useState<Me | null>(null)
  const [checking, setChecking] = useState(true)
  const [view, setView] = useState<View>('dashboard')
  const [templates, setTemplates] = useState<Template[]>([])
  const [host, setHost] = useState<Host | null>(null)
  const [toasts, setToasts] = useState<Toast[]>([])
  const [newsNeu, setNewsNeu] = useState(0)
  const [newsWichtig, setNewsWichtig] = useState(0)
  const [ordnerHinweis, setOrdnerHinweis] = useState<FreigabeHinweise | null>(null)
  const newsKnopf = useRef<HTMLButtonElement>(null)
  const [dsgvo, setDsgvo] = useState(false)
  const [kiStatistik, setKiStatistik] = useState(false)
  const [gedaechtnis, setGedaechtnis] = useState<ErweiterungAnsicht | null>(null)

  const toast = useCallback((msg: string, tone: 'ok' | 'bad' = 'ok') => {
    const id = Date.now() + Math.random()
    setToasts((t) => [...t, { id, msg, tone }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), tone === 'bad' ? 6000 : 2800)
  }, [])

  // Beim Laden prüfen, ob noch eine gültige Sitzung besteht.
  //
  // **Nur ein 401 heisst „nicht angemeldet“.** Bis zum 2026-11-02 galt jeder
  // Fehler so — auch ein 503, weil die API gerade neu startet (Update, kurz
  // roter Healthcheck). Dann flog man hinaus, landete auf der Anmeldung, und
  // die scheiterte ebenfalls mit 503. Jetzt wartet die Seite und fragt alle
  // paar Sekunden wieder, bis die API antwortet.
  const [nichtErreichbar, setNichtErreichbar] = useState(false)
  useEffect(() => {
    let weg = false
    let versuch = 0
    function fragen() {
      api.me()
        .then((m) => { if (!weg) { setMe(m); setNichtErreichbar(false); setChecking(false) } })
        .catch((err) => {
          if (weg) return
          if (err instanceof ApiError && err.status === 401) {
            setMe(null); setNichtErreichbar(false); setChecking(false)
            return
          }
          setNichtErreichbar(true)
          versuch++
          setTimeout(fragen, Math.min(15_000, 2000 * versuch))
        })
    }
    fragen()
    return () => { weg = true }
  }, [])
  useEffect(() => { alsAngemeldet(!!me) }, [me])

  // Die am Konto gemerkte Sprache — gilt, wenn dieser Browser keine eigene Wahl hat.
  useEffect(() => {
    setKontoLang(me?.locale_gewaehlt && (me.locale === 'de' || me.locale === 'en') ? me.locale : null)
  }, [me])

  // Host-Auslastung nur für Admins — normale Nutzer bekommen dafür keine Rechte.
  useEffect(() => {
    if (!me?.is_admin) return
    const load = () => { api.host().then(setHost).catch(() => {}) }
    load()
    const timer = setInterval(load, 20_000)
    return () => clearInterval(timer)
  }, [me])

  // Der Punkt an „News". Alle fünf Minuten reicht: Eine Meldung, die eine
  // Minute später auftaucht, verpasst niemand.
  useEffect(() => {
    if (!me) return
    const load = () => {
      api.newsUngelesen().then((x) => { setNewsNeu(x.anzahl); setNewsWichtig(x.wichtig) }).catch(() => {})
      api.dsgvo().then((x) => { setDsgvo(x.sichtbar); setKiStatistik(x.aktiv) }).catch(() => {})
    }
    load()
    const timer = setInterval(load, 300_000)
    return () => clearInterval(timer)
  }, [me])

  // Geteilte Ordner über der Grenze: ein Hinweis für den Besitzer und, für
  // alle Ordner, für die Verwaltung. Gemessen wird alle zehn Minuten.
  useEffect(() => {
    if (!me) return
    const load = () => { api.freigabeHinweise().then(setOrdnerHinweis).catch(() => {}) }
    load()
    const timer = setInterval(load, 300_000)
    return () => clearInterval(timer)
  }, [me])

  // Die Gedächtnis-Erweiterung bekommt einen eigenen Punkt, wenn sie diesem
  // Menschen eine Ansicht anbietet (siehe screens/Erinnerungen.tsx).
  useEffect(() => {
    if (!me) return
    api.erweiterungAnsichten()
      .then((a) => setGedaechtnis(a.find((x) => x.slug === GEDAECHTNIS && x.ort === 'konto') ?? null))
      .catch(() => setGedaechtnis(null))
  }, [me])

  // Für den App-Umschalter im Viewer wird der Katalog gebraucht.
  useEffect(() => {
    if (!me) return
    api.templates().then(setTemplates).catch(() => {})
  }, [me])

  /** Öffnet eine Session in einem eigenen Tab.
   *
   * Früher ersetzte die Ansicht das Dashboard. Das war unpraktisch, sobald
   * jemand mehr als eine Anwendung offen hat: Zurück zum Dashboard hiess, die
   * laufende Anwendung zu verlassen. Ein Tab je Anwendung entspricht dem, was
   * Leute von ihrem Desktop kennen — und der Weg zurück ist ein Klick auf den
   * ersten Tab.
   */
  function openSession(s: Session, stream?: Stream) {
    openInTab(viewPath(s.id, stream?.display_num))
  }

  function logout() {
    // Der ganze Weg liegt im Server: /api/auth/oidc/logout beendet die
    // OTA-Sitzung, schickt den Browser zu Keycloak und von dort auf die
    // Anmeldeseite zurück.
    //
    // Vorher endete hier nur die OTA-Sitzung. Das fühlte sich an, als
    // passierte nichts: Keycloaks Sitzung lief weiter, und der nächste Klick
    // meldete denselben Menschen wortlos wieder an.
    //
    // Und **ohne** `setMe(null)` davor. Das war ein Wettlauf: Der leere
    // Zustand liess sofort neu zeichnen, die Weiterleitung zur Anmeldung
    // feuerte noch im selben Bild, und man war abgemeldet und im selben
    // Moment wieder angemeldet.
    window.location.href = '/api/auth/oidc/logout'
  }

  if (checking) {
    return (
      <div className="boot">
        <img className="boot__mark" src={marke.logo_url ?? '/icon.svg'} alt="" aria-hidden="true" />
        <span className="silk">{nichtErreichbar
          ? t('{name} ist gerade nicht erreichbar, vermutlich ein Neustart. Einen Moment, die Seite versucht es von selbst wieder…', { name: marke.name })
          : t('{name} startet…', { name: marke.name })}</span>
      </div>
    )
  }

  if (!me) {
    const fertig = (u: Me) => { setMe(u); toast(t('Willkommen, {name}', { name: u.username })) }

    // Der Notzugang. Eigene Adresse, damit ihn niemand versehentlich benutzt
    // — und damit er da ist, wenn Keycloak es nicht ist (auth-roadmap.md §5.2).
    if (route.kind === 'notfall') return <Login onDone={fertig} notfall />

    // `/login` ist der Landeplatz und **zugleich** die lokale Anmeldung.
    //
    // Beides in einem, weil es solange beides sein muss: Ohne Landeplatz
    // liefe der Browser bei einem Fehler in eine Schleife — weiterleiten,
    // scheitern, wieder weiterleiten. Und ohne lokale Maske käme bis zur
    // Übernahme der Bestandskonten (auth-roadmap.md §5.1) niemand mehr
    // herein, der noch nicht in Keycloak steht. Genau hier wäre der
    // Administrator ausgesperrt, der diesen Umbau macht.
    //
    // Mit der Übernahme fällt dieser Weg weg; übrig bleibt der Notzugang.
    if (route.kind === 'login') return <Login onDone={fertig} fehler={route.fehler} />

    // Der Normalfall: hinüber zu Keycloak. Die Adresse, auf der wir stehen,
    // geht mit — wer auf eine Desktop-Verknüpfung geklickt hat, landet danach
    // in seiner Anwendung und nicht im Dashboard.
    window.location.replace(anmeldePfad())
    return (
      <div className="boot">
        <img className="boot__mark" src={marke.logo_url ?? '/icon.svg'} alt="" aria-hidden="true" />
        <span className="silk">{t('Anmeldung wird geöffnet…')}</span>
      </div>
    )
  }

  // Angemeldet und auf einer Anmeldeadresse: Da gibt es nichts mehr zu tun.
  if (route.kind === 'login' || route.kind === 'notfall') {
    window.location.replace('/')
    return <div className="boot"><span className="silk">{t('Einen Moment…')}</span></div>
  }

  if (route.kind !== 'app') {
    return (
      <>
        <StandaloneViewer route={route} onToast={toast} />
        <Toasts items={toasts} />
      </>
    )
  }

  // Die gemeinsame Ablage hängt nicht am Administrator, sondern am Recht:
  // Wer Images oder Vorlagen verwaltet, verteilt auch, was hineingehört.
  const darfVerteilen = me.is_admin
    || me.permissions.includes('images.manage')
    || me.permissions.includes('templates.manage')
  const darfAnwendungen = me.is_admin || me.permissions.includes('anwendungen.verwalten')
  /* Von den Web-Anwendungen zu den erlaubten Zielen: Die Einstellungen laden
     erst, deshalb wird kurz nach dem Abschnitt gesucht, statt ihn blind
     anzuspringen. */
  function zuDenZielen() {
    setView('settings')
    let versuche = 0
    const suchen = () => {
      const ziel = document.getElementById('erlaubte-ziele')
      if (ziel) ziel.scrollIntoView({ behavior: 'smooth', block: 'start' })
      else if (++versuche < 20) setTimeout(suchen, 100)
    }
    setTimeout(suchen, 50)
  }

  const visible = NAV.filter((n) =>
    n.id === 'storage' ? darfVerteilen
      : n.id === 'webapps' ? darfAnwendungen
      : n.id === 'dsgvo' ? dsgvo
      : n.id === 'meineki' ? kiStatistik
      : n.id === 'datenschutz' ? (me.is_admin || me.permissions.includes('datenschutz.pruefen'))
        : !n.adminOnly || me.is_admin)

  /* Der Rückfall auf das Dashboard fängt den Fall ab, dass jemand seine
     Rechte verliert, während eine Verwaltungsansicht offen ist.
     `account` steht bewusst nicht in NAV — es ist keine Ansicht der Anlage,
     sondern die des eigenen Kontos — muss hier aber trotzdem gelten. Ohne
     diese Ausnahme sprang der Punkt „Mein Konto" wirkungslos zurück. */
  const outsideNav: View[] = ['account', ...(gedaechtnis ? ['erinnerungen' as View] : [])]
  const current = visible.some((n) => n.id === view) || outsideNav.includes(view)
    ? view : 'dashboard'
  const freePct = host ? (host.memory_available / host.memory_total) * 100 : null

  return (
    <div className="shell">
      <nav className="rail" aria-label={t('Hauptnavigation')}>
        {/* Das Symbol der Anwendung, nicht nachgezeichnet: Es bringt seine
            eigene Fläche mit, deshalb sitzt es ohne Hintergrund hier. Ist ein
            eigenes Zeichen hinterlegt, steht es hier statt dessen — auf
            derselben Fläche, deshalb `object-fit: contain`: Ein breiter
            Schriftzug wird dann klein, aber nicht verzerrt. */}
        <img className="rail__mark" src={marke.logo_url ?? '/icon.svg'} alt="" aria-hidden="true" />

        {visible.map((n) => (
          <button key={n.id} className={`rail__btn${current === n.id ? ' is-on' : ''}`}
            ref={n.id === 'news' ? newsKnopf : undefined}
            onClick={() => setView(n.id)} aria-current={current === n.id ? 'page' : undefined}>
            <span className="rail__glyph" aria-hidden="true">{n.glyph}</span>
            <span className="rail__cap">{t(n.cap)}</span>
            {n.id === 'news' && newsNeu > 0 && current !== 'news' && (
              <span className="rail__badge" title={t('{n} neue Beiträge', { n: newsNeu })}>
                {newsNeu > 9 ? '9+' : newsNeu}
              </span>
            )}
          </button>
        ))}

        {/* Wichtige News, noch nicht bestätigt. Auf der News-Seite selbst
            nicht: Dort steht der Beitrag rot umrandet mit dem Kästchen, und
            die Fahne läge über dem Text. */}
        {newsWichtig > 0 && current !== 'news' && visible.some((n) => n.id === 'news') && (
          <WichtigFahne anker={newsKnopf} anzahl={newsWichtig} onClick={() => setView('news')} />
        )}

        <div className="rail__spacer" />

        {gedaechtnis && (
          <button className={`rail__btn${current === 'erinnerungen' ? ' is-on' : ''}`}
            onClick={() => setView('erinnerungen')}
            aria-current={current === 'erinnerungen' ? 'page' : undefined}>
            <span className="rail__glyph" aria-hidden="true">✧</span>
            <span className="rail__cap">opencode<br />{t('Erinnerungen')}</span>
          </button>
        )}

        <button className={`rail__btn${current === 'account' ? ' is-on' : ''}`}
          onClick={() => setView('account')}
          aria-current={current === 'account' ? 'page' : undefined}>
          <span className="rail__glyph" aria-hidden="true">◔</span>
          <span className="rail__cap">{t('Mein Konto')}</span>
        </button>

        <ThemeSwitch />

        <button className="rail__btn" onClick={() => void logout()}
          title={t('Abmelden ({name})', { name: me.username })}>
          <span className="rail__glyph" aria-hidden="true">⇥</span>
          <span className="rail__cap">{t('Abmelden')}</span>
        </button>

        {freePct !== null && host && (
          <div className="rail__host" title={t('{free} GB von {total} GB frei',
            { free: gb(host.memory_available), total: gb(host.memory_total, 0) })}>
            <span className={`led ${freePct < 15 ? 'led--fail' : 'led--live'}`}>
              <span className="led__dot" aria-hidden="true" />
            </span>
            <b className="data">{Math.round(freePct)}%</b>
            <span className="silk" style={{ fontSize: 8 }}>{t('frei')}</span>
          </div>
        )}
      </nav>

      <main className="main">
        <LangSwitch />
        {me.must_change_password && (
          <PasswordGate onDone={() => setMe({ ...me, must_change_password: false })} onToast={toast} />
        )}
        {/* Kein Riegel vor der ganzen Oberfläche: Der Weg zur Einrichtung
            führt durch sie hindurch. Der Riegel sitzt beim Start einer
            Session, wo er auch serverseitig hält. */}
        {me.must_setup_totp && !me.must_change_password && (
          <div className="gate-note" role="status">
            <b>{t('Zweiter Faktor ist für deine Gruppe Pflicht.')}</b>
            <span>{t('Bis er eingerichtet ist, lässt sich kein Arbeitsplatz starten.')}</span>
            <button className="btn btn--sm btn--primary" onClick={() => setView('account')}>
              {t('Jetzt einrichten')}
            </button>
          </div>
        )}
        {ordnerHinweis && ordnerHinweis.eigene.length > 0 && current !== 'freigaben' && (
          <div className="gate-note" role="status">
            <b>{ordnerHinweis.eigene.length === 1
              ? t('Dein geteilter Ordner „{name}“ belegt {size}.', { name: ordnerHinweis.eigene[0].name, size: size(ordnerHinweis.eigene[0].groesse) })
              : t('{n} deiner geteilten Ordner sind zu groß.', { n: ordnerHinweis.eigene.length })}</b>
            <span>{t('Vorgesehen sind höchstens {size} je Ordner. Bitte räum auf.', { size: size(ordnerHinweis.grenze_bytes) })}</span>
            <button className="btn btn--sm" onClick={() => setView('freigaben')}>{t('Ansehen')}</button>
          </div>
        )}
        {ordnerHinweis && ordnerHinweis.verwaltung.length > 0 && (current === 'dashboard' || current === 'monitor' || current === 'settings') && (
          <div className="gate-note" role="status">
            <b>{t('Geteilte Ordner über {size}:', { size: size(ordnerHinweis.grenze_bytes) })}</b>
            <span>{ordnerHinweis.verwaltung.slice(0, 5).map((o) => `${o.besitzer}/${o.name} (${size(o.groesse)})`).join(', ')}
              {ordnerHinweis.verwaltung.length > 5 && ` ${t('und {n} weitere', { n: ordnerHinweis.verwaltung.length - 5 })}`}</span>
          </div>
        )}
        {current === 'dashboard' && (
          <Dashboard me={me} onOpen={openSession} onToast={toast}
            onSoftware={() => setView('software')} />
        )}
        {current === 'news' && <News onToast={toast} onGelesen={() => setNewsNeu(0)} onWichtig={setNewsWichtig} />}
        {current === 'workspaces' && <Workspaces onToast={toast} />}
        {current === 'webapps' && <WebApps onToast={toast}
          zuEinstellungen={visible.some((n) => n.id === 'settings') ? zuDenZielen : undefined} />}
        {current === 'images' && <Images onToast={toast} />}
        {current === 'registries' && <Registries onToast={toast} />}
        {current === 'paketquellen' && <Paketquellen onToast={toast} />}
        {current === 'storage' && (
          <Storage onToast={toast}
            canWrite={me.is_admin || me.permissions.includes('images.manage')
              || me.permissions.includes('templates.manage')} />
        )}
        {current === 'files' && (
          <Storage onToast={toast} shelf="eigen" canWrite />
        )}
        {current === 'freigaben' && <Freigaben onToast={toast} />}
        {current === 'people' && <People onToast={toast} />}
        {current === 'monitor' && <Monitor onToast={toast}
          darfTerminal={!!me && (me.is_admin || me.permissions.includes('arbeitsplatz.terminal'))} />}
        {current === 'software' && <Softwaremonitoring onToast={toast} />}
        {current === 'kisicherheit' && <KiSicherheit onToast={toast} onEinstellungen={(abschnitt: string) => {
          setView('settings')
          let versuche = 0
          const suchen = () => {
            const ziel = document.getElementById(abschnitt)
            if (ziel) ziel.scrollIntoView({ behavior: 'smooth', block: 'start' })
            else if (++versuche < 20) setTimeout(suchen, 100)
          }
          setTimeout(suchen, 50)
        }} />}
        {current === 'netz' && <Netz onToast={toast} />}
        {current === 'settings' && <Settings onToast={toast} />}
        {current === 'account' && <Account me={me} onMe={setMe} onToast={toast} />}
        {current === 'erinnerungen' && gedaechtnis && <Erinnerungen ansicht={gedaechtnis} />}
        {current === 'help' && <Help onToast={toast} />}
        {current === 'dsgvo' && <Dsgvo onToast={toast} />}
        {current === 'datenschutz' && <Datenschutz onToast={toast} onHinweis={() => setView('dsgvo')} />}
        {current === 'meineki' && <MeineKiNutzung onToast={toast} />}
      </main>

      <Toasts items={toasts} />
    </div>
  )
}

/** Sprachumschalter, oben rechts über dem Inhalt.
 *
 * Bewusst zwei sichtbare Schalter statt eines Klapp-Menüs: Bei genau zwei
 * Möglichkeiten ist die aktuelle Sprache damit auf einen Blick zu sehen, und
 * der Wechsel kostet einen Klick statt zwei. Die Wahl gilt in diesem
 * Browser; wer nie wählt, bekommt die Standardsprache aus den Einstellungen.
 */
function LangSwitch() {
  const current = useLang()
  return (
    <div className="lang-ecke" role="radiogroup" aria-label={t('Sprache')}>
      {(['de', 'en'] as Lang[]).map((l) => (
        <button key={l} type="button" role="radio" aria-checked={current === l}
          className={`lang-ecke__opt${current === l ? ' is-on' : ''}`}
          title={l === 'de' ? 'Deutsch' : 'English'}
          onClick={() => {
            setLang(l)
            // Auch am Konto merken, für den nächsten Rechner. Scheitert das,
            // gilt die Wahl trotzdem hier.
            api.setLocale(l).catch(() => { /* nicht schlimm */ })
          }}>
          {l.toUpperCase()}
        </button>
      ))}
    </div>
  )
}

/**
 * Dunkel, hell oder „wie der Rechner".
 *
 * Drei sichtbare Schalter, wie bei der Sprache: Bei so wenigen Zuständen ist
 * der aktuelle damit auf einen Blick zu erkennen, und ein Klappmenü wäre ein
 * Klick mehr für etwas, das man selten ändert.
 */
function ThemeSwitch() {
  const current = useTheme()
  const namen: Record<Theme, string> = {
    system: t('Wie der Rechner'),
    hell: t('Hell'),
    dunkel: t('Dunkel'),
  }
  const zeichen: Record<Theme, string> = { system: '◐', hell: '☀', dunkel: '☾' }
  return (
    <div className="rail__lang" role="radiogroup" aria-label={t('Gewand')}>
      {(['system', 'hell', 'dunkel'] as Theme[]).map((v) => (
        <button key={v} type="button" role="radio" aria-checked={current === v}
          className={`rail__langopt${current === v ? ' is-on' : ''}`}
          title={namen[v]} aria-label={namen[v]}
          onClick={() => setTheme(v)}>
          <span aria-hidden="true">{zeichen[v]}</span>
        </button>
      ))}
    </div>
  )
}

function Toasts({ items }: { items: Toast[] }) {
  return (
    <div className="toasts" role="status" aria-live="polite">
      {items.map((t) => (
        <div key={t.id} className={`toast${t.tone === 'bad' ? ' toast--bad' : ''}`}>
          <span className={`led ${t.tone === 'bad' ? 'led--fail' : 'led--live'}`}>
            <span className="led__dot" aria-hidden="true" />
          </span>
          {t.msg}
        </div>
      ))}
    </div>
  )
}

/** Erzwungener Passwortwechsel nach dem ersten Login. */
function PasswordGate({ onDone, onToast }: {
  onDone: () => void
  onToast: (m: string, tone?: 'ok' | 'bad') => void
}) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.changePassword(current, next)
      onToast(t('Passwort geändert'))
      onDone()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t('Wechsel fehlgeschlagen'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="scrim" />
      <form className="drawer" style={{ width: 'min(460px, 100vw)' }} onSubmit={submit}>
        <header className="drawer__head">
          <div>
            <h2 className="h-card">{t('Passwort ändern')}</h2>
            <p className="sub" style={{ marginTop: 4 }}>
              {t('Dein Konto wurde mit einem Einmal-Passwort angelegt. Bitte vergib ein eigenes.')}
            </p>
          </div>
        </header>
        <div className="drawer__body">
          <label className="field">
            <span className="field__label" style={{ display: 'block', marginBottom: 8 }}>{t('Aktuelles Passwort')}</span>
            <div className="row-item">
              <input type="password" value={current} required autoFocus
                onChange={(e) => setCurrent(e.target.value)} />
            </div>
          </label>
          <label className="field">
            <span className="field__label" style={{ display: 'block', marginBottom: 8 }}>{t('Neues Passwort')}</span>
            <div className="row-item">
              <input type="password" value={next} required
                onChange={(e) => setNext(e.target.value)} />
            </div>
            <p className="field__hint">{t('Mindestens 12 Zeichen.')}</p>
          </label>
          {error && <p className="login__error" role="alert">{error}</p>}
        </div>
        <footer className="drawer__foot">
          <button className="btn btn--primary" disabled={busy}>
            {busy ? t('Wird gespeichert…') : t('Passwort setzen')}
          </button>
        </footer>
      </form>
    </>
  )
}
