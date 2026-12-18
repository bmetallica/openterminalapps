#!/usr/bin/env bash
# Prüft die Umfragen in den News (Handbuch Kapitel 11, 2026-12-18).
#
#   * Anlegen nur, wer News schreibt; Prüfung der Fragen.
#   * Antworten: abgeben, ändern (eine Teilnahme, nicht zwei), zurückziehen.
#   * Ergebnisse und CSV nur für die Verwaltung, in Prozent je Möglichkeit,
#     Freitexte vollständig, ohne Namen.
#   * In der Datenbank steht kein Konto und kein Anmeldename bei den Antworten.
#   * Gibt es Antworten, lassen sich Fragen nicht mehr umbauen.
#   * Geschlossen: keine Antworten mehr. Beitrag gelöscht: Ergebnisse bleiben.
#
# Legt eigene Beiträge und Umfragen an und löscht sie am Ende wieder.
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
U1="ota-teilt-a"; U2="ota-teilt-b"; PW="TeiltOrdner2026!ab"
TAG="Prüfumfrage $$"

api()  { local j="$1"; shift; curl -sk -b "$TMP/$j.jar" -c "$TMP/$j.jar" -H 'Content-Type: application/json' "$@"; }
code() { local j="$1"; shift; curl -sk -o /dev/null -w '%{http_code}' -b "$TMP/$j.jar" -H 'Content-Type: application/json' "$@"; }
jqp()  { python3 -c "import sys,json;d=json.load(sys.stdin);print($1)" 2>/dev/null; }
login() { api "$1" -X POST "$B/api/auth/login" -d "{\"username\":\"$2\",\"password\":\"$3\"}" >/dev/null; }
tagq() { python3 -c "import urllib.parse,sys;print(urllib.parse.quote(sys.argv[1]))" "$TAG"; }

NID=""
aufraeumen() {
  [ -n "$NID" ] && api a -X DELETE "$B/api/news/$NID" >/dev/null
  for u in $(api a "$B/api/news/umfragen/ergebnisse?tag=$(tagq)" | jqp "' '.join(x['id'] for x in d['umfragen'])"); do
    api a -X DELETE "$B/api/news/umfragen/$u" >/dev/null
  done
  rm -rf "$TMP"
}
trap aufraeumen EXIT

login a "$ADMIN" "$ADMIN_PW"
for n in "$U1" "$U2"; do "$ROOT/scripts/lokales-testkonto.sh" "$n" "$PW" "$n@ota.invalid" users >/dev/null; done
login u1 "$U1" "$PW"; login u2 "$U2" "$PW"

umfrage() {  # umfrage <entwurf> <geschlossen> — der Beitrag als JSON
  python3 - "$TAG" "$1" "$2" <<'PY'
import json, sys
tag, entwurf, zu = sys.argv[1], sys.argv[2] == "1", sys.argv[3] == "1"
print(json.dumps({"titel": "Prüfbeitrag mit Umfrage", "text": "Bitte mitmachen", "entwurf": entwurf,
  "umfrage": {"tag": tag, "geschlossen": zu, "ende_am": None, "fragen": [
    {"id": "toll", "text": "Ist OTA toll?", "art": "auswahl", "optionen": ["ja", "nein"]},
    {"id": "note", "text": "Bewerte OTA", "art": "auswahl", "optionen": ["1", "2", "3", "4", "5", "6"]},
    {"id": "mehr", "text": "Was nutzt du?", "art": "auswahl", "optionen": ["Git", "KI", "Ablage"], "mehrfach": True},
    {"id": "besser", "text": "Was können wir besser machen?", "art": "freitext"}]}}))
PY
}

