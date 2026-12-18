#!/usr/bin/env bash
# Prüft die geteilten Ordner (Handbuch Kapitel 31 und 17, 2026-12-18).
#
#   * Wer einen Ordner nicht sehen darf, bekommt 404 — auch die Verwaltung.
#   * Wer nur lesen darf, bekommt beim Schreiben 403.
#   * Die Personensuche antwortet erst ab drei Zeichen.
#   * Der eigentliche Zweck: Im **laufenden** Arbeitsplatz des Empfängers
#     erscheint der Ordner sofort unter /mnt/shares/<besitzer>/<name>, nur
#     lesbar oder beschreibbar je nach Recht, und verschwindet beim Entziehen.
#   * Löschen nimmt ihn überall weg; alles steht im Protokoll.
#
# Legt einen Ordner an und löscht ihn am Ende. Die beiden Prüfkonten bleiben
# (wie bei den anderen Prüfreihen); eine Sitzung, die hier gestartet wurde,
# wird wieder beendet.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$ROOT/deploy/.env" ] && [ -z "${OTA_TEST_ADMIN_PW:-}" ] && { set -a; . "$ROOT/deploy/.env"; set +a; }

pass=0; fail=0
ok()  { printf '  \033[32m✓\033[0m %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  \033[31m✗\033[0m %s\n' "$1"; fail=$((fail+1)); }
expect() { if [ "$2" = "$1" ]; then ok "$3 ($2)"; else bad "$3 — erwartet $1, bekommen $2"; fi; }

B="${OTA_BASE:-$("$(dirname "$0")/ota-adresse.sh")}"
TMP="$(mktemp -d)"
ADMIN="${OTA_TEST_ADMIN:-notfall}"
ADMIN_PW="${OTA_TEST_ADMIN_PW:?OTA_TEST_ADMIN_PW fehlt}"
BESITZER="ota-teilt-a"; EMPF="ota-teilt-b"; PW="TeiltOrdner2026!ab"

api()  { local j="$1"; shift; curl -sk -b "$TMP/$j.jar" -c "$TMP/$j.jar" -H 'Content-Type: application/json' "$@"; }
code() { local j="$1"; shift; curl -sk -o /dev/null -w '%{http_code}' -b "$TMP/$j.jar" -H 'Content-Type: application/json' "$@"; }
jqp()  { python3 -c "import sys,json;d=json.load(sys.stdin);print($1)" 2>/dev/null; }
login() { api "$1" -X POST "$B/api/auth/login" -d "{\"username\":\"$2\",\"password\":\"$3\"}" >/dev/null; }
laeuft() { [ -n "$1" ] && [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = true ]; }
# Wartet bis zu zehn Sekunden, bis ein Befehl im Container gelingt (oder nicht).
warte() { local soll="$1"; shift; for _ in $(seq 20); do
  if docker exec "$CN" sh -c "$*" >/dev/null 2>&1; then [ "$soll" = ja ] && return 0
  else [ "$soll" = nein ] && return 0; fi; sleep 0.5; done; return 1; }

OID=""; SID=""
aufraeumen() {
  [ -n "$OID" ] && api a -X DELETE "$B/api/freigaben/$OID" >/dev/null
  [ -n "$SID" ] && api b -X DELETE "$B/api/sessions/$SID" >/dev/null
  rm -rf "$TMP"
}
trap aufraeumen EXIT

echo "Geteilte Ordner"
login adm "$ADMIN" "$ADMIN_PW"
"$ROOT/scripts/lokales-testkonto.sh" "$BESITZER" "$PW" "$BESITZER@ota.invalid" users >/dev/null
EMPF_ID=$("$ROOT/scripts/lokales-testkonto.sh" "$EMPF" "$PW" "$EMPF@ota.invalid" users | tail -1)
login a "$BESITZER" "$PW"
login b "$EMPF" "$PW"

