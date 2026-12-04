import { useLayoutEffect, useState, type RefObject } from 'react'
import { t } from '../lib/i18n'

/* Die Fahne „WICHTIG!!!“ neben dem Eintrag News (Handbuch Kapitel 11).

   Sie steht, solange es einen wichtigen Beitrag gibt, den dieser Mensch noch
   nicht mit „Gelesen“ bestätigt hat. Die Spitze zeigt auf den Eintrag.

   **Warum `position: fixed` und Messen:** Die Seitenleiste scrollt in sich
   (`overflow-y: auto`), und damit schneidet sie alles ab, was seitlich über
   sie hinausragt — auch ein absolut gesetztes Kind. Die Fahne soll aber
   gerade darüber hinaus in die Seite zeigen. Also sitzt sie fest im Fenster
   und folgt dem Knopf, wenn die Leiste scrollt oder das Fenster sich ändert.
   Ist der Knopf aus der Leiste gescrollt, verschwindet sie mit ihm. */

export function WichtigFahne({ anker, anzahl, onClick }: {
  anker: RefObject<HTMLElement | null>
  anzahl: number
  onClick: () => void
}) {
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null)

  useLayoutEffect(() => {
    const el = anker.current
    if (!el) return
    const leiste = el.closest('.rail')
    const messen = () => {
      const r = el.getBoundingClientRect()
      const l = leiste?.getBoundingClientRect()
      const mitte = r.top + r.height / 2
      if (l && (mitte < l.top || mitte > l.bottom)) { setPos(null); return }
      setPos({ top: mitte, left: (l?.right ?? r.right) + 2 })
    }
    messen()
    const ro = new ResizeObserver(messen)
    ro.observe(el)
    if (leiste) ro.observe(leiste)
    window.addEventListener('resize', messen)
    leiste?.addEventListener('scroll', messen, { passive: true })
    return () => {
      ro.disconnect()
      window.removeEventListener('resize', messen)
      leiste?.removeEventListener('scroll', messen)
    }
  }, [anker])

  if (!pos) return null
  const hinweis = anzahl === 1
    ? t('Ein wichtiger Beitrag ist noch nicht als gelesen bestätigt')
    : t('{n} wichtige Beiträge sind noch nicht als gelesen bestätigt', { n: anzahl })
  return (
    <button type="button" className="wichtig-fahne" style={{ top: pos.top, left: pos.left }}
      onClick={onClick} title={hinweis} aria-label={hinweis}>
      {t('WICHTIG!!!')}
    </button>
  )
}
