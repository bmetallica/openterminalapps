import { useCallback, useEffect, useState } from 'react'
import { Segmented } from '../components/controls'
import { ApiError, api, type FreigabenListe, type GeteilterOrdner, type Person } from '../lib/api'
import { t, useLang } from '../lib/i18n'
import { Storage, size } from './Storage'

/**
 * Geteilte Ordner (Kapitel 31): Ein Mensch legt einen Ordner an und teilt ihn
 * mit anderen, je Person zum Lesen oder zum Lesen und Schreiben.
 *
 * Im Arbeitsplatz liegt jeder unter /mnt/shares/<besitzer>/<name> und über
 * „shares“ im Home. Jede Änderung wirkt sofort, auch im laufenden Container
 * (routers/freigaben.py). Über der Größe, die die Verwaltung einstellt, gibt es
 * nur einen Hinweis: Aufräumen muss möglich bleiben.
 */
export function Freigaben({ onToast }: { onToast: (m: string, tone?: 'ok' | 'bad') => void }) {
  useLang()
  const [data, setData] = useState<FreigabenListe | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [offen, setOffen] = useState<GeteilterOrdner | null>(null)

  const load = useCallback(async () => {
    try {
      setData(await api.freigaben())
      setFailed(null)
    } catch (err) {
      setFailed(err instanceof ApiError ? err.message : t('Laden fehlgeschlagen'))
    }
  }, [])

  useEffect(() => { void load() }, [load])

  async function tun(was: () => Promise<unknown>, gut?: string) {
    try {
      await was()
      if (gut) onToast(gut)
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : t('Das hat nicht geklappt.'), 'bad')
    }
    await load()
  }

  async function anlegen() {
    const name = window.prompt(t('Name des neuen Ordners'))
    if (!name?.trim()) return
    await tun(() => api.freigabeAnlegen(name.trim()), t('Ordner „{name}“ angelegt.', { name: name.trim() }))
  }

  if (offen) {
    return <Storage onToast={onToast} canWrite={offen.schreiben} ordner={offen}
      onZurueck={() => { setOffen(null); void load() }} />
  }

  if (failed) {
    return (
      <div className="wrap"><div className="empty">
        <p className="empty__title">{t('Konnte nicht geladen werden')}</p>
        <p className="empty__body">{failed}</p>
        <button className="btn" onClick={() => void load()}>{t('Erneut versuchen')}</button>
      </div></div>
    )
  }
  if (!data) return <div className="wrap"><p className="sub">{t('Wird geladen…')}</p></div>

  const grenze = data.grenze_bytes

  return (
    <div className="wrap">
      <header className="topbar">
        <div>
          <p className="silk" style={{ marginBottom: 6 }}>{t('Deine Dateien')}</p>
          <h1 className="h-page">{t('Geteilte Ordner')}</h1>
        </div>
        <button className="btn btn--primary" onClick={() => void anlegen()}>{t('Neuer Ordner')}</button>
      </header>

      <p className="sub" style={{ marginBottom: 22, maxWidth: 760 }}>
        {t('Ordner, die du mit anderen teilst, und Ordner, die andere mit dir teilen. Im Arbeitsplatz liegen sie unter /mnt/shares und über „shares“ im Home. Was du hier änderst, wirkt sofort, auch in laufenden Arbeitsplätzen.')}
        {grenze > 0 && ' ' + t('Vorgesehen sind höchstens {size} je Ordner.', { size: size(grenze) })}
      </p>

      <div className="section__head">
        <span className="silk">{t('Meine Ordner')}</span><span className="section__rule" />
      </div>
      {data.meine.length === 0 ? (
        <div className="empty" style={{ marginBottom: 26 }}>
          <p className="empty__title">{t('Noch kein Ordner')}</p>
          <p className="empty__body">{t('Leg einen Ordner an und teile ihn mit den Kollegen, die ihn brauchen.')}</p>
        </div>
      ) : (
        <div style={{ display: 'grid', gap: 14, marginBottom: 26 }}>
          {data.meine.map((o) => (
            <EigenerOrdner key={o.id} o={o} grenze={grenze} tun={tun} onOeffnen={() => setOffen(o)} />
          ))}
        </div>
      )}

      <div className="section__head">
        <span className="silk">{t('Mit mir geteilt')}</span><span className="section__rule" />
      </div>
      {data.mit_mir.length === 0 ? (
        <div className="empty">
          <p className="empty__title">{t('Nichts geteilt')}</p>
          <p className="empty__body">{t('Teilt jemand einen Ordner mit dir, steht er hier und in deinem Arbeitsplatz.')}</p>
        </div>
      ) : (
        <div className="panel" style={{ padding: '14px 0 0' }}>
          <table className="tbl">
            <thead>
              <tr>
                <th style={{ paddingLeft: 20 }}>{t('Ordner')}</th>
                <th>{t('Von')}</th>
                <th>{t('Recht')}</th>
                <th>{t('Grösse')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.mit_mir.map((o) => (
                <tr key={o.id}>
                  <td style={{ paddingLeft: 20 }}>
                    <button type="button" className="wb__up" onClick={() => setOffen(o)}>{o.name}</button>
                    <div className="data" style={{ color: 'var(--mute)', fontSize: 12 }}>{o.pfad}</div>
                  </td>
                  <td>{o.besitzer.anzeigename}</td>
                  <td>{o.schreiben ? t('lesen und schreiben') : t('nur lesen')}</td>
                  <td className="data">
                    {size(o.groesse)}
                    {o.ueber_grenze && <span className="pill pill--halt" style={{ marginLeft: 8 }}>{t('zu groß')}</span>}
                  </td>
                  <td style={{ textAlign: 'right', paddingRight: 20, whiteSpace: 'nowrap' }}>
                    <button className="btn btn--sm btn--ghost" onClick={() => setOffen(o)}>{t('Öffnen')}</button>
                    <button className="btn btn--sm btn--ghost" style={{ marginLeft: 6 }}
                      onClick={() => {
                        if (window.confirm(t('„{name}“ aus deiner Liste entfernen? Du siehst den Ordner dann nicht mehr, auch nicht im Arbeitsplatz. Die Dateien bleiben bei {von}.', { name: o.name, von: o.besitzer.anzeigename })))
                          void tun(() => api.freigabeVerlassen(o.id), t('Entfernt.'))
                      }}>{t('Entfernen')}</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function EigenerOrdner({ o, grenze, tun, onOeffnen }: {
  o: GeteilterOrdner
  grenze: number
  tun: (was: () => Promise<unknown>, gut?: string) => Promise<void>
  onOeffnen: () => void
}) {
  const empfaenger = o.empfaenger ?? []
  const [suche, setSuche] = useState('')
  const [treffer, setTreffer] = useState<Person[]>([])

  useEffect(() => {
    const q = suche.trim()
    if (q.length < 3) { setTreffer([]); return }
    const uhr = setTimeout(() => {
      api.freigabePersonen(q).then(setTreffer).catch(() => setTreffer([]))
    }, 250)
    return () => clearTimeout(uhr)
  }, [suche])

  function speichern(liste: { user_id: string; schreiben: boolean }[], gut: string) {
    return tun(() => api.freigabeTeilen(o.id, liste), gut)
  }
  const jetzt = empfaenger.map((e) => ({ user_id: e.id, schreiben: e.schreiben }))
  const vorschlaege = treffer.filter((p) => !empfaenger.some((e) => e.id === p.id))

  return (
    <div className="panel" style={{ padding: '16px 20px' }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
        <button type="button" className="wb__up" style={{ fontSize: 16, fontWeight: 600 }} onClick={onOeffnen}>
          {o.name}
        </button>
        <span className="data" style={{ color: 'var(--mute)', fontSize: 12 }}>{o.pfad}</span>
        <span className="data" style={{ color: 'var(--label)' }}>
          {size(o.groesse)}{grenze > 0 && ` / ${size(grenze)}`}
        </span>
        {o.ueber_grenze && <span className="pill pill--halt">{t('zu groß, bitte aufräumen')}</span>}
        <span style={{ flex: 1 }} />
        <button className="btn btn--sm" onClick={onOeffnen}>{t('Dateien')}</button>
        <button className="btn btn--sm btn--ghost" onClick={() => {
          const name = window.prompt(t('Neuer Name für „{name}“', { name: o.name }), o.name)
          if (name?.trim() && name.trim() !== o.name)
            void tun(() => api.freigabeUmbenennen(o.id, name.trim()), t('Umbenannt.'))
        }}>{t('Umbenennen')}</button>
        <button className="btn btn--sm btn--ghost" onClick={() => {
          if (window.confirm(t('„{name}“ mit allen Dateien löschen? Er verschwindet auch bei allen, mit denen er geteilt ist.', { name: o.name })))
            void tun(() => api.freigabeLoeschen(o.id), t('Ordner gelöscht.'))
        }}>{t('Löschen')}</button>
      </div>

      <div style={{ marginTop: 12 }}>
        {empfaenger.length === 0
          ? <p className="field__hint">{t('Noch mit niemandem geteilt.')}</p>
          : (
            <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 6 }}>
              {empfaenger.map((e) => (
                <li key={e.id} style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                  <span style={{ minWidth: 180 }}>{e.anzeigename}
                    {e.anzeigename !== e.username && <span style={{ color: 'var(--mute)' }}> ({e.username})</span>}
                  </span>
                  <Segmented label={t('Recht für {name}', { name: e.anzeigename })}
                    value={e.schreiben ? 'schreiben' : 'lesen'}
                    options={[{ value: 'lesen', label: t('nur lesen') },
                      { value: 'schreiben', label: t('lesen und schreiben') }]}
                    onChange={(v) => void speichern(
                      jetzt.map((x) => x.user_id === e.id ? { ...x, schreiben: v === 'schreiben' } : x),
                      t('Recht geändert.'))} />
                  <button className="btn btn--sm btn--ghost"
                    aria-label={t('Nicht mehr mit {name} teilen', { name: e.anzeigename })}
                    onClick={() => void speichern(jetzt.filter((x) => x.user_id !== e.id),
                      t('Nicht mehr mit {name} geteilt.', { name: e.anzeigename }))}>
                    {t('Entziehen')}
                  </button>
                </li>
              ))}
            </ul>
          )}

        <div style={{ marginTop: 10, position: 'relative', maxWidth: 360 }}>
          <input className="input" value={suche} onChange={(e) => setSuche(e.target.value)}
            placeholder={t('Teilen mit … (Name, ab 3 Zeichen)')} aria-label={t('Teilen mit')} />
          {vorschlaege.length > 0 && (
            <ul className="panel" style={{ listStyle: 'none', margin: '4px 0 0', padding: 4 }}>
              {vorschlaege.map((p) => (
                <li key={p.id}>
                  <button type="button" className="btn btn--sm btn--ghost" style={{ width: '100%', textAlign: 'left' }}
                    onClick={() => {
                      setSuche('')
                      void speichern([...jetzt, { user_id: p.id, schreiben: false }],
                        t('Mit {name} geteilt, nur lesen.', { name: p.anzeigename }))
                    }}>
                    {p.anzeigename}{p.anzeigename !== p.username && ` (${p.username})`}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {suche.trim().length >= 3 && vorschlaege.length === 0 && (
            <p className="field__hint">{t('Niemand gefunden.')}</p>
          )}
        </div>
      </div>
    </div>
  )
}
