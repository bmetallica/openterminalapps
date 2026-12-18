import { useEffect, useMemo, useState } from 'react'
import { Toggle } from '../components/controls'
import { ApiError, api, type NewsBeitrag, type NewsIn } from '../lib/api'
import { UmfrageEditor, UmfrageFormular, Umfrageergebnisse, leereUmfrage } from '../components/Umfrage'
import { renderMarkdown } from '../lib/markdown'
import { getLang, t as tr, useLang } from '../lib/i18n'

/* News: Meldungen der Verwaltung an alle (Handbuch Kapitel 11).

   Wer `settings.manage` hat, schreibt direkt auf dieser Seite — Markdown mit
   Vorschau, derselbe Renderer wie das Handbuch, hier mit HTML. Das geht durch
   eine Positivliste (`lib/htmlFilter.ts`): gestalten ja, ausführen nein.

   Beim Öffnen gilt alles als gelesen; der Punkt in der Seitenleiste
   verschwindet. Was seit dem letzten Besuch neu ist, trägt hier ein „Neu".

   Ein **wichtiger** Beitrag steht immer oben und ist rot umrandet. Er gilt
   erst als gelesen, wenn jemand das Kästchen „Gelesen“ setzt; bis dahin zeigt
   die Seitenleiste die Fahne (components/WichtigFahne.tsx). */

const LEER: NewsIn = { titel: '', text: '', angeheftet: false, wichtig: false, entwurf: false, umfrage: null }

/** Ein Beitrag, wie der Editor ihn braucht: die Umfrage ohne Antworten. */
function zumEditor(b: NewsBeitrag): NewsIn {
  const u = b.umfrage
  return {
    titel: b.titel, text: b.text, angeheftet: b.angeheftet, wichtig: b.wichtig, entwurf: b.entwurf,
    umfrage: u ? { tag: u.tag, fragen: u.fragen, ende_am: u.ende_am, geschlossen: u.geschlossen } : null,
  }
}

function datum(iso: string): string {
  return new Date(iso).toLocaleDateString(getLang() === 'de' ? 'de-DE' : 'en-GB', {
    day: '2-digit', month: 'long', year: 'numeric',
  })
}

function Editor({ start, onSave, onCancel, busy, antworten = 0 }: {
  start: NewsIn
  onSave: (b: NewsIn) => void
  onCancel: () => void
  busy: boolean
  /** Wie viele schon an der Umfrage teilgenommen haben. */
  antworten?: number
}) {
  const [b, setB] = useState<NewsIn>(start)
  const [vorschau, setVorschau] = useState(false)
  const html = useMemo(() => (vorschau ? renderMarkdown(b.text, { umbrueche: true, html: true }) : ''), [vorschau, b.text])
  return (
    <div className="panel news__editor">
      <input className="input news__titel-eingabe" value={b.titel} maxLength={200} autoFocus
        placeholder={tr('Titel')} aria-label={tr('Titel')}
        onChange={(e) => setB({ ...b, titel: e.target.value })} />
      <div className="seg" role="radiogroup" aria-label={tr('Ansicht')} style={{ margin: '12px 0 10px' }}>
        {[false, true].map((v) => (
          <button key={String(v)} type="button" role="radio" aria-checked={vorschau === v}
            className={`seg__opt${vorschau === v ? ' is-on' : ''}`} onClick={() => setVorschau(v)}>
            {v ? tr('Vorschau') : tr('Schreiben')}
          </button>
        ))}
      </div>
      {vorschau ? (
        <div className="md news__vorschau" dangerouslySetInnerHTML={{ __html: html || '<p>—</p>' }} />
      ) : (
        <textarea className="input news__text" spellCheck rows={14} value={b.text}
          aria-label={tr('Text (Markdown)')}
          placeholder={tr('Text in Markdown: **fett**, *kursiv*, `Code`, ## Überschrift, - Liste, [Link](https://…), HTML wie <center>. Leerzeile = neuer Absatz')}
          onChange={(e) => setB({ ...b, text: e.target.value })} />
      )}
      <div className="news__umfrage">
        <Toggle on={!!b.umfrage} name={tr('Umfrage')}
          note={antworten > 0 && b.umfrage
            ? tr('Abschalten nimmt die Umfrage aus dem Beitrag; die {n} Antworten bleiben unter „Umfrageergebnisse“.', { n: antworten })
            : tr('Fragen mit eigenen Antwortmöglichkeiten oder Freitext, anonym beantwortet.')}
          onChange={(v) => setB({ ...b, umfrage: v ? (start.umfrage ?? leereUmfrage()) : null })} />
        {b.umfrage && (
          <UmfrageEditor wert={b.umfrage} gesperrt={antworten > 0 && !!start.umfrage}
            onChange={(u) => setB({ ...b, umfrage: u })} />
        )}
      </div>
      <div className="news__schalter">
        <Toggle on={b.wichtig} name={tr('Wichtig')}
          note={tr('Steht immer oben, rot umrandet. Jeder bestätigt ihn mit „Gelesen“, bis dahin zeigt die Seitenleiste eine Fahne.')}
          onChange={(v) => setB({ ...b, wichtig: v })} />
        <Toggle on={b.angeheftet} name={tr('Oben anheften')}
          note={tr('Steht über allen anderen, bis du es wieder abschaltest.')}
          onChange={(v) => setB({ ...b, angeheftet: v })} />
        <Toggle on={b.entwurf} name={tr('Entwurf')}
          note={tr('Nur für die Verwaltung sichtbar, ohne Hinweis an die Nutzer.')}
          onChange={(v) => setB({ ...b, entwurf: v })} />
      </div>
      <div className="news__knoepfe">
        <button className="btn btn--ghost" onClick={onCancel} disabled={busy}>{tr('Abbrechen')}</button>
        <button className="btn btn--primary"
          disabled={busy || !b.titel.trim() || (!!b.umfrage && !b.umfrage.tag.trim())} onClick={() => onSave(b)}>
          {b.entwurf ? tr('Entwurf speichern') : tr('Veröffentlichen')}
        </button>
      </div>
    </div>
  )
}

