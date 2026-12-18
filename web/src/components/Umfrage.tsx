import { useEffect, useState } from 'react'
import { Segmented, Toggle } from './controls'
import {
  ApiError, api, type Umfrage, type UmfrageAntworten, type UmfrageErgebnis, type UmfrageFrage,
  type UmfrageIn, type UmfrageTag,
} from '../lib/api'
import { getLang, t as tr } from '../lib/i18n'

/* Umfragen in den News (Handbuch Kapitel 11, routers/umfragen.py).

   Drei Teile: der Editor im Beitrag (Verwaltung), das Formular unter dem
   Beitrag (alle) und der Reiter „Umfrageergebnisse“ (Verwaltung). Die
   Antworten sind anonym; die Verwaltung sieht nur Anteile und Freitexte. */

const NEUE_FRAGE: UmfrageFrage = { text: '', art: 'auswahl', optionen: ['', ''], mehrfach: false }

export function leereUmfrage(): UmfrageIn {
  return { tag: '', fragen: [{ ...NEUE_FRAGE, optionen: ['', ''] }], ende_am: null, geschlossen: false }
}

/** Datum fürs Eingabefeld (YYYY-MM-DD) und zurück; Ende ist der Tag um 23:59. */
const zuFeld = (iso: string | null) => (iso ? iso.slice(0, 10) : '')
const ausFeld = (d: string) => (d ? new Date(`${d}T23:59:59`).toISOString() : null)

export function UmfrageEditor({ wert, onChange, gesperrt }: {
  wert: UmfrageIn
  onChange: (u: UmfrageIn) => void
  /** Es gibt schon Antworten: nur noch Texte ändern. */
  gesperrt: boolean
}) {
  const [tags, setTags] = useState<UmfrageTag[]>([])
  useEffect(() => { api.umfrageTags().then(setTags).catch(() => setTags([])) }, [])

  const frage = (i: number, f: Partial<UmfrageFrage>) =>
    onChange({ ...wert, fragen: wert.fragen.map((x, j) => (j === i ? { ...x, ...f } : x)) })
  const schieben = (i: number, um: number) => {
    const neu = [...wert.fragen]
    const [x] = neu.splice(i, 1)
    neu.splice(i + um, 0, x)
    onChange({ ...wert, fragen: neu })
  }

  return (
    <div className="umfrage-ed">
      <div className="umfrage-ed__kopf">
        <label className="field__label" htmlFor="umfrage-tag">{tr('Umfragen-Tag')}</label>
        <input id="umfrage-tag" className="input" list="umfrage-tags" maxLength={120}
          value={wert.tag} placeholder={tr('z. B. Umfrage Dezember 2026')}
          onChange={(e) => onChange({ ...wert, tag: e.target.value })} />
        <datalist id="umfrage-tags">{tags.map((x) => <option key={x.tag} value={x.tag} />)}</datalist>
        <p className="field__hint">{tr('Unter diesem Namen stehen die Ergebnisse im Reiter „Umfrageergebnisse“. Mehrere Beiträge mit demselben Tag werden dort zusammen gezeigt.')}</p>
      </div>

      {gesperrt && (
        <p className="note-info">{tr('Es gibt schon Antworten. Texte lassen sich noch korrigieren; Fragen und Antwortmöglichkeiten hinzufügen, entfernen oder umstellen geht nicht mehr.')}</p>
      )}

      {wert.fragen.map((f, i) => (
        <div key={f.id ?? `neu-${i}`} className="umfrage-ed__frage">
          <div className="umfrage-ed__zeile">
            <span className="umfrage-ed__nr">{i + 1}.</span>
            <input className="input" style={{ flex: 1 }} maxLength={500} value={f.text}
              placeholder={tr('Frage')} aria-label={tr('Frage {n}', { n: i + 1 })}
              onChange={(e) => frage(i, { text: e.target.value })} />
            {!gesperrt && (
              <>
                <button type="button" className="btn btn--sm btn--ghost" disabled={i === 0}
                  aria-label={tr('Nach oben')} onClick={() => schieben(i, -1)}>↑</button>
                <button type="button" className="btn btn--sm btn--ghost" disabled={i === wert.fragen.length - 1}
                  aria-label={tr('Nach unten')} onClick={() => schieben(i, 1)}>↓</button>
                <button type="button" className="btn btn--sm btn--ghost" disabled={wert.fragen.length === 1}
                  onClick={() => onChange({ ...wert, fragen: wert.fragen.filter((_, j) => j !== i) })}>
                  {tr('Entfernen')}
                </button>
              </>
            )}
          </div>
          {!gesperrt && (
            <div className="umfrage-ed__zeile" style={{ marginTop: 8 }}>
              <Segmented label={tr('Art der Frage {n}', { n: i + 1 })} value={f.art}
                options={[{ value: 'auswahl', label: tr('Antwortmöglichkeiten') },
                  { value: 'freitext', label: tr('Freitext') }]}
                onChange={(v) => frage(i, { art: v, optionen: v === 'auswahl' && f.optionen.length < 2 ? ['', ''] : f.optionen })} />
              {f.art === 'auswahl' && (
                <Toggle on={f.mehrfach} name={tr('Mehrere wählbar')}
                  onChange={(v) => frage(i, { mehrfach: v })} />
              )}
            </div>
          )}
          {f.art === 'auswahl' && (
            <div className="umfrage-ed__optionen">
              {f.optionen.map((o, k) => (
                <div key={k} className="umfrage-ed__zeile">
                  <span className="umfrage-ed__punkt" aria-hidden="true">{f.mehrfach ? '☐' : '○'}</span>
                  <input className="input" style={{ flex: 1 }} maxLength={200} value={o}
                    placeholder={tr('Antwortmöglichkeit {n}', { n: k + 1 })}
                    aria-label={tr('Antwortmöglichkeit {n}', { n: k + 1 })}
                    onChange={(e) => frage(i, { optionen: f.optionen.map((x, j) => (j === k ? e.target.value : x)) })} />
                  {!gesperrt && f.optionen.length > 2 && (
                    <button type="button" className="btn btn--sm btn--ghost" aria-label={tr('Entfernen')}
                      onClick={() => frage(i, { optionen: f.optionen.filter((_, j) => j !== k) })}>×</button>
                  )}
                </div>
              ))}
              {!gesperrt && f.optionen.length < 30 && (
                <button type="button" className="btn btn--sm btn--ghost"
                  onClick={() => frage(i, { optionen: [...f.optionen, ''] })}>+ {tr('Antwortmöglichkeit')}</button>
              )}
            </div>
          )}
        </div>
      ))}

      {!gesperrt && wert.fragen.length < 50 && (
        <button type="button" className="btn btn--sm"
          onClick={() => onChange({ ...wert, fragen: [...wert.fragen, { ...NEUE_FRAGE, optionen: ['', ''] }] })}>
          + {tr('Frage')}
        </button>
      )}

      <div className="umfrage-ed__zeile" style={{ marginTop: 14, flexWrap: 'wrap', gap: '10px 24px' }}>
        <label className="umfrage-ed__zeile">
          <span className="field__label">{tr('Offen bis einschließlich')}</span>
          <input type="date" className="input" value={zuFeld(wert.ende_am)}
            onChange={(e) => onChange({ ...wert, ende_am: ausFeld(e.target.value) })} />
        </label>
        <Toggle on={wert.geschlossen} name={tr('Geschlossen')}
          note={tr('Nimmt keine Antworten mehr an; die Ergebnisse bleiben.')}
          onChange={(v) => onChange({ ...wert, geschlossen: v })} />
      </div>
    </div>
  )
}

