#!/usr/bin/env bash
# Alle geretteten Root-Arbeitsplätze in einem Durchgang zurückspielen.
# Handbuch, Kapitel 12 („Nach einem Neustart startet kein Container“).
#
#   sudo scripts/plaetze-zurueckspielen.sh <rettung> --verwalter <admin> --bilder <tsv>
#   sudo scripts/plaetze-zurueckspielen.sh <rettung> --verwalter <admin> --bilder <tsv> --nur ota-s-… [--nur …]
#
# <rettung>   Ordner mit je einem Unterordner ota-s-<kennung> pro Arbeitsplatz,
#             darin die gerettete beschreibbare Schicht (siehe Kapitel 12).
# --verwalter Anmeldename eines Administrators; steht im Protokoll als Handelnder.
# --bilder    Datei mit „<container> … <image>“ je Zeile (Leerraum getrennt) — das Image
#             des alten Containers steht in der letzten Spalte (z. B. erzeugt mit
#             docker ps -a --format '{{.Names}}\t{{.CreatedAt}}\t{{.Image}}').
#
# Je Arbeitsplatz, einer nach dem anderen:
#   1. Gibt es schon einen Container dieses Namens, wird er **übersprungen** —
#      er wurde nach dem Ausfall neu aufgebaut und vielleicht schon benutzt.
#   2. Als Verwaltung starten (baut den Container neu, wie Betrieb →
#      Arbeitsplätze → Starten) und gleich wieder anhalten.
#   3. scripts/platz-zurueckspielen.sh mit dem alten Image als --bild. Passt das
#      Image nicht, bleibt der Arbeitsplatz frisch und angehalten; er steht
#      am Ende in der Liste.
# Danach ist jeder Arbeitsplatz **angehalten**, wie vorher. Der Nutzer setzt ihn
# beim nächsten Start einfach fort.
#
#   --probe   nur zeigen, was geschähe; startet und ändert nichts
#   --nur X   nur diesen Arbeitsplatz (mehrfach möglich)
set -uo pipefail
cd "$(dirname "$0")/.."

RETTUNG="" VERWALTER="" BILDER="" PROBE=0 NUR=()
while [ $# -gt 0 ]; do
  case "$1" in
    --verwalter) VERWALTER="${2:-}"; shift 2 ;;
    --bilder) BILDER="${2:-}"; shift 2 ;;
    --nur) NUR+=("${2:-}"); shift 2 ;;
    --probe) PROBE=1; shift ;;
    -h|--help) sed -n '2,31p' "$0"; exit 0 ;;
    -*) echo "Unbekannte Option: $1" >&2; exit 2 ;;
    *) RETTUNG=${1%/}; shift ;;
  esac
done
[ -n "$RETTUNG" ] && [ -n "$VERWALTER" ] && [ -n "$BILDER" ] || { sed -n '2,31p' "$0"; exit 2; }
[ "$(id -u)" = 0 ] || { echo "Bitte als root (sudo)." >&2; exit 1; }
[ -d "$RETTUNG" ] || { echo "$RETTUNG gibt es nicht." >&2; exit 1; }
[ -f "$BILDER" ] || { echo "$BILDER gibt es nicht." >&2; exit 1; }

aktion() {  # aktion <zeigen|starten|anhalten> <kennung>
  docker exec -i -w /app ota-api python - "$1" "$2" "$VERWALTER" < scripts/platz_aktion.py 2>&1 | tail -1
}

# Verwalter prüfen, bevor irgendetwas passiert.
erste=$(ls -d "$RETTUNG"/ota-s-* 2>/dev/null | head -1)
[ -n "$erste" ] || { echo "In $RETTUNG liegt kein ota-s-…" >&2; exit 1; }
t=$(aktion zeigen "${erste##*/ota-s-}")
case "$t" in *"kein Administrator"*) echo "$t" >&2; exit 1 ;; esac

OK=() UEBER=() FEHL=()
for d in "$RETTUNG"/ota-s-*/; do
  name=$(basename "$d")
  if [ ${#NUR[@]} -gt 0 ] && [[ ! " ${NUR[*]} " =~ " $name " ]]; then continue; fi
  kennung=${name#ota-s-}
  echo; echo "══ $name"
  bild=$(awk -v n="$name" '$1==n {print $NF}' "$BILDER" | head -1)
  if [ -z "$bild" ]; then echo "  ✗ altes Image unbekannt (nicht in $BILDER)"; FEHL+=("$name: Image unbekannt"); continue; fi
  z=$(aktion zeigen "$kennung")
  echo "  OTA: ${z#OK }   altes Image: $bild"
  case "$z" in OK*) ;; *) FEHL+=("$name: $z"); continue ;; esac
  if docker inspect "$name" >/dev/null 2>&1; then
    echo "  · Container gibt es schon — übersprungen"; UEBER+=("$name"); continue
  fi
  case "$z" in "OK angehalten "*) ;; *) echo "  ✗ nicht angehalten — übersprungen"; FEHL+=("$name: ${z#OK }"); continue ;; esac
  if [ "$PROBE" = 1 ]; then
    echo "  (Probe) würde starten, anhalten und $(du -sh "$d" | cut -f1) zurückspielen"; continue
  fi

  s=$(aktion starten "$kennung"); echo "  starten:  $s"
  if ! docker inspect "$name" >/dev/null 2>&1; then
    FEHL+=("$name: Start gescheitert — $s"); continue
  fi
  a=$(aktion anhalten "$kennung"); echo "  anhalten: $a"
  for _ in $(seq 1 30); do
    [ "$(docker inspect -f '{{.State.Status}}' "$name" 2>/dev/null)" = exited ] && break; sleep 2
  done
  if [ "$(docker inspect -f '{{.State.Status}}' "$name")" != exited ]; then
    FEHL+=("$name: ließ sich nicht anhalten — $a"); continue
  fi
  if scripts/platz-zurueckspielen.sh "$name" "$d" --bild "$bild" --ja 2>&1 | sed 's/^/  /'; then
    OK+=("$name")
  else
    FEHL+=("$name: Zurückspielen abgebrochen (oben steht warum); Arbeitsplatz ist frisch und angehalten")
  fi
done

echo; echo "─────────────────────────────────────"
echo "zurückgespielt: ${#OK[@]}   übersprungen: ${#UEBER[@]}   Probleme: ${#FEHL[@]}"
for x in "${UEBER[@]}"; do echo "  · $x (Container gab es schon)"; done
for x in "${FEHL[@]}"; do echo "  ✗ $x"; done
[ ${#FEHL[@]} -eq 0 ]