expect 401 "$(curl -sk -o /dev/null -w '%{http_code}' "$B/api/freigaben")" "Ohne Anmeldung nichts"
expect 200 "$(code a "$B/api/freigaben")" "Liste der eigenen"
expect 0 "$(api a "$B/api/freigaben/personen?q=ot" | jqp "len(d)")" "Suche unter drei Zeichen bleibt leer"
expect True "$(api a "$B/api/freigaben/personen?q=ota-teilt" | jqp "any(p['id']=='$EMPF_ID' for p in d)")" \
  "Ab drei Zeichen findet sie den Empfänger"
expect False "$(api a "$B/api/freigaben/personen?q=ota-teilt" | jqp "any(p['username']=='$BESITZER' for p in d)")" \
  "… aber nicht sich selbst"

echo
echo "Anlegen und Rechte"
expect 400 "$(code a -X POST "$B/api/freigaben" -d '{"name":"../raus"}')" "Name mit Schrägstrich abgelehnt"
OID=$(api a -X POST "$B/api/freigaben" -d '{"name":"Prüf Ordner"}' | jqp "d['id']")
[ -n "$OID" ] && ok "Ordner angelegt" || { bad "Ordner nicht angelegt"; exit 1; }
expect 409 "$(code a -X POST "$B/api/freigaben" -d '{"name":"Prüf Ordner"}')" "Doppelter Name abgelehnt"
echo "von-a-$$" > "$TMP/a.txt"
# Ohne api(): dessen JSON-Kopfzeile verdürbe die Formulardaten.
curl -sk -b "$TMP/a.jar" -F "file=@$TMP/a.txt" "$B/api/freigaben/$OID/hochladen" >/dev/null
expect "von-a-$$" "$(api a "$B/api/freigaben/$OID/datei?path=a.txt")" "Besitzer legt eine Datei ab"

expect 404 "$(code b "$B/api/freigaben/$OID/dateien")" "Ein Fremder sieht den Ordner nicht"
expect 404 "$(code adm "$B/api/freigaben/$OID/dateien")" "Auch die Verwaltung nicht"
expect 404 "$(code b -X PUT "$B/api/freigaben/$OID/empfaenger" -d '[]')" "Ein Fremder teilt ihn nicht"