/** Das Formular unter einem Beitrag. */
export function UmfrageFormular({ newsId, umfrage, onToast, onGeaendert }: {
  newsId: string
  umfrage: Umfrage
  onToast: (m: string, tone?: 'ok' | 'bad') => void
  onGeaendert: (meine: UmfrageAntworten | null) => void
}) {
  const [werte, setWerte] = useState<UmfrageAntworten>(umfrage.meine ?? {})
  const [bearbeiten, setBearbeiten] = useState(!umfrage.meine)
  const [busy, setBusy] = useState(false)
  useEffect(() => { setWerte(umfrage.meine ?? {}); setBearbeiten(!umfrage.meine) }, [umfrage.meine])

  const aus = !umfrage.offen
  const nurLesen = aus || !bearbeiten

  async function senden() {
    setBusy(true)
    try {
      const r = await api.umfrageAntworten(newsId, werte)
      onGeaendert(r.meine)
      onToast(umfrage.meine ? tr('Antwort geändert. Danke!') : tr('Danke für die Teilnahme!'))
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Speichern fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  async function zurueckziehen() {
    setBusy(true)
    try {
      await api.umfrageZurueckziehen(newsId)
      onGeaendert(null)
      onToast(tr('Antwort zurückgezogen.'))
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Speichern fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  const waehlen = (f: UmfrageFrage, i: number, an: boolean) => {
    const id = f.id ?? ''
    const alt = Array.isArray(werte[id]) ? (werte[id] as number[]) : []
    const neu = f.mehrfach ? (an ? [...alt, i] : alt.filter((x) => x !== i)) : (an ? [i] : [])
    setWerte({ ...werte, [id]: neu })
  }

  return (
    <section className="umfrage" aria-label={tr('Umfrage')}>
      <div className="umfrage__kopf">
        <span className="silk">{tr('Umfrage')}</span>
        {aus && <span className="news__marke">{tr('geschlossen')}</span>}
        {!aus && umfrage.ende_am && (
          <span className="news__meta" style={{ margin: 0 }}>
            {tr('offen bis {d}', { d: new Date(umfrage.ende_am).toLocaleDateString(getLang() === 'de' ? 'de-DE' : 'en-GB') })}
          </span>
        )}
        {umfrage.teilnahmen !== undefined && (
          <span className="news__meta" style={{ margin: 0 }}>· {tr('{n} Teilnahmen', { n: umfrage.teilnahmen })}</span>
        )}
      </div>

      {umfrage.fragen.map((f, n) => {
        const id = f.id ?? ''
        return (
          <fieldset key={id} className="umfrage__frage" disabled={nurLesen || busy}>
            <legend>{n + 1}. {f.text}</legend>
            {f.art === 'freitext' ? (
              <textarea className="input" rows={3} maxLength={5000} style={{ width: '100%' }}
                value={typeof werte[id] === 'string' ? (werte[id] as string) : ''}
                onChange={(e) => setWerte({ ...werte, [id]: e.target.value })} />
            ) : (
              f.optionen.map((o, i) => {
                const gewaehlt = Array.isArray(werte[id]) && (werte[id] as number[]).includes(i)
                return (
                  <label key={i} className={`umfrage__option${gewaehlt ? ' is-on' : ''}`}>
                    <input type={f.mehrfach ? 'checkbox' : 'radio'} name={`${newsId}-${id}`}
                      checked={gewaehlt} onChange={(e) => waehlen(f, i, e.target.checked)} />
                    <span>{o}</span>
                  </label>
                )
              })
            )}
            {f.mehrfach && !nurLesen && <p className="field__hint">{tr('Mehrere Antworten möglich.')}</p>}
          </fieldset>
        )
      })}

      <div className="umfrage__fuss">
        <span className="field__hint">
          {tr('Anonym: Die Verwaltung sieht nur zusammengefasste Ergebnisse und Freitexte ohne Namen. Was du in einen Freitext schreibst, kann dich trotzdem erkennbar machen.')}
        </span>
        {!aus && (nurLesen ? (
          <span className="umfrage__knoepfe">
            <span className="silk">{tr('Beantwortet')}</span>
            <button className="btn btn--sm" onClick={() => setBearbeiten(true)}>{tr('Antwort ändern')}</button>
            <button className="btn btn--sm btn--ghost" disabled={busy} onClick={() => void zurueckziehen()}>
              {tr('Zurückziehen')}
            </button>
          </span>
        ) : (
          <span className="umfrage__knoepfe">
            {umfrage.meine && (
              <button className="btn btn--sm btn--ghost" disabled={busy}
                onClick={() => { setWerte(umfrage.meine ?? {}); setBearbeiten(false) }}>{tr('Abbrechen')}</button>
            )}
            <button className="btn btn--primary btn--sm" disabled={busy} onClick={() => void senden()}>
              {umfrage.meine ? tr('Änderung speichern') : tr('Antwort senden')}
            </button>
          </span>
        ))}
        {aus && umfrage.meine && <span className="silk">{tr('Du hast teilgenommen.')}</span>}
      </div>
    </section>
  )
}

/** Der Reiter „Umfrageergebnisse“: Tag wählen, je Umfrage und Frage die Anteile. */
export function Umfrageergebnisse({ onToast }: { onToast: (m: string, tone?: 'ok' | 'bad') => void }) {
  const [tags, setTags] = useState<UmfrageTag[] | null>(null)
  const [tag, setTag] = useState<string | null>(null)
  const [daten, setDaten] = useState<UmfrageErgebnis | null>(null)
  const [loeschFrage, setLoeschFrage] = useState<string | null>(null)

  const tagsLaden = () => api.umfrageTags().then((x) => {
    setTags(x)
    setTag((alt) => (alt && x.some((y) => y.tag === alt) ? alt : x[0]?.tag ?? null))
  }).catch((err) => onToast(err instanceof ApiError ? err.message : tr('Laden fehlgeschlagen'), 'bad'))

  useEffect(() => { void tagsLaden() }, [])
  useEffect(() => {
    if (!tag) { setDaten(null); return }
    api.umfrageErgebnisse(tag).then(setDaten)
      .catch((err) => onToast(err instanceof ApiError ? err.message : tr('Laden fehlgeschlagen'), 'bad'))
  }, [tag])

  async function loeschen(id: string) {
    try {
      await api.umfrageLoeschen(id)
      onToast(tr('Umfrage samt Antworten gelöscht.'))
      setLoeschFrage(null)
      setDaten(null)
      await tagsLaden()
      if (tag) api.umfrageErgebnisse(tag).then(setDaten).catch(() => setDaten(null))
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Löschen fehlgeschlagen'), 'bad')
    }
  }

  if (!tags) return <p className="sub">{tr('Wird geladen…')}</p>
  if (tags.length === 0) {
    return (
      <div className="empty">
        <p className="empty__title">{tr('Noch keine Umfragen')}</p>
        <p className="empty__body">{tr('Eine Umfrage legst du in einem Beitrag an: Beitrag bearbeiten → Umfrage. Die Ergebnisse erscheinen hier, sortiert nach Umfragen-Tag.')}</p>
      </div>
    )
  }

  return (
    <div className="umfrage-erg">
      <div className="chips" role="radiogroup" aria-label={tr('Umfragen-Tag')} style={{ marginBottom: 18 }}>
        {tags.map((x) => (
          <button key={x.tag} type="button" role="radio" aria-checked={tag === x.tag}
            className={`chip${tag === x.tag ? ' is-on' : ''}`} onClick={() => setTag(x.tag)}>
            {x.tag} <span style={{ opacity: 0.7 }}>· {x.antworten}</span>
          </button>
        ))}
      </div>

      {tag && (
        <p style={{ marginBottom: 16 }}>
          <a className="btn btn--sm" href={`/api/news/umfragen/ergebnisse.csv?tag=${encodeURIComponent(tag)}`}>
            {tr('Als CSV herunterladen')}
          </a>
        </p>
      )}

      {daten?.umfragen.map((u) => (
        <article key={u.id} className="panel umfrage-erg__umfrage">
          <header className="news__kopf">
            <div>
              <h2 className="news__titel">
                {u.titel || daten.tag}
                {!u.offen && <span className="news__marke">{tr('geschlossen')}</span>}
                {!u.news_id && <span className="news__marke">{tr('Beitrag gelöscht')}</span>}
              </h2>
              <p className="news__meta">{tr('{n} Teilnahmen', { n: u.teilnahmen })}</p>
            </div>
            <div className="tbl__aktionen">
              {loeschFrage === u.id ? (
                <>
                  <span className="silk">{tr('Umfrage samt Antworten löschen?')}</span>
                  <button className="btn btn--sm btn--halt" onClick={() => void loeschen(u.id)}>{tr('Löschen')}</button>
                  <button className="btn btn--sm btn--ghost" onClick={() => setLoeschFrage(null)}>{tr('Abbrechen')}</button>
                </>
              ) : (
                <button className="btn btn--sm btn--halt" onClick={() => setLoeschFrage(u.id)}>{tr('Löschen')}</button>
              )}
            </div>
          </header>

          {u.fragen.map((f, n) => (
            <div key={f.id} className="umfrage-erg__frage">
              <h3>{n + 1}. {f.text}</h3>
              <p className="news__meta">
                {tr('{n} Antworten', { n: f.beantwortet })}
                {f.mehrfach && ` · ${tr('mehrere wählbar, Anteile ergeben zusammen mehr als 100 %')}`}
              </p>
              {f.optionen && (
                <div className="umfrage-erg__balken">
                  {f.optionen.map((o) => (
                    <div key={o.text} className="umfrage-erg__zeile">
                      <span className="umfrage-erg__text">{o.text}</span>
                      <span className="umfrage-erg__spur" aria-hidden="true">
                        <span style={{ width: `${o.prozent}%` }} />
                      </span>
                      <span className="data umfrage-erg__wert">
                        {o.prozent.toLocaleString(getLang() === 'de' ? 'de-DE' : 'en-GB')} % ({o.anzahl})
                      </span>
                    </div>
                  ))}
                </div>
              )}
              {f.texte && (f.texte.length === 0
                ? <p className="field__hint">{tr('Noch keine Antworten.')}</p>
                : (
                  <ul className="umfrage-erg__texte">
                    {f.texte.map((x, i) => <li key={i}>{x}</li>)}
                  </ul>
                ))}
            </div>
          ))}
        </article>
      ))}
    </div>
  )
}