echo "Umfragen anlegen"
expect 403 "$(code u1 -X POST "$B/api/news" -d "$(umfrage 0 0)")" "Ein Nutzer legt keine Umfrage an"
FALSCH=$(umfrage 0 0 | python3 -c "import sys,json;d=json.load(sys.stdin);d['umfrage']['fragen'][0]['optionen']=['nur eine'];print(json.dumps(d))")
expect 400 "$(code a -X POST "$B/api/news" -d "$FALSCH")" "Auswahl mit nur einer Möglichkeit abgelehnt"
NID=$(api a -X POST "$B/api/news" -d "$(umfrage 1 0)" | jqp "d['id']")
[ -n "$NID" ] && ok "Beitrag mit Umfrage als Entwurf angelegt" || { bad "Nicht angelegt"; exit 1; }
expect 404 "$(code u1 -X PUT "$B/api/news/$NID/umfrage" -d '{"antworten":{"toll":[0]}}')" "Im Entwurf antwortet niemand"
api a -X PUT "$B/api/news/$NID" -d "$(umfrage 0 0)" >/dev/null
expect True "$(api u1 "$B/api/news" | jqp "next(b for b in d['beitraege'] if b['id']=='$NID')['umfrage']['offen']")" \
  "Veröffentlicht: Der Nutzer sieht die offene Umfrage"
expect False "$(api u1 "$B/api/news" | jqp "'teilnahmen' in next(b for b in d['beitraege'] if b['id']=='$NID')['umfrage']")" \
  "… aber nicht, wie viele teilgenommen haben"

echo
echo "Antworten"
expect 400 "$(code u1 -X PUT "$B/api/news/$NID/umfrage" -d '{"antworten":{"toll":[0,1]}}')" "Zwei Antworten bei Einfachauswahl abgelehnt"
expect 400 "$(code u1 -X PUT "$B/api/news/$NID/umfrage" -d '{"antworten":{"toll":[7]}}')" "Unbekannte Möglichkeit abgelehnt"
expect 400 "$(code u1 -X PUT "$B/api/news/$NID/umfrage" -d '{"antworten":{}}')" "Leere Antwort abgelehnt"
expect 200 "$(code u1 -X PUT "$B/api/news/$NID/umfrage" -d '{"antworten":{"toll":[1],"note":[3],"mehr":[0,1],"besser":"Mehr Kaffee"}}')" "Nutzer 1 antwortet"
expect 200 "$(code u1 -X PUT "$B/api/news/$NID/umfrage" -d '{"antworten":{"toll":[0],"note":[0],"mehr":[0,1],"besser":"Alles prima"}}')" "Nutzer 1 ändert seine Antwort"
expect "[0]" "$(api u1 "$B/api/news" | jqp "next(b for b in d['beitraege'] if b['id']=='$NID')['umfrage']['meine']['toll']")" \
  "Er sieht seine geänderte Antwort"
expect 200 "$(code u2 -X PUT "$B/api/news/$NID/umfrage" -d '{"antworten":{"toll":[0],"note":[1],"mehr":[2]}}')" "Nutzer 2 antwortet (ohne Freitext)"
expect None "$(api u2 "$B/api/news" | jqp "next(b for b in d['beitraege'] if b['id']=='$NID')['umfrage']['meine'].get('besser')")" \
  "Nutzer 2 sieht nur seine eigene Antwort"

echo
echo "Ergebnisse"
expect 403 "$(code u1 "$B/api/news/umfragen/ergebnisse?tag=$(tagq)")" "Ein Nutzer sieht keine Ergebnisse"
expect 403 "$(code u1 "$B/api/news/umfragen/ergebnisse.csv?tag=$(tagq)")" "… und keinen Export"
E=$(api a "$B/api/news/umfragen/ergebnisse?tag=$(tagq)")
expect 2 "$(jqp "d['umfragen'][0]['teilnahmen']" <<<"$E")" "Zwei Teilnahmen (Ändern zählt nicht doppelt)"
expect "100.0 0.0" "$(jqp "' '.join(str(o['prozent']) for o in d['umfragen'][0]['fragen'][0]['optionen'])" <<<"$E")" \
  "Ist OTA toll: 100 % ja, 0 % nein"
expect "50.0 50.0" "$(jqp "' '.join(str(o['prozent']) for o in d['umfragen'][0]['fragen'][1]['optionen'][:2])" <<<"$E")" \
  "Schulnote: je 50 % für 1 und 2"
