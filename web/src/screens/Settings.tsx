import { useEffect, useRef, useState } from 'react'
import { CapacityFader, Field, Segmented, Toggle } from '../components/controls'
import { ApiError, api, type GlobalSettings } from '../lib/api'
import { VORGABE, setzeMarke, useMarke } from '../lib/branding'
import { idleLabel } from '../lib/format'
import { Directory } from './Directory'
import { GitEinstellungen } from '../components/GitEinstellungen'
import { IdeAiEinstellungen } from '../components/IdeAiEinstellungen'
import { OpencodeEinstellungen } from '../components/OpencodeEinstellungen'
import { KiSicherheitEinstellungen } from '../components/KiSicherheitEinstellungen'
import { SyslogEinstellungen } from '../components/SyslogEinstellungen'
import { ErweiterungenEinstellungen } from '../components/ErweiterungenEinstellungen'
import { t, useLang, type Lang } from '../lib/i18n'

/** Die Reiter, in dieser Reihenfolge. Was dazukommt, gehört in einen davon. */
const REITER = [
  { id: 'allgemein', name: 'Allgemein' },
  { id: 'anmeldung', name: 'Anmeldung' },
  { id: 'dateien', name: 'Dateien und Platz' },
  { id: 'anwendungen', name: 'Anwendungen' },
  { id: 'git', name: 'Git' },
  { id: 'ki', name: 'KI' },
  { id: 'protokoll', name: 'Protokoll und Löschen' },
] as const
type Reiter = typeof REITER[number]['id']

/** Abschnitte, die von anderswo angesprungen werden, und ihr Reiter. */
const ABSCHNITT: Record<string, Reiter> = {
  'erlaubte-ziele': 'anwendungen', erweiterungen: 'anwendungen', git: 'git',
  'ide-ai': 'ki', opencode: 'ki', 'ki-sicherheit': 'ki', syslog: 'protokoll',
  'konto-loeschen': 'protokoll',
}
const MERKER = 'ota.einstellungen.reiter'

/**
 * Was im laufenden Betrieb umstellbar ist.
 *
 * Alles hier gilt für die ganze Anlage, nicht für eine Session — deshalb ein
 * eigener Platz und kein Winkel in „Betrieb".
 */
