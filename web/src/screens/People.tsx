import { useEffect, useState } from 'react'
import { ChipSelect, Drawer, Field, Led, Toggle } from '../components/controls'
import { abgleichSatz } from '../components/VerzeichnisGruppen'
import {
  ApiError, api,
  type Domaenenkonto, type Group, type KopplungVorschau, type Permission, type User,
} from '../lib/api'
import { ago } from '../lib/format'
import { t as tr, useLang } from '../lib/i18n'

type Tab = 'Nutzer' | 'Gruppen'

/**
 * Ein Domänenkonto diesem OTA-Konto zuordnen (api/ota/verknuepfen.py).
 *
 * Der Ablauf im Betrieb: Der Mensch meldet sich mit dem Domänenkonto an,
 * OTA legt dafür ein leeres Konto an, er sagt der Verwaltung Bescheid — und
 * die ordnet hier das Domänenkonto seinem alten Konto zu. Danach gibt es nur
 * noch das alte, mit allen Containern und Zuhausen.
 */
function DomaenenZuordnung({ user, onSaved, onToast }: {
  user: User
  onSaved: () => void
  onToast: (m: string, tone?: 'ok' | 'bad') => void
}) {
  const [q, setQ] = useState('')
  const [treffer, setTreffer] = useState<Domaenenkonto[] | null>(null)
  const [busy, setBusy] = useState(false)

  async function suchen() {
    setBusy(true)
    try {
      setTreffer(await api.domaenenkonten(user.id, q.trim()))
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Suche fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  async function zuordnen(k: Domaenenkonto) {
    const doppel = k.ota_konto
    const frage = [
      tr('„{alt}“ meldet sich danach nur noch als „{neu}“ über das Verzeichnis an. Das lokale Passwort und der zweite Faktor in OTA entfallen.',
        { alt: user.username, neu: k.username }),
      doppel ? tr('Das Konto „{d}“, das bei der Domänenanmeldung entstanden ist, wird entfernt ({n} Sitzungen). Sein Zuhause bleibt auf der Platte.',
        { d: doppel.username, n: doppel.sitzungen }) : '',
      tr('Fortfahren?'),
    ].filter(Boolean).join('\n\n')
    if (!window.confirm(frage)) return
    setBusy(true)
    try {
      const r = await api.domaenenkontoZuordnen(user.id, k.sub)
      onToast(tr('{alt} ist jetzt {neu} und meldet sich über das Verzeichnis an.',
        { alt: r.vorher, neu: r.username }))
      onSaved()
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Zuordnen fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Field label={tr('Domänenkonto zuordnen')}
      hint={tr('Für jemanden, der dieses Konto schon hatte und sich jetzt über das Verzeichnis (AD/LDAP) anmeldet. Container, Zuhause und Ablagen bleiben bei diesem Konto.')}>
      <div className="row-item">
        <input value={q} placeholder={tr('Name, Anmeldename oder E-Mail')}
          aria-label={tr('Domänenkonto suchen')}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && q.trim().length >= 2) void suchen() }} />
        <button className="btn btn--sm" disabled={busy || q.trim().length < 2}
          onClick={() => void suchen()}>{tr('Suchen')}</button>
      </div>
      {treffer && treffer.length === 0 && (
        <p className="field__hint">{tr('Kein Konto aus dem Verzeichnis gefunden.')}</p>
      )}
      {treffer?.map((k) => (
        <div key={k.sub} className="panel" style={{ padding: '10px 12px', marginTop: 8 }}>
          <div className="viewer__row" style={{ alignItems: 'center' }}>
            <div style={{ marginRight: 'auto' }}>
              <strong>{k.username}</strong>
              {k.name && <> · {k.name}</>}
              {k.email && <span className="silk"> · {k.email}</span>}
              {!k.aktiv && <span className="silk"> · {tr('deaktiviert')}</span>}
            </div>
            <button className="btn btn--sm btn--primary"
              disabled={busy || k.ist_ziel || (k.ota_konto?.laufend ?? 0) > 0}
              onClick={() => void zuordnen(k)}>
              {k.ist_ziel ? tr('schon zugeordnet') : tr('Zuordnen')}
            </button>
          </div>
          {k.ota_konto && (
            <p className={k.ota_konto.laufend ? 'note-warn' : 'field__hint'} style={{ margin: '6px 0 0' }}>
              {k.ota_konto.laufend
                ? tr('Hat schon ein OTA-Konto „{d}“ mit {n} laufenden Sitzungen — erst beenden.',
                  { d: k.ota_konto.username, n: k.ota_konto.laufend })
                : tr('Hat schon ein OTA-Konto „{d}“ ({n} Sitzungen, angemeldet {w}). Es wird beim Zuordnen entfernt.',
                  { d: k.ota_konto.username, n: k.ota_konto.sitzungen,
                    w: k.ota_konto.letzte_anmeldung ? ago(new Date(k.ota_konto.letzte_anmeldung).getTime()) : '—' })}
            </p>
          )}
        </div>
      ))}
    </Field>
  )
}

