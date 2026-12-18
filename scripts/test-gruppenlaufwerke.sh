#!/usr/bin/env bash
# Prüft, dass sich Gruppenlaufwerke abschalten lassen (Handbuch Kapitel 17,
# 2026-12-18): für die ganze Anlage (Einstellungen → Dateien und Platz) und
# je Gruppe (Nutzer → Gruppen → Gruppenlaufwerk).
#
#   * Aus: keine Laufwerke in der Liste, jeder Zugriff 404, Dateien bleiben.
#   * Wieder an: dieselben Dateien sind wieder da.
#   * Beides steht im Protokoll.
#
# Stellt am Ende beide Schalter so zurück, wie es sie vorgefunden hat.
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
NUTZER="ota-teilt-b"; PW="TeiltOrdner2026!ab"

api()  { local j="$1"; shift; curl -sk -b "$TMP/$j.jar" -c "$TMP/$j.jar" -H 'Content-Type: application/json' "$@"; }
code() { local j="$1"; shift; curl -sk -o /dev/null -w '%{http_code}' -b "$TMP/$j.jar" -H 'Content-Type: application/json' "$@"; }
jqp()  { python3 -c "import sys,json;d=json.load(sys.stdin);print($1)" 2>/dev/null; }
login() { api "$1" -X POST "$B/api/auth/login" -d "{\"username\":\"$2\",\"password\":\"$3\"}" >/dev/null; }

login adm "$ADMIN" "$ADMIN_PW"
"$ROOT/scripts/lokales-testkonto.sh" "$NUTZER" "$PW" "$NUTZER@ota.invalid" users >/dev/null
login u "$NUTZER" "$PW"

GID=$(api u "$B/api/groupfiles" | jqp "next((g['id'] for g in d if g['name']=='users'),'')")
VORHER_AN=$(api adm "$B/api/admin/settings" | jqp "d['gruppenlaufwerke']")
# Die Gruppe so, wie die Oberfläche sie speichert: alle Felder zurück.
GRUPPE=$(api adm "$B/api/admin/groups" | jqp "json.dumps(next(g for g in d if g['slug']=='users'))")
gruppe_setzen() {
  python3 -c "import sys,json;g=json.loads(sys.argv[1]);print(json.dumps({'name':g['name'],'description':None,'priority':g['priority'],'permissions':g['permissions'],'require_totp':g['require_totp'],'laufwerk':sys.argv[2]=='an'}))" "$GRUPPE" "$1" \
    | api adm -X PUT "$B/api/admin/groups/$GID" -d @- -o /dev/null -w '%{http_code}'
}
aufraeumen() {
  [ "$VORHER_AN" = True ] && api adm -X PUT "$B/api/admin/settings" -d '{"gruppenlaufwerke":true}' >/dev/null
  [ -n "$GID" ] && gruppe_setzen an >/dev/null
  rm -rf "$TMP"
}
trap aufraeumen EXIT

echo "Gruppenlaufwerke abschaltbar"
[ -n "$GID" ] && ok "Der Nutzer hat das Laufwerk der Gruppe users" || { bad "Kein Laufwerk users — Gruppenlaufwerke schon aus?"; exit 1; }
echo "marke-$$" > "$TMP/g.txt"
curl -sk -b "$TMP/u.jar" -F "file=@$TMP/g.txt" "$B/api/groupfiles/$GID/upload" >/dev/null
expect "marke-$$" "$(api u "$B/api/groupfiles/$GID/file?path=g.txt")" "Eine Datei liegt darin"

echo
echo "Für die ganze Anlage"
expect 403 "$(code u -X PUT "$B/api/admin/settings" -d '{"gruppenlaufwerke":false}')" "Ein Nutzer schaltet nichts ab"
api adm -X PUT "$B/api/admin/settings" -d '{"gruppenlaufwerke":false}' >/dev/null
expect False "$(api adm "$B/api/admin/settings" | jqp "d['gruppenlaufwerke']")" "Abgeschaltet"
expect 0 "$(api u "$B/api/groupfiles" | jqp "len(d)")" "Die Liste ist leer"
expect 404 "$(code u "$B/api/groupfiles/$GID")" "Das Laufwerk gibt es nicht mehr"
expect 404 "$(code u "$B/api/groupfiles/$GID/file?path=g.txt")" "Die Datei auch nicht"
expect 404 "$(code u -X POST "$B/api/groupfiles/$GID/dir" -d '{"path":"","name":"x"}')" "Anlegen geht nicht"
api adm -X PUT "$B/api/admin/settings" -d '{"gruppenlaufwerke":true}' >/dev/null
expect "marke-$$" "$(api u "$B/api/groupfiles/$GID/file?path=g.txt")" "Wieder an: Die Datei ist noch da"

echo
echo "Je Gruppe"
expect 200 "$(gruppe_setzen aus)" "Gruppe users ohne Laufwerk gespeichert"
expect False "$(api adm "$B/api/admin/groups" | jqp "next(g['laufwerk'] for g in d if g['slug']=='users')")" \
  "Die Gruppe zeigt es an"
expect False "$(api u "$B/api/groupfiles" | jqp "any(g['id']=='$GID' for g in d)")" "Das Laufwerk fehlt in der Liste"
expect 404 "$(code u "$B/api/groupfiles/$GID/file?path=g.txt")" "Kein Zugriff mehr"
expect 200 "$(gruppe_setzen an)" "Wieder mit Laufwerk"
expect "marke-$$" "$(api u "$B/api/groupfiles/$GID/file?path=g.txt")" "Die Datei ist noch da"
api u -X DELETE "$B/api/groupfiles/$GID?path=g.txt" >/dev/null

echo
AKT=$(api adm "$B/api/admin/audit?limit=50" | jqp "' '.join(e['action'] for e in d)")
grep -qw settings.gruppenlaufwerke <<<"$AKT" && ok "Im Protokoll: settings.gruppenlaufwerke" \
  || bad "Nicht im Protokoll: settings.gruppenlaufwerke"
LW=$(api adm "$B/api/admin/audit?limit=50" | jqp "str(any(e['action']=='group.updated' and 'laufwerk' in (e.get('detail') or {}) for e in d))")
expect True "$LW" "Im Protokoll: Laufwerk der Gruppe geändert"

echo
printf '  bestanden: %d   fehlgeschlagen: %d\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