export function Settings({ onToast, abschnitt }: {
  onToast: (m: string, tone?: 'ok' | 'bad') => void
  /** Von anderswo angesprungen: der Reiter dazu, dann dorthin rollen. */
  abschnitt?: { id: string; n: number }
}) {
  useLang()
  const [data, setData] = useState<GlobalSettings | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  // Der zuletzt gewählte Reiter bleibt für diese Browsersitzung.
  const [reiter, setReiter] = useState<Reiter>(() => {
    const m = sessionStorage.getItem(MERKER)
    return REITER.some((r) => r.id === m) ? m as Reiter : 'allgemein'
  })
  function waehlen(r: Reiter) {
    setReiter(r)
    sessionStorage.setItem(MERKER, r)
  }

  useEffect(() => {
    if (!abschnitt || !ABSCHNITT[abschnitt.id]) return
    waehlen(ABSCHNITT[abschnitt.id])
    // Erst nach dem Zeichnen gibt es den Abschnitt; die Daten laden vielleicht noch.
    let versuche = 0
    const suchen = () => {
      const ziel = document.getElementById(abschnitt.id)
      if (ziel) ziel.scrollIntoView({ behavior: 'smooth', block: 'start' })
      else if (++versuche < 20) setTimeout(suchen, 100)
    }
    const uhr = setTimeout(suchen, 50)
    return () => clearTimeout(uhr)
  }, [abschnitt])

  useEffect(() => {
    api.settings().then(setData)
      .catch((err) => setFailed(err instanceof ApiError ? err.message : t('Laden fehlgeschlagen')))
  }, [])

  async function save(patch: Partial<GlobalSettings>, note: string) {
    const before = data
    // Sofort anzeigen: Ein Regler, der erst nach der Antwort springt, fühlt
    // sich kaputt an. Bei einem Fehler geht er zurück.
    setData((d) => (d ? { ...d, ...patch } : d))
    try {
      setData(await api.saveSettings(patch))
      onToast(note)
    } catch (err) {
      setData(before)
      onToast(err instanceof ApiError ? err.message : t('Speichern fehlgeschlagen'), 'bad')
    }
  }

  if (failed) {
    return (
      <div className="wrap"><div className="empty">
        <p className="empty__title">{t('Konnte nicht geladen werden')}</p>
        <p className="empty__body">{failed}</p>
      </div></div>
    )
  }
  if (!data) return <div className="wrap"><p className="sub">{t('Wird geladen…')}</p></div>

  const steps = data.auth_idle_steps
  const index = Math.max(0, steps.indexOf(data.auth_idle_minutes))

  return (
    <div className="wrap">
      <header className="topbar">
        <div>
          <p className="silk" style={{ marginBottom: 6 }}>{t('Verwaltung')}</p>
          <h1 className="h-page">{t('Einstellungen')}</h1>
        </div>
      </header>

      <div className="wb__tabs" role="tablist" aria-label={t('Bereiche der Einstellungen')}>
        {REITER.map((r) => (
          <button key={r.id} type="button" role="tab" aria-selected={reiter === r.id}
            className={`wb__tab${reiter === r.id ? ' is-on' : ''}`} onClick={() => waehlen(r.id)}>
            {t(r.name)}
          </button>
        ))}
      </div>

      <div role="tabpanel">
      {reiter === 'allgemein' && (<>
      <div className="section__head">
        <span className="silk">{t('Sprache')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 620, marginBottom: 26 }}>
        <Standardsprache onToast={onToast} />
      </div>

      <div className="section__head" style={{ marginTop: 30 }}>
        <span className="silk">{t('Marke')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 620 }}>
        <MarkeAendern onToast={onToast} />
      </div>
      </>)}

      {reiter === 'anmeldung' && (<>
      <div className="section__head">
        <span className="silk">{t('Anmeldung')}</span><span className="section__rule" />
      </div>

      <div className="panel" style={{ padding: '18px 20px', maxWidth: 620 }}>
        <Field
          label={t('Abmelden nach Untätigkeit')}
          hint={t('Die Frist läuft nur, solange niemand etwas tut. Wer in einer Session arbeitet, wird nicht abgemeldet — jede Anfrage schiebt sie nach vorn.')}>
          <CapacityFader
            aria-label={t('Abmelden nach Untätigkeit')}
            value={index} min={0} max={steps.length - 1} step={1}
            format={(i) => idleLabel(steps[i])}
            ticks={steps.map((_, i) => i)}
            tickLabel={(i) => idleLabel(steps[i])}
            onChange={(i) => void save({ auth_idle_minutes: steps[i] },
              t('Anmeldefrist auf {value} gesetzt', { value: idleLabel(steps[i]) }))} />
        </Field>

        <p className="note-info" style={{ marginTop: 6 }}>
          {t('Gilt ab der nächsten Anmeldung und für jede Sitzung, die danach weiterläuft. Bereits ausgestellte Zugänge behalten ihre alte Frist bis zu ihrer nächsten Verlängerung.')}
        </p>
      </div>

      <div className="section__head" style={{ marginTop: 30 }}>
        <span className="silk">{t('Anmeldung und Verzeichnis')}</span>
        <span className="section__rule" />
      </div>
      <div style={{ maxWidth: 620 }}>
        <Directory onToast={onToast} />
      </div>
      </>)}

      {reiter === 'dateien' && (<>
      <div className="section__head">
        <span className="silk">{t('Ablagen')}</span><span className="section__rule" />
      </div>
      <div className="panel" style={{ padding: '18px 20px', maxWidth: 620 }}>
        <Field
          label={t('Gruppenlaufwerke')}
          hint={data.gruppenlaufwerke
            ? t('Je Gruppe ein gemeinsames Laufwerk, im Browser unter Meine Ablage und im Arbeitsplatz unter ~/Gruppen. Welche Gruppen eines bekommen, steht in der jeweiligen Gruppe unter Nutzer → Gruppen; ob ein Workspace sie einhängt, in seinen Ressourcen.')
            : t('Abgeschaltet: Niemand sieht die Laufwerke im Browser, und neu gestartete Arbeitsplätze bekommen keine. Die Dateien bleiben auf der Platte und sind nach dem Einschalten wieder da.')}>
          <Toggle on={data.gruppenlaufwerke}
            name={t('Gruppenlaufwerke anbieten')}
            note={t('Für die ganze Anlage')}
            onChange={(v) => void save({ gruppenlaufwerke: v },
              v ? t('Gruppenlaufwerke eingeschaltet') : t('Gruppenlaufwerke abgeschaltet'))} />
        </Field>
        <Field
          label={t('Größe je geteiltem Ordner')}
          hint={t('Wird alle zehn Minuten gemessen. Liegt ein Ordner darüber, sehen der Besitzer und die Verwaltung einen Hinweis. Gesperrt wird nichts: Aufräumen muss möglich bleiben.')}>
          <div className="chips" role="radiogroup" aria-label={t('Größe je geteiltem Ordner')}>
            {(data.freigabe_stufen ?? [1, 5, 10, 0]).map((gb) => (
              <button key={gb} type="button" role="radio" aria-checked={data.freigabe_gb === gb}
                className={`chip${data.freigabe_gb === gb ? ' is-on' : ''}`}
                onClick={() => void save({ freigabe_gb: gb },
                  gb === 0 ? t('Geteilte Ordner ohne Grenze')
                    : t('Geteilte Ordner: Hinweis ab {n} GB', { n: gb }))}>
                {gb === 0 ? t('ohne Grenze') : `${gb} GB`}
              </button>
            ))}
          </div>
        </Field>
      </div>

      <div className="section__head" style={{ marginTop: 30 }}>
        <span className="silk">{t('Platz')}</span><span className="section__rule" />
      </div>

      <div className="panel" style={{ padding: '18px 20px', maxWidth: 620 }}>
        <Field
          label={t('Kontingent je Zuhause')}
          hint={t('Wie viel ein Nutzer in seinem Home belegen darf. Wer darüber liegt, startet keine neue Session mehr — laufende bleiben unberührt. 0 schaltet die Grenze ab.')}>
          <div className="numfield">
            <input type="number" min={0} max={10000} step={1}
              aria-label={t('Kontingent je Zuhause')}
              value={data.profile_quota_gb}
              onChange={(e) => setData({ ...data, profile_quota_gb: Number(e.target.value) })}
              onBlur={(e) => void save({ profile_quota_gb: Number(e.target.value) },
                Number(e.target.value) === 0
                  ? t('Kontingent abgeschaltet')
                  : t('Kontingent auf {n} GB gesetzt', { n: e.target.value }))} />
            <span className="numfield__unit">{t('GB')}</span>
          </div>
        </Field>

        <Field
          label={t('Untergrenze für den freien Plattenplatz')}
          hint={t('Fällt der freie Platz auf dem Host darunter, startet keine Session mehr. Ein volles Dateisystem bringt laufende Arbeitsplätze zum Stehen — das hier ist die Bremse davor. 0 schaltet sie ab.')}>
          <div className="numfield">
            <input type="number" min={0} max={10000} step={1}
              aria-label={t('Untergrenze für den freien Plattenplatz')}
              value={data.disk_floor_gb}
              onChange={(e) => setData({ ...data, disk_floor_gb: Number(e.target.value) })}
              onBlur={(e) => void save({ disk_floor_gb: Number(e.target.value) },
                Number(e.target.value) === 0
                  ? t('Untergrenze abgeschaltet')
                  : t('Untergrenze auf {n} GB gesetzt', { n: e.target.value }))} />
            <span className="numfield__unit">{t('GB')}</span>
          </div>
        </Field>

        <p className="note-info" style={{ marginTop: 6 }}>
          {t('Beides wirkt beim Start einer Session, nicht beim Schreiben einer Datei. Es ist kein Dateisystem-Kontingent — wer schon drin ist, kann weiter schreiben.')}
        </p>

      </div>
      </>)}

      {reiter === 'anwendungen' && (<>
      <div className="section__head" id="erlaubte-ziele">
        <span className="silk">{t('Anwendungen')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 620 }}>
        <ErlaubteZiele ziele={data.app_origins}
          speichern={(neu, note) => save({ app_origins: neu }, note)} />
      </div>

      <div className="section__head" style={{ marginTop: 30 }} id="erweiterungen">
        <span className="silk">{t('Erweiterungen')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 760 }}>
        <ErweiterungenEinstellungen onToast={onToast} />
      </div>
      </>)}

      {reiter === 'git' && (<>
      <div className="section__head" id="git">
        <span className="silk">{t('Git')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 620 }}>
        <GitEinstellungen onToast={onToast} />
      </div>
      </>)}

      {reiter === 'ki' && (<>
      <div className="section__head" id="ide-ai">
        <span className="silk">{t('IDE-AI')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 760 }}>
        <IdeAiEinstellungen onToast={onToast} />
      </div>

      <div className="section__head" style={{ marginTop: 30 }} id="opencode">
        <span className="silk">{t('opencode')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 760 }}>
        <OpencodeEinstellungen onToast={onToast} />
      </div>

      <div className="section__head" style={{ marginTop: 30 }} id="ki-sicherheit">
        <span className="silk">{t('KI-Sicherheit')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 760 }}>
        <KiSicherheitEinstellungen onToast={onToast} />
      </div>
      </>)}

      {reiter === 'protokoll' && (<>
      <div className="section__head" id="syslog">
        <span className="silk">{t('Protokoll an Syslog')}</span><span className="section__rule" />
      </div>
      <div style={{ maxWidth: 760 }}>
        <SyslogEinstellungen onToast={onToast} />
      </div>

      <div className="section__head" style={{ marginTop: 30 }} id="konto-loeschen">
        <span className="silk">{t('Löschen von Konten')}</span><span className="section__rule" />
      </div>

      <div className="panel" style={{ padding: '18px 20px', maxWidth: 620 }}>
        <Field
          label={t('Zuhause und Ablage eines gelöschten Kontos')}
          hint={t('„Behalten“ lässt die Daten auf der Platte; gelöscht wird dann von Hand nach dem Löschkonzept. „Löschen“ legt sie beim Löschen des Kontos in einen Papierkorb und entfernt sie nach der Frist endgültig, samt den Sicherungen dieses Kontos.')}>
          <Segmented
            label={t('Zuhause und Ablage eines gelöschten Kontos')}
            value={data.konto_daten_loeschen ? 'loeschen' : 'behalten'}
            options={[
              { value: 'behalten', label: t('Behalten') },
              { value: 'loeschen', label: t('Löschen'), tone: 'halt' },
            ]}
            onChange={(v) => void save({ konto_daten_loeschen: v === 'loeschen' },
              v === 'loeschen'
                ? t('Daten gelöschter Konten werden gelöscht')
                : t('Daten gelöschter Konten bleiben bestehen'))} />
        </Field>

        {data.konto_daten_loeschen && (
          <Field
            label={t('Frist bis zum endgültigen Löschen')}
            hint={t('So lange lässt sich ein Irrtum noch rückgängig machen (Handbuch, Kapitel 08). 0 löscht sofort beim Löschen des Kontos.')}>
            <div className="numfield">
              <input type="number" min={0} max={365} step={1}
                aria-label={t('Frist bis zum endgültigen Löschen')}
                value={data.konto_daten_frist_tage}
                onChange={(e) => setData({ ...data, konto_daten_frist_tage: Number(e.target.value) })}
                onBlur={(e) => void save({ konto_daten_frist_tage: Number(e.target.value) },
                  Number(e.target.value) === 0
                    ? t('Daten gelöschter Konten werden sofort gelöscht')
                    : t('Frist auf {n} Tage gesetzt', { n: e.target.value }))} />
              <span className="numfield__unit">{t('Tage')}</span>
            </div>
          </Field>
        )}

        <p className="note-info" style={{ marginTop: 6 }}>
          {t('Gilt für Konten, die ab jetzt gelöscht werden. Das Konto in der zentralen Anmeldung und in OTA-Git wird weiterhin nur gesperrt. Open WebUI ist eine eigene Anwendung; dort bleibt das Konto, bis es jemand löscht.')}
        </p>
      </div>
      </>)}

      </div>
    </div>
  )
}