export function News({ onToast, onGelesen, onWichtig }: {
  onToast: (m: string, tone?: 'ok' | 'bad') => void
  onGelesen: () => void
  /** Wie viele wichtige Beiträge noch unbestätigt sind — für die Fahne. */
  onWichtig: (n: number) => void
}) {
  useLang()
  const [daten, setDaten] = useState<{ beitraege: NewsBeitrag[]; gelesen_bis: string; darf_schreiben: boolean } | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)
  // `neu` für einen neuen Beitrag, sonst die Kennung des bearbeiteten.
  const [bearbeiten, setBearbeiten] = useState<string | null>(null)
  const [loeschFrage, setLoeschFrage] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [reiter, setReiter] = useState<'beitraege' | 'umfragen'>('beitraege')

  async function laden() {
    try {
      setDaten(await api.news()); setFehler(null)
    } catch (err) {
      setFehler(err instanceof ApiError ? err.message : tr('Laden fehlgeschlagen'))
    }
  }

  useEffect(() => {
    // Erst laden, dann als gelesen markieren: So weiss die Liste noch, was
    // seit dem letzten Besuch neu war.
    void laden().then(() => api.newsGelesen()
      .then((x) => { onGelesen(); onWichtig(x.wichtig) }).catch(() => undefined))
  }, [])

  async function speichern(b: NewsIn) {
    setBusy(true)
    try {
      if (bearbeiten === 'neu') await api.newsAnlegen(b)
      else if (bearbeiten) await api.newsAendern(bearbeiten, b)
      onToast(b.entwurf ? tr('Entwurf gespeichert') : tr('Veröffentlicht'))
      setBearbeiten(null)
      await laden()
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Speichern fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  async function bestaetigen(id: string, ja: boolean) {
    try {
      const x = await api.newsBestaetigen(id, ja)
      onWichtig(x.wichtig)
      setDaten((d) => d && {
        ...d,
        beitraege: d.beitraege.map((b) => b.id === id
          ? { ...b, bestaetigt_am: ja ? new Date().toISOString() : null } : b),
      })
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Speichern fehlgeschlagen'), 'bad')
    }
  }

  async function loeschen(id: string) {
    setBusy(true)
    try {
      await api.newsLoeschen(id)
      onToast(tr('Beitrag gelöscht'))
      setLoeschFrage(null)
      await laden()
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Löschen fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  const kopf = (
    <header className="topbar">
      <div>
        <p className="silk" style={{ marginBottom: 6 }}>{tr('Neuigkeiten der Verwaltung')}</p>
        <h1 className="h-page">{tr('News')}</h1>
      </div>
      {daten?.darf_schreiben && bearbeiten === null && reiter === 'beitraege' && (
        <button className="btn btn--primary" onClick={() => setBearbeiten('neu')}>{tr('Neuer Beitrag')}</button>
      )}
    </header>
  )

  if (fehler) {
    return (
      <div className="wrap">{kopf}<div className="empty">
        <p className="empty__title">{tr('Konnte nicht geladen werden')}</p>
        <p className="empty__body">{fehler}</p>
        <button className="btn" onClick={() => void laden()}>{tr('Erneut versuchen')}</button>
      </div></div>
    )
  }
  if (!daten) return <div className="wrap">{kopf}<p className="sub">{tr('Wird geladen…')}</p></div>

  const gelesenBis = new Date(daten.gelesen_bis).getTime()

  return (
    <div className="wrap news">
      {kopf}
      {daten.darf_schreiben && (
        <div className="wb__tabs" role="tablist" aria-label={tr('Bereiche der News')} style={{ marginTop: 0 }}>
          {([['beitraege', tr('Beiträge')], ['umfragen', tr('Umfrageergebnisse')]] as const).map(([id, name]) => (
            <button key={id} type="button" role="tab" aria-selected={reiter === id}
              className={`wb__tab${reiter === id ? ' is-on' : ''}`} onClick={() => setReiter(id)}>{name}</button>
          ))}
        </div>
      )}
      {reiter === 'umfragen' && daten.darf_schreiben ? <Umfrageergebnisse onToast={onToast} /> : <>
      {bearbeiten === 'neu' && (
        <Editor start={LEER} busy={busy} onSave={(b) => void speichern(b)} onCancel={() => setBearbeiten(null)} />
      )}
      {daten.beitraege.length === 0 && bearbeiten !== 'neu' && (
        <div className="empty">
          <p className="empty__title">{tr('Noch keine News')}</p>
          <p className="empty__body">
            {daten.darf_schreiben
              ? tr('Hier erscheinen Meldungen an alle Nutzer — Wartungsfenster, neue Workspaces, Änderungen. Neue Beiträge zeigt die Seitenleiste mit einem Punkt an.')
              : tr('Hier erscheinen Meldungen der Verwaltung, etwa Wartungsfenster oder neue Workspaces.')}
          </p>
        </div>
      )}
      {daten.beitraege.map((b) => {
        if (bearbeiten === b.id) {
          return (
            <Editor key={b.id} start={zumEditor(b)} busy={busy} antworten={b.umfrage?.teilnahmen ?? 0}
              onSave={(x) => void speichern(x)} onCancel={() => setBearbeiten(null)} />
          )
        }
        const neu = !b.entwurf && b.veroeffentlicht_am !== null
          && new Date(b.veroeffentlicht_am).getTime() > gelesenBis
        return (
          <article key={b.id}
            className={`panel news__beitrag${b.angeheftet ? ' is-pinned' : ''}${b.wichtig ? ' is-wichtig' : ''}`}>
            <header className="news__kopf">
              <div>
                <h2 className="news__titel">
                  {b.titel}
                  {b.wichtig && <span className="news__marke news__marke--wichtig">{tr('Wichtig')}</span>}
                  {neu && <span className="news__marke news__marke--neu">{tr('Neu')}</span>}
                  {b.angeheftet && !b.wichtig && <span className="news__marke">{tr('Angeheftet')}</span>}
                  {b.entwurf && <span className="news__marke news__marke--entwurf">{tr('Entwurf')}</span>}
                </h2>
                <p className="news__meta">
                  {datum(b.veroeffentlicht_am ?? b.erstellt_am)}
                  {b.autor && <> · {b.autor}</>}
                  {b.veroeffentlicht_am && b.geaendert_am > b.veroeffentlicht_am
                    && Date.parse(b.geaendert_am) - Date.parse(b.veroeffentlicht_am) > 60_000 && (
                    <> · {tr('geändert am {d}', { d: datum(b.geaendert_am) })}</>
                  )}
                </p>
              </div>
              {daten.darf_schreiben && (
                <div className="tbl__aktionen">
                  {loeschFrage === b.id ? (
                    <>
                      <span className="silk">{tr('Beitrag löschen?')}</span>
                      <button className="btn btn--sm btn--halt" disabled={busy}
                        onClick={() => void loeschen(b.id)}>{tr('Löschen')}</button>
                      <button className="btn btn--sm btn--ghost"
                        onClick={() => setLoeschFrage(null)}>{tr('Abbrechen')}</button>
                    </>
                  ) : (
                    <>
                      <button className="btn btn--sm" onClick={() => setBearbeiten(b.id)}>{tr('Bearbeiten')}</button>
                      <button className="btn btn--sm btn--halt" onClick={() => setLoeschFrage(b.id)}>{tr('Löschen')}</button>
                    </>
                  )}
                </div>
              )}
            </header>
            <div className="md" dangerouslySetInnerHTML={{ __html: renderMarkdown(b.text, { umbrueche: true, html: true }) }} />
            {b.wichtig && !b.entwurf && (
              <label className={`news__bestaetigen${b.bestaetigt_am ? ' is-on' : ''}`}>
                <input type="checkbox" checked={!!b.bestaetigt_am}
                  onChange={(e) => void bestaetigen(b.id, e.target.checked)} />
                <span>{tr('Gelesen')}</span>
                <span className="news__bestaetigen-hinweis">
                  {b.bestaetigt_am
                    ? tr('bestätigt am {d}', { d: datum(b.bestaetigt_am) })
                    : tr('Bitte lesen und bestätigen — dann verschwindet die Fahne in der Seitenleiste.')}
                </span>
              </label>
            )}
            {b.umfrage && !b.entwurf && (
              <UmfrageFormular newsId={b.id} umfrage={b.umfrage} onToast={onToast}
                onGeaendert={(meine) => setDaten((d) => d && {
                  ...d,
                  beitraege: d.beitraege.map((x) => x.id === b.id && x.umfrage
                    ? { ...x, umfrage: { ...x.umfrage, meine,
                        teilnahmen: x.umfrage.teilnahmen === undefined ? undefined
                          : x.umfrage.teilnahmen + (meine && !x.umfrage.meine ? 1 : !meine && x.umfrage.meine ? -1 : 0) } }
                    : x),
                })} />
            )}
            {b.umfrage && b.entwurf && (
              <p className="note-info" style={{ marginTop: 12 }}>{tr('Enthält eine Umfrage. Sie lässt sich beantworten, sobald der Beitrag veröffentlicht ist.')}</p>
            )}
          </article>
        )
      })}
      </>}
    </div>
  )
}