expect "Alles prima" "$(jqp "'|'.join(d['umfragen'][0]['fragen'][3]['texte'])" <<<"$E")" \
  "Freitext: nur die geänderte Antwort, ohne Namen"
grep -q "$U1\|$U2" <<<"$E" && bad "Ein Anmeldename steht in den Ergebnissen" || ok "Kein Anmeldename in den Ergebnissen"
CSV=$(api a "$B/api/news/umfragen/ergebnisse.csv?tag=$(tagq)")
grep -q "Alles prima" <<<"$CSV" && ok "CSV enthält die Freitexte" || bad "CSV ohne Freitext"
grep -q "$U1\|$U2" <<<"$CSV" && bad "Ein Anmeldename steht im CSV" || ok "Kein Anmeldename im CSV"
UID1=$(docker exec ota-db psql -U ota -d ota -tAc "select id from users where username='$U1'")
DB=$(docker exec ota-db psql -U ota -d ota -tAc "select teilnehmer||antworten::text from umfrage_antworten a join umfragen u on u.id=a.umfrage_id where u.tag='$TAG'")
grep -q "$UID1\|$U1" <<<"$DB" && bad "In der Datenbank steht das Konto bei der Antwort" \
  || ok "In der Datenbank steht kein Konto bei den Antworten"

echo
echo "Umbau, Schließen, Löschen"
UMBAU=$(umfrage 0 0 | python3 -c "import sys,json;d=json.load(sys.stdin);d['umfrage']['fragen'].pop();print(json.dumps(d))")
expect 409 "$(code a -X PUT "$B/api/news/$NID" -d "$UMBAU")" "Mit Antworten: Frage entfernen geht nicht"
TIPPO=$(umfrage 0 0 | sed 's/Ist OTA toll?/Ist OTA richtig toll?/')
expect 200 "$(code a -X PUT "$B/api/news/$NID" -d "$TIPPO")" "Text korrigieren geht"
expect 200 "$(code u2 -X DELETE "$B/api/news/$NID/umfrage")" "Nutzer 2 zieht seine Antwort zurück"
expect 1 "$(api a "$B/api/news/umfragen/ergebnisse?tag=$(tagq)" | jqp "d['umfragen'][0]['teilnahmen']")" "Noch eine Teilnahme"
api a -X PUT "$B/api/news/$NID" -d "$(umfrage 0 1 | sed 's/Ist OTA toll?/Ist OTA richtig toll?/')" >/dev/null
expect 409 "$(code u2 -X PUT "$B/api/news/$NID/umfrage" -d '{"antworten":{"toll":[0]}}')" "Geschlossen: keine Antworten mehr"
expect 200 "$(code a -X DELETE "$B/api/news/$NID")" "Beitrag gelöscht"
NID=""
expect "1 None" "$(api a "$B/api/news/umfragen/ergebnisse?tag=$(tagq)" | jqp "f\"{d['umfragen'][0]['teilnahmen']} {d['umfragen'][0]['news_id']}\"")" \
  "Die Ergebnisse bleiben ohne Beitrag"
UMF=$(api a "$B/api/news/umfragen/ergebnisse?tag=$(tagq)" | jqp "d['umfragen'][0]['id']")
expect 403 "$(code u1 -X DELETE "$B/api/news/umfragen/$UMF")" "Ein Nutzer löscht keine Ergebnisse"
expect 200 "$(code a -X DELETE "$B/api/news/umfragen/$UMF")" "Die Verwaltung löscht die Umfrage"
expect 404 "$(code a "$B/api/news/umfragen/ergebnisse?tag=$(tagq)")" "Der Tag ist weg"
AKT=$(api a "$B/api/admin/audit?limit=50" | jqp "' '.join(e['action'] for e in d)")
for x in umfrage.exportiert umfrage.geloescht; do
  grep -qw "$x" <<<"$AKT" && ok "Im Protokoll: $x" || bad "Nicht im Protokoll: $x"
done

echo
printf '  bestanden: %d   fehlgeschlagen: %d\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