/**
 * Wohin Web-Anwendungen ihre Anmeldung schicken dürfen.
 *
 * Geprüft wird in der API — beim Speichern dieser Liste (nur Herkünfte, ohne
 * Pfad) und beim Anlegen einer Anwendung (die Rückadresse muss hier stehen).
 * Das Formular prüft nur vor, damit ein Tippfehler nicht erst als Meldung
 * vom Server zurückkommt.
 */
function ErlaubteZiele({ ziele, speichern }: {
  ziele: string[]
  speichern: (neu: string[], note: string) => Promise<void>
}) {
  const [eingabe, setEingabe] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)

  function herkunft(roh: string): string | null {
    try {
      const u = new URL(roh.trim())
      if (u.protocol !== 'https:' && u.protocol !== 'http:') return null
      if (u.pathname !== '/' || u.search || u.hash) return null
      return u.origin
    } catch {
      return null
    }
  }

  async function hinzufuegen() {
    const h = herkunft(eingabe)
    if (!h) {
      setFehler(t('Erwartet wird eine Herkunft wie https://ai.firma.de — mit Schema, ohne Pfad.'))
      return
    }
    setFehler(null)
    if (!ziele.includes(h)) await speichern([...ziele, h], t('{ziel} ist als Ziel erlaubt', { ziel: h }))
    setEingabe('')
  }

  return (
    <div className="panel" style={{ padding: '18px 20px' }}>
      <Field
        label={t('Erlaubte Ziele')}
        hint={t('Dorthin dürfen Web-Anwendungen ihre Anmeldung schicken: Die Rückadresse einer Anwendung muss mit einer dieser Herkünfte beginnen. Leer heisst: nirgends.')}>
        {ziele.length === 0 ? (
          <p className="field__hint" style={{ margin: '4px 0 10px' }}>{t('Noch kein Ziel erlaubt.')}</p>
        ) : (
          <ul style={{ listStyle: 'none', padding: 0, margin: '4px 0 10px' }}>
            {ziele.map((z) => (
              <li key={z} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '4px 0' }}>
                <code style={{ flex: 1, overflowWrap: 'anywhere' }}>{z}</code>
                {z.startsWith('http://') && <span className="silk data">{t('unverschlüsselt')}</span>}
                <button className="btn btn--sm btn--ghost"
                  aria-label={t('{ziel} entfernen', { ziel: z })}
                  onClick={() => void speichern(ziele.filter((x) => x !== z),
                    t('{ziel} ist nicht mehr erlaubt', { ziel: z }))}>
                  {t('Entfernen')}
                </button>
              </li>
            ))}
          </ul>
        )}
        <form style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}
          onSubmit={(e) => { e.preventDefault(); void hinzufuegen() }}>
          <input style={{ flex: '1 1 240px' }} value={eingabe} placeholder="https://ai.firma.de"
            aria-label={t('Neues Ziel')} onChange={(e) => { setEingabe(e.target.value); setFehler(null) }} />
          <button type="submit" className="btn btn--sm btn--primary" disabled={!eingabe.trim()}>
            {t('Hinzufügen')}
          </button>
        </form>
        {fehler && <p className="field__hint" style={{ color: 'var(--bad, #e5484d)' }}>{fehler}</p>}
      </Field>
      <p className="note-info" style={{ marginTop: 6 }}>
        {t('Ein Ziel mit http:// ist erlaubt, aber dann geht der Anmeldecode im Klartext über die Leitung. Bestehende Anwendungen bleiben angelegt, wenn ihr Ziel hier entfernt wird; neu anlegen oder ändern lassen sie sich dann nicht mehr.')}
      </p>
    </div>
  )
}