/** Nutzer anlegen und ändern. */
function UserEditor({ user, groups, onSaved, onClose, onToast }: {
  user: User | null
  groups: Group[]
  onSaved: () => void
  onClose: () => void
  onToast: (m: string, tone?: 'ok' | 'bad') => void
}) {
  const isNew = user === null
  const [username, setUsername] = useState(user?.username ?? '')
  const [displayName, setDisplayName] = useState(user?.display_name ?? '')
  const [email, setEmail] = useState(user?.email ?? '')
  const [password, setPassword] = useState('')
  // Seit 2026-10-08 entsteht ein Konto in der zentralen Anmeldung (Keycloak).
  // Ob das Passwort beim ersten Anmelden gewechselt werden muss, entscheidet
  // die Verwaltung — Vorgabe: ja.
  const [wechseln, setWechseln] = useState(true)
  const [isActive, setIsActive] = useState(user?.is_active ?? true)
  // Nur die von Hand vergebenen. Was das Verzeichnis gibt, steht darunter
  // und lässt sich hier nicht ändern — der nächste Abgleich stellte es
  // ohnehin wieder her.
  const [groupIds, setGroupIds] = useState<string[]>(user?.hand_group_ids ?? [])
  const ausVerzeichnis = (user?.verzeichnis_group_ids ?? [])
    .map((id) => groups.find((g) => g.id === id)?.name).filter(Boolean) as string[]
  const [busy, setBusy] = useState(false)

  const bySlug = Object.fromEntries(groups.map((g) => [g.name, g.id]))
  const selected = groupIds.map((id) => groups.find((g) => g.id === id)?.name ?? '').filter(Boolean)

  async function save() {
    // Die eigentliche Prüfung macht die API — hier steht sie nur, damit der
    // Hinweis am Feld erscheint und nicht als Fehlermeldung von weit her.
    if (!email.trim()) {
      onToast(tr('Ohne E-Mail kommt dieses Konto in keine angebundene Anwendung.'), 'bad')
      return
    }
    setBusy(true)
    try {
      const body = {
        username,
        display_name: displayName || null,
        email: email.trim(),
        password: password || null,
        passwort_wechseln: wechseln,
        is_active: isActive,
        group_ids: groupIds,
      }
      if (isNew) await api.createUser(body)
      else await api.updateUser(user.id, body)
      onToast(isNew ? `${username} angelegt` : `${username} gespeichert`)
      onSaved()
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Speichern fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  async function resetTotp() {
    if (!user) return
    setBusy(true)
    try {
      const res = await api.resetTotp(user.id)
      onToast(res.status)
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Abnehmen fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  async function auskunft() {
    if (!user) return
    const grund = window.prompt(tr('Begründung für die Auskunft, z. B. Aktenzeichen oder Datum des Antrags. Sie steht im Prüfprotokoll.'))
    if (grund === null) return
    if (grund.trim().length < 10) { onToast(tr('Bitte eine Begründung mit mindestens 10 Zeichen angeben.'), 'bad'); return }
    setBusy(true)
    try {
      const { blob, datei } = await api.auskunft(user.id, grund)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = datei
      document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 10_000)
      onToast(tr('Auskunft für {name} erstellt. Vor dem Herausgeben bitte liesmich.txt lesen.', { name: user.username }))
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Auskunft fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  async function remove() {
    if (!user) return
    if (!window.confirm(tr('„{name}“ löschen? Ob Zuhause und Ablage mitgehen, steht unter Einstellungen → Löschen von Konten.', { name: user.username }))) return
    setBusy(true)
    try {
      const res = await api.deleteUser(user.id)
      onToast(res.status)
      onSaved()
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Löschen fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Drawer
      title={isNew ? tr('Nutzer anlegen') : username}
      subtitle={isNew ? undefined
        : user?.auth_provider === 'local' ? tr('Lokales Konto')
          : user?.auth_provider === 'keycloak' ? tr('Zentrale Anmeldung') : user?.auth_provider}
      onClose={onClose}
      footer={
        <>
          {!isNew && (
            <button className="btn btn--halt" style={{ marginRight: 'auto' }}
              disabled={busy} onClick={() => void remove()}>{tr('Löschen')}</button>
          )}
          <button className="btn btn--ghost" onClick={onClose}>{tr('Verwerfen')}</button>
          <button className="btn btn--primary" disabled={busy || !username} onClick={() => void save()}>
            {busy ? tr('Wird gespeichert…') : isNew ? tr('Nutzer anlegen') : tr('Speichern')}
          </button>
        </>
      }
    >
      <Field label={tr('Benutzername')}
        hint={isNew ? tr('Wird für die Anmeldung verwendet und lässt sich später nicht ändern.') : undefined}>
        <div className="row-item">
          <input value={username} disabled={!isNew} aria-label={tr('Benutzername')}
            onChange={(e) => setUsername(e.target.value)} />
        </div>
      </Field>

      <Field label={tr('Anzeigename')}>
        <div className="row-item">
          <input value={displayName} aria-label={tr('Anzeigename')}
            onChange={(e) => setDisplayName(e.target.value)} />
        </div>
      </Field>

      <Field label={tr('E-Mail')}
        hint={tr('Pflicht. Angebundene Anwendungen erkennen Menschen daran wieder — ohne Adresse kommt niemand dort hinein.')}>
        <div className="row-item">
          <input value={email} type="email" required aria-label={tr('E-Mail')}
            placeholder="vorname.nachname@firma.de"
            onChange={(e) => setEmail(e.target.value)} />
        </div>
      </Field>

      <Field label={isNew ? tr('Startpasswort') : tr('Neues Passwort')}
        hint={user?.auth_provider === 'local'
          ? tr('Mindestens 12 Zeichen. Gilt nur hier — dies ist ein lokales Konto.')
          : tr('Mindestens 12 Zeichen. Es gilt in der zentralen Anmeldung. Bei einem Konto aus dem Firmenverzeichnis (AD/LDAP) wird das Passwort dort geändert, nicht hier.')}>
        <div className="row-item">
          <input value={password} type="text" autoComplete="new-password"
            placeholder={isNew ? '' : tr('leer lassen, um es nicht zu ändern')}
            aria-label={tr('Passwort')}
            onChange={(e) => setPassword(e.target.value)} />
        </div>
        {(isNew || password) && user?.auth_provider !== 'local' && (
          <Toggle on={wechseln} name={tr('Beim ersten Anmelden ändern')}
            note={wechseln ? tr('Der Mensch vergibt danach sein eigenes Passwort.')
              : tr('Das Passwort bleibt, wie es hier steht.')}
            onChange={setWechseln} />
        )}
      </Field>

      <Field label={ausVerzeichnis.length ? tr('Gruppen (von Hand)') : tr('Gruppen')}
        hint={tr('Bestimmt, welche Workspaces der Nutzer sieht und was er darf.')}>
        <ChipSelect label={tr('Gruppen')} selected={selected} options={groups.map((g) => g.name)}
          onChange={(names) => setGroupIds(names.map((n) => bySlug[n]).filter(Boolean))} />
      </Field>

      {ausVerzeichnis.length > 0 && (
        <Field label={tr('Gruppen aus dem Verzeichnis')}
          hint={tr('Kommen aus dem Verzeichnis und gelten zusätzlich. Ändern lassen sie sich nur dort.')}>
          <div className="strip">
            {ausVerzeichnis.map((n) => <span key={n} className="chip is-on" title={tr('aus dem Verzeichnis')}>{n} · LDAP</span>)}
          </div>
        </Field>
      )}

      <Field label={tr('Konto')}>
        <Toggle on={isActive} name={tr('Konto ist aktiv')}
          note={isActive ? tr('Der Nutzer kann sich anmelden.')
                         : tr('Anmeldung gesperrt, Daten bleiben erhalten.')}
          onChange={setIsActive} />
      </Field>

      {!isNew && user && <DomaenenZuordnung user={user} onSaved={onSaved} onToast={onToast} />}

      {!isNew && (
        <Field label={tr('Zweiter Faktor')}
          hint={tr('Für den Fall, dass Telefon und Rückfallcodes verloren sind. Ohne diesen Weg käme der Mensch nie wieder herein. Alle Sitzungen des Kontos werden dabei beendet, und es steht mit deinem Namen im Protokoll.')}>
          <button className="btn btn--sm" disabled={busy}
            onClick={() => void resetTotp()}>
            {tr('Zweiten Faktor abnehmen')}
          </button>
        </Field>
      )}

      {!isNew && (
        <Field label={tr('Auskunft nach Art. 15 DSGVO')}
          hint={tr('Ein ZIP mit allem, was OTA über dieses Konto gespeichert hat: Stammdaten, Gruppen, Protokoll, Sitzungen, KI-Nutzung, Sicherungen, OTA-Git und die Liste der Dateien (ohne Inhalt). Keine Passwörter oder Schlüssel. Nur mit Begründung, die im Protokoll steht. Vor dem Herausgeben liesmich.txt lesen: Das Protokoll nennt auch Administratoren.')}>
          <button className="btn btn--sm" disabled={busy}
            onClick={() => void auskunft()}>
            {busy ? tr('Wird erstellt…') : tr('Auskunft erstellen')}
          </button>
        </Field>
      )}
    </Drawer>
  )
}

/** Gruppen anlegen und ändern. */
function GroupEditor({ group, permissions, onSaved, onClose, onToast }: {
  group: Group | null
  permissions: Permission[]
  onSaved: () => void
  onClose: () => void
  onToast: (m: string, tone?: 'ok' | 'bad') => void
}) {
  const isNew = group === null
  const [name, setName] = useState(group?.name ?? '')
  const [priority, setPriority] = useState(group?.priority ?? 100)
  const [perms, setPerms] = useState<string[]>(group?.permissions ?? [])
  const [requireTotp, setRequireTotp] = useState(group?.require_totp ?? false)
  const [laufwerk, setLaufwerk] = useState(group?.laufwerk ?? true)
  const [ldap, setLdap] = useState<string[]>(group?.ldap_gruppen ?? [])
  const [ldapAngebot, setLdapAngebot] = useState<string[] | null>(null)
  const [vorschau, setVorschau] = useState<KopplungVorschau | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.verzeichnisGruppen()
      .then((g) => setLdapAngebot(g.eingerichtet ? g.gruppen : []))
      .catch(() => setLdapAngebot([]))
  }, [])

  // Vor dem Speichern zeigen, was die Kopplung ändert.
  useEffect(() => {
    if (!group || !ldapAngebot?.length) { setVorschau(null); return }
    const vorher = [...(group.ldap_gruppen ?? [])].sort().join(',')
    if ([...ldap].sort().join(',') === vorher) { setVorschau(null); return }
    let weg = false
    api.kopplungVorschau(group.id, ldap)
      .then((v) => { if (!weg) setVorschau(v) })
      .catch(() => { if (!weg) setVorschau(null) })
    return () => { weg = true }
  }, [group, ldap, ldapAngebot])

  const byText = Object.fromEntries(permissions.map((p) => [p.text, p.key]))
  const selected = perms.map((k) => permissions.find((p) => p.key === k)?.text ?? '').filter(Boolean)

  async function save() {
    setBusy(true)
    try {
      const body = {
        name, description: null, priority, permissions: perms,
        require_totp: requireTotp, laufwerk, ldap_gruppen: ldap,
      }
      const r = isNew ? await api.createGroup(body) : await api.updateGroup(group.id, body)
      const nach = r.abgleich ? ` · ${abgleichSatz(r.abgleich)}` : ''
      onToast((isNew ? `${name} angelegt` : `${name} gespeichert`) + nach,
        r.abgleich && !r.abgleich.ok ? 'bad' : 'ok')
      onSaved()
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Speichern fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  async function remove() {
    if (!group) return
    setBusy(true)
    try {
      const res = await api.deleteGroup(group.id)
      onToast(res.status)
      onSaved()
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : tr('Löschen fehlgeschlagen'), 'bad')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Drawer
      title={isNew ? tr('Gruppe anlegen') : name}
      subtitle={group?.is_system
        ? tr('Systemgruppe — Name und Priorität sind festgelegt') : undefined}
      onClose={onClose}
      footer={
        <>
          {!isNew && !group.is_system && (
            <button className="btn btn--halt" style={{ marginRight: 'auto' }}
              disabled={busy} onClick={() => void remove()}>{tr('Löschen')}</button>
          )}
          <button className="btn btn--ghost" onClick={onClose}>{tr('Verwerfen')}</button>
          <button className="btn btn--primary" disabled={busy || !name} onClick={() => void save()}>
            {busy ? tr('Wird gespeichert…') : isNew ? tr('Gruppe anlegen') : tr('Speichern')}
          </button>
        </>
      }
    >
      <Field label={tr('Name')}>
        <div className="row-item">
          <input value={name} disabled={group?.is_system} aria-label={tr('Gruppenname')}
            onChange={(e) => setName(e.target.value)} />
        </div>
      </Field>

      <Field label={tr('Priorität')}
        hint={tr('Kleinere Zahl gewinnt, wenn zwei Gruppen widersprechende Ressourcen vorgeben.')}>
        <div className="row-item">
          <input type="number" min={1} max={9999} value={priority}
            disabled={group?.is_system} aria-label={tr('Priorität')}
            onChange={(e) => setPriority(Number(e.target.value))} />
        </div>
      </Field>

      <Field label={tr('Rechte')}
        hint={tr('Ohne Rechte sieht ein Mitglied nur sein eigenes Dashboard. „Vollzugriff auf alles" schliesst alle übrigen ein.')}>
        <ChipSelect label={tr('Rechte')} selected={selected} options={permissions.map((p) => p.text)}
          onChange={(texts) => setPerms(texts.map((x) => byText[x]).filter(Boolean))} />
      </Field>

      <Field label={tr('Mitglieder aus dem Verzeichnis')}
        hint={tr('Wer in einer dieser Verzeichnisgruppen ist, ist auch in dieser Gruppe — bei der Anmeldung und nach jedem Abgleich. Von Hand Aufgenommene bleiben zusätzlich drin.')}>
        {ldapAngebot === null ? <p className="sub">{tr('Wird geladen…')}</p>
          : ldapAngebot.length === 0 && ldap.length === 0 ? (
            <p className="field__hint" style={{ margin: 0 }}>
              {tr('Es werden keine Gruppen aus dem Verzeichnis gelesen. Einrichten unter Verzeichnis → Gruppen aus dem Verzeichnis.')}
            </p>
          ) : (
            <ChipSelect label={tr('Mitglieder aus dem Verzeichnis')} selected={ldap}
              options={[...new Set([...ldapAngebot, ...ldap])].sort()} onChange={setLdap} />
          )}
        {vorschau && (
          <p className="note-info" style={{ margin: '10px 0 0' }}>
            {tr('Nach dem Speichern')}: {vorschau.dazu.length
              ? tr('{n} kommen dazu ({namen})', { n: vorschau.dazu.length, namen: vorschau.dazu.join(', ') })
              : tr('niemand kommt dazu')}
            {vorschau.weg.length > 0 && <> · {tr('{n} fallen weg ({namen})', { n: vorschau.weg.length, namen: vorschau.weg.join(', ') })}</>}
            {vorschau.noch_nie_angemeldet.length > 0 && <> · {tr('{n} weitere bei ihrer ersten Anmeldung', { n: vorschau.noch_nie_angemeldet.length })}</>}
          </p>
        )}
      </Field>

      <Toggle on={requireTotp} name={tr('Zweiter Faktor ist Pflicht')}
        note={tr('Mitglieder ohne zweiten Faktor können keinen Arbeitsplatz starten, bis sie ihn unter „Mein Konto“ eingerichtet haben. Die Anmeldung selbst bleibt möglich — sonst käme niemand an die Einrichtung.')}
        ariaLabel={tr('Zweiter Faktor ist Pflicht')}
        onChange={setRequireTotp} />

      <Toggle on={laufwerk} name={tr('Gruppenlaufwerk')}
        note={tr('Ein gemeinsames Laufwerk für alle Mitglieder, im Browser unter Meine Ablage und im Arbeitsplatz unter ~/Gruppen. Aus: Die Mitglieder sehen es nicht mehr, die Dateien bleiben auf der Platte. Gilt nur, solange die Gruppenlaufwerke unter Einstellungen → Dateien und Platz eingeschaltet sind.')}
        ariaLabel={tr('Gruppenlaufwerk')}
        onChange={setLaufwerk} />
    </Drawer>
  )
}

export function People({ onToast }: { onToast: (m: string, tone?: 'ok' | 'bad') => void }) {
  useLang()
  const [tab, setTab] = useState<Tab>('Nutzer')
  const [users, setUsers] = useState<User[] | null>(null)
  const [groups, setGroups] = useState<Group[]>([])
  const [permissions, setPermissions] = useState<Permission[]>([])
  const [editUser, setEditUser] = useState<User | null | undefined>()
  const [editGroup, setEditGroup] = useState<Group | null | undefined>()
  const [failed, setFailed] = useState<string | null>(null)
  const [nurOhne, setNurOhne] = useState(false)

  async function load() {
    try {
      const [u, g, p] = await Promise.all([api.users(), api.groups(), api.permissions()])
      setUsers(u); setGroups(g); setPermissions(p); setFailed(null)
    } catch (err) {
      setFailed(err instanceof ApiError ? err.message : 'Laden fehlgeschlagen')
    }
  }
  useEffect(() => { void load() }, [])

  if (failed) {
    return (
      <div className="wrap"><div className="empty">
        <p className="empty__title">{tr('Konnte nicht geladen werden')}</p>
        <p className="empty__body">{failed}</p>
        <button className="btn" onClick={() => void load()}>Erneut versuchen</button>
      </div></div>
    )
  }
  if (!users) return <div className="wrap"><p className="sub">Wird geladen…</p></div>

  return (
    <div className="wrap">
      <header className="topbar">
        <div>
          <p className="silk" style={{ marginBottom: 6 }}>{tr('Verwaltung')}</p>
          <h1 className="h-page">{tr('Nutzer und Gruppen')}</h1>
        </div>
        <button className="btn btn--primary"
          onClick={() => (tab === 'Nutzer' ? setEditUser(null) : setEditGroup(null))}>
          {tab === 'Nutzer' ? tr('Nutzer anlegen') : tr('Gruppe anlegen')}
        </button>
      </header>

      <div className="seg" role="radiogroup" aria-label={tr('Ansicht')} style={{ marginBottom: 20 }}>
        {(['Nutzer', 'Gruppen'] as Tab[]).map((x) => (
          <button key={x} type="button" role="radio" aria-checked={tab === x}
            className={`seg__opt${tab === x ? ' is-on' : ''}`} onClick={() => setTab(x)}>
            {tr(x)} <span className="data" style={{ opacity: .6 }}>
              {x === 'Nutzer' ? users.length : groups.length}
            </span>
          </button>
        ))}
      </div>

      {tab === 'Nutzer' && users.some((u) => u.group_ids.length === 0) && (
        <div style={{ marginBottom: 12 }}>
          <Toggle on={nurOhne} name={tr('Nur Konten ohne Gruppe')}
            note={tr('{n} Konten sind in keiner Gruppe und sehen ein leeres Dashboard.',
              { n: users.filter((u) => u.group_ids.length === 0).length })}
            onChange={setNurOhne} />
        </div>
      )}

      <div className="panel" style={{ padding: '14px 0 0' }}>
        {tab === 'Nutzer' ? (
          <table className="tbl">
            <thead>
              <tr>
                <th style={{ paddingLeft: 20 }}>{tr('Nutzer')}</th>
                <th>{tr('Gruppen')}</th>
                <th>{tr('Zuletzt angemeldet')}</th>
                <th>{tr('Status')}</th>
              </tr>
            </thead>
            <tbody>
              {users.filter((u) => !nurOhne || u.group_ids.length === 0).map((u) => (
                <tr key={u.id} tabIndex={0} onClick={() => setEditUser(u)}
                  onKeyDown={(e) => { if (e.key === 'Enter') setEditUser(u) }}>
                  <td style={{ paddingLeft: 20 }}>
                    <div style={{ fontWeight: 500 }}>{u.username}</div>
                    {u.display_name && u.display_name !== u.username && (
                      <div style={{ fontSize: 12, color: 'var(--mute)' }}>{u.display_name}</div>
                    )}
                  </td>
                  <td style={{ color: 'var(--label)' }}>
                    {u.group_ids.length ? u.group_ids.map((g) => {
                      const n = groups.find((x) => x.id === g)?.name
                      const ldap = (u.verzeichnis_group_ids ?? []).includes(g)
                      return n ? <span key={g} title={ldap ? tr('aus dem Verzeichnis') : undefined}
                        style={{ marginRight: 6 }}>{n}{ldap ? ' ·L' : ''}</span> : null
                    }) : <span className="chip">{tr('ohne Gruppe')}</span>}
                  </td>
                  <td className="data" style={{ color: 'var(--mute)', fontSize: 12 }}>
                    {u.last_login_at ? ago(new Date(u.last_login_at).getTime()) : tr('noch nie')}
                  </td>
                  <td><Led status={u.is_active ? 'running' : 'stopped'} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <table className="tbl">
            <thead>
              <tr>
                <th style={{ paddingLeft: 20 }}>{tr('Gruppe')}</th>
                <th>{tr('Priorität')}</th>
                <th>{tr('Rechte')}</th>
                <th>{tr('Mitglieder')}</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => (
                <tr key={g.id} tabIndex={0} onClick={() => setEditGroup(g)}
                  onKeyDown={(e) => { if (e.key === 'Enter') setEditGroup(g) }}>
                  <td style={{ paddingLeft: 20 }}>
                    <div style={{ fontWeight: 500 }}>{g.name}</div>
                    {g.is_system && <div className="silk" style={{ marginTop: 2 }}>{tr('Systemgruppe')}</div>}
                  </td>
                  <td className="data" style={{ color: 'var(--label)' }}>{g.priority}</td>
                  <td style={{ color: 'var(--label)', fontSize: 12.5 }}>
                    {g.permissions.length
                      ? g.permissions.map((k) => permissions.find((p) => p.key === k)?.text ?? k).join(', ')
                      : tr('nur eigenes Dashboard')}
                  </td>
                  <td className="data" style={{ color: 'var(--label)' }}>
                    {g.member_count}
                    {g.ldap_gruppen?.length > 0 && (
                      <span className="silk" style={{ marginLeft: 8 }} title={tr('Mitglieder aus dem Verzeichnis')}>
                        ← {g.ldap_gruppen.join(', ')}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {editUser !== undefined && (
        <UserEditor user={editUser} groups={groups} onToast={onToast}
          onClose={() => setEditUser(undefined)}
          onSaved={() => { setEditUser(undefined); void load() }} />
      )}
      {editGroup !== undefined && (
        <GroupEditor group={editGroup} permissions={permissions} onToast={onToast}
          onClose={() => setEditGroup(undefined)}
          onSaved={() => { setEditGroup(undefined); void load() }} />
      )}
    </div>
  )
}