expect 200 "$(code a -X PUT "$B/api/freigaben/$OID/empfaenger" -d "[{\"user_id\":\"$EMPF_ID\",\"schreiben\":false}]")" \
  "Mit dem Empfänger geteilt, nur lesen"
expect "von-a-$$" "$(api b "$B/api/freigaben/$OID/datei?path=a.txt")" "Der Empfänger liest"
expect 403 "$(code b -X POST "$B/api/freigaben/$OID/ordner" -d '{"path":"","name":"x"}')" "… schreibt aber nicht"
expect 403 "$(code b -X DELETE "$B/api/freigaben/$OID/dateien?path=a.txt")" "… und löscht nicht"
expect 403 "$(code b -X DELETE "$B/api/freigaben/$OID")" "Den Ordner löscht nur der Besitzer"
expect 403 "$(code b -X PATCH "$B/api/freigaben/$OID" -d '{"name":"anders"}')" "Umbenennen auch"

echo
echo "Im laufenden Arbeitsplatz"
SID=$(api b "$B/api/sessions" | jqp "next((s['id'] for s in d if s['status'] in ('running','starting')), '')")
if [ -n "$SID" ]; then
  SID_ALT="$SID"; SID=""   # eine schon laufende nicht beenden
else
  WS=$(api b "$B/api/templates" | jqp "next((t['id'] for t in d if t['mode'] == 'workspace'), '')")
  SID=$(api b -X POST "$B/api/sessions" -d "{\"template_id\":\"$WS\"}" | jqp "d.get('id','')")
  SID_ALT="$SID"
fi
CN=""; [ -n "$SID_ALT" ] && CN="ota-s-$(echo "$SID_ALT" | cut -c1-12)"
for _ in $(seq 30); do laeuft "$CN" && break; sleep 3; done

if laeuft "$CN"; then
  ORT="/mnt/shares/$BESITZER/Prüf Ordner"
  warte ja "cat '$ORT/a.txt'" && ok "Der Ordner liegt im Container unter $ORT" \
    || bad "Der Ordner ist im Container nicht angekommen"
  expect "/mnt/shares" "$(docker exec "$CN" sh -c 'readlink "$HOME"/shares' | tr -d '\r\n')" \
    "Im Zuhause steht „shares“ als Verweis darauf"
  docker exec -u 1000 "$CN" sh -c "echo x > '$ORT/b.txt'" 2>/dev/null \
    && bad "Nur lesen, und trotzdem beschreibbar" || ok "Nur lesen: Schreiben im Container scheitert"

  api a -X PUT "$B/api/freigaben/$OID/empfaenger" -d "[{\"user_id\":\"$EMPF_ID\",\"schreiben\":true}]" >/dev/null
  if docker exec -u 1000 "$CN" sh -c "for i in \$(seq 20); do echo von-b-$$ > '$ORT/b.txt' && exit 0; sleep 0.5; done; exit 1" 2>/dev/null; then
    ok "Auf lesen und schreiben umgestellt: Der Container schreibt"
  else
    bad "Nach dem Umstellen nicht beschreibbar"
  fi
  expect "von-b-$$" "$(api a "$B/api/freigaben/$OID/datei?path=b.txt")" "Der Besitzer sieht, was der Container schrieb"
  EIGNER=$(stat -c %u "${OTA_SHAREFILES_ROOT:-/srv/ota/sharefiles}"/*/"$OID"/b.txt 2>/dev/null)
  expect 1000 "$EIGNER" "Auf dem Host gehört die Datei uid 1000"

  api a -X PUT "$B/api/freigaben/$OID/empfaenger" -d '[]' >/dev/null
  warte nein "test -e '$ORT'" && ok "Entzogen: Der Ordner ist im Container weg" \
    || bad "Entzogen, aber im Container noch da"
  expect 404 "$(code b "$B/api/freigaben/$OID/dateien")" "… und über die Oberfläche auch"
else
  bad "Kein laufender Arbeitsplatz für den Empfänger — Einhängen ungeprüft"
fi

echo
echo "Verlassen und Löschen"
api a -X PUT "$B/api/freigaben/$OID/empfaenger" -d "[{\"user_id\":\"$EMPF_ID\",\"schreiben\":true}]" >/dev/null
expect 200 "$(code b -X DELETE "$B/api/freigaben/$OID/mich")" "Der Empfänger verlässt den Ordner"
expect 0 "$(api b "$B/api/freigaben" | jqp "len(d['mit_mir'])")" "… und hat ihn nicht mehr in der Liste"
expect 200 "$(code a -X DELETE "$B/api/freigaben/$OID")" "Der Besitzer löscht ihn"
GEL="$OID"; OID=""
expect 404 "$(code a "$B/api/freigaben/$GEL/dateien")" "Gelöscht ist weg"
for _ in $(seq 20); do ls -d "${OTA_SHAREFILES_ROOT:-/srv/ota/sharefiles}"/*/"$GEL" >/dev/null 2>&1 || break; sleep 0.5; done
ls -d "${OTA_SHAREFILES_ROOT:-/srv/ota/sharefiles}"/*/"$GEL" >/dev/null 2>&1 \
  && bad "Die Dateien liegen noch auf dem Host" || ok "Die Dateien sind auch auf dem Host weg"

AKT=$(api adm "$B/api/admin/audit?limit=100" | jqp "' '.join(e['action'] for e in d if e.get('object_id')=='$GEL')")
for a in freigabe.angelegt freigabe.hochgeladen freigabe.geteilt freigabe.verlassen freigabe.geloescht; do
  grep -qw "$a" <<<"$AKT" && ok "Im Protokoll: $a" || bad "Nicht im Protokoll: $a"
done

echo
printf '  bestanden: %d   fehlgeschlagen: %d\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