/**
 * Name, Farbe und Zeichen der Anlage.
 *
 * Bewusst der letzte Abschnitt und bewusst klein gehalten: Das hier ist kein
 * Baukasten für Gestaltung. Drei Dinge entscheiden, ob sich eine Anlage nach
 * „unser Werkzeug" anfühlt — wie sie heisst, welche Farbe sie hat und welches
 * Zeichen oben steht. Alles darüber hinaus wäre ein zweites Stylesheet mit
 * einer Oberfläche davor.
 *
 * Der Name wird beim Verlassen des Feldes gespeichert, die Farbe beim
 * Loslassen des Wählers. Ein „Speichern"-Knopf für zwei Felder wäre eine
 * Schaltfläche, die nur daran erinnert, dass man sie noch drücken muss.
 */
function MarkeAendern({ onToast }: { onToast: (m: string, tone?: 'ok' | 'bad') => void }) {
  const marke = useMarke()
  const [busy, setBusy] = useState(false)
  const [name, setName] = useState(marke.name)
  const dateiwahl = useRef<HTMLInputElement>(null)

  async function tun(was: () => Promise<typeof marke>, note: string) {
    setBusy(true)
    try {
      setzeMarke(await was())
      onToast(note)
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : t('Speichern fehlgeschlagen'), 'bad')
      setName(marke.name)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="panel" style={{ padding: '18px 20px' }}>
      <Field
        label={t('Name der Anlage')}
        hint={t('Steht im Reiter des Browsers, auf der Anmeldemaske und in der Verknüpfung auf dem Desktop.')}>
        <input type="text" maxLength={48} value={name} disabled={busy}
          aria-label={t('Name der Anlage')}
          onChange={(e) => setName(e.target.value)}
          onBlur={() => {
            const neu = name.trim()
            if (!neu || neu === marke.name) { setName(marke.name); return }
            void tun(() => api.saveBranding({ name: neu }),
              t('Die Anlage heisst jetzt {name}', { name: neu }))
          }} />
      </Field>

      <Field
        label={t('Akzentfarbe')}
        hint={t('Die eine Farbe, die aus der Fläche heraussticht: aktive Schaltflächen, Regler, Markierungen. Für das helle Gewand wird sie automatisch abgedunkelt.')}>
        <div className="viewer__row">
          <input type="color" value={marke.accent} disabled={busy}
            aria-label={t('Akzentfarbe')}
            style={{ width: 52, height: 34, padding: 2 }}
            onChange={(e) => void tun(
              () => api.saveBranding({ accent: e.target.value }),
              t('Akzentfarbe gesetzt'))} />
          <span className="data">{marke.accent}</span>
          {marke.accent.toUpperCase() !== VORGABE.accent && (
            <button className="btn btn--sm btn--ghost" disabled={busy}
              onClick={() => void tun(
                () => api.saveBranding({ accent: VORGABE.accent }),
                t('Akzentfarbe zurückgesetzt'))}>
              {t('Zurücksetzen')}
            </button>
          )}
        </div>
      </Field>

      <Field
        label={t('Zeichen')}
        hint={t('SVG, PNG, WebP oder JPEG, höchstens 512 KB. Ein quadratisches Zeichen passt am besten — es steht auch klein in der Leiste und im Reiter des Browsers.')}>
        <div className="viewer__row">
          {marke.logo_url && (
            <img src={marke.logo_url} alt=""
              style={{ width: 44, height: 44, objectFit: 'contain' }} />
          )}
          <button className="btn btn--sm" disabled={busy}
            onClick={() => dateiwahl.current?.click()}>
            {marke.has_logo ? t('Anderes Zeichen') : t('Zeichen hochladen')}
          </button>
          {marke.has_logo && (
            <button className="btn btn--sm btn--ghost" disabled={busy}
              onClick={() => void tun(() => api.clearLogo(), t('Zeichen entfernt'))}>
              {t('Entfernen')}
            </button>
          )}
          <input ref={dateiwahl} type="file" hidden
            accept="image/svg+xml,image/png,image/webp,image/jpeg"
            aria-label={t('Zeichen hochladen')}
            onChange={(e) => {
              const datei = e.target.files?.[0]
              // Das Feld zurücksetzen, sonst löst dieselbe Datei beim zweiten
              // Mal kein `change` mehr aus — und es sieht aus, als täte der
              // Knopf nichts.
              e.target.value = ''
              if (datei) void tun(() => api.uploadLogo(datei), t('Zeichen übernommen'))
            }} />
        </div>
      </Field>
    </div>
  )
}

/**
 * Die Sprache, in der OTA spricht, solange niemand selbst umschaltet.
 *
 * Sie gilt für die Oberfläche, die Anmeldeseite von Keycloak und das
 * Handbuch. Wer oben rechts umschaltet, behält seine Wahl — im Browser und
 * am Konto. Sie liegt bei der Marke, weil auch die Anmeldemaske sie braucht,
 * bevor jemand angemeldet ist.
 */
function Standardsprache({ onToast }: { onToast: (m: string, tone?: 'ok' | 'bad') => void }) {
  const marke = useMarke()
  const [busy, setBusy] = useState(false)

  async function waehlen(sprache: Lang) {
    setBusy(true)
    try {
      setzeMarke(await api.saveBranding({ sprache }))
      onToast(t('Standardsprache gespeichert.'))
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : t('Speichern fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="panel" style={{ padding: '18px 20px' }}>
      <Field label={t('Standardsprache')}
        hint={t('Für alle, die nicht selbst umschalten: Oberfläche, Anmeldeseite und Handbuch. Wer oben rechts eine Sprache wählt, behält sie.')}>
        <Segmented label={t('Standardsprache')} value={marke.sprache}
          options={[
            { value: 'de' as Lang, label: 'Deutsch' },
            { value: 'en' as Lang, label: 'English' },
          ]}
          onChange={(v) => { if (!busy && v !== marke.sprache) void waehlen(v) }} />
      </Field>
    </div>
  )
}
