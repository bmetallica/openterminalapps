#!/usr/bin/env bash
# Die beschreibbare Schicht eines Root-Arbeitsplatzes aus einer Kopie
# zurückspielen. Handbuch, Kapitel 12 („Docker hat seine Container verloren“).
#
#   sudo scripts/platz-zurueckspielen.sh <container> <kopie>
#   sudo scripts/platz-zurueckspielen.sh <container> <kopie> --bild <image>
#
# Wofür: Was jemand in seinem Root-Arbeitsplatz installiert oder geändert hat,
# liegt (außer Zuhause und Docker-Daten) in der beschreibbaren Schicht des
# Containers. Verliert Docker seine Container — etwa weil die Daten von
# containerd im laufenden Betrieb verschoben wurden —, ist diese Schicht für
# Docker weg, liegt aber oft noch auf der Platte oder in einer Kopie:
#   <containerd>/io.containerd.snapshotter.v1.overlayfs/snapshots/<n>/fs
# Dieses Verzeichnis ist die `upperdir` von overlayfs, mit Löschmarken
# (Zeichengeräte 0/0) und „opaken“ Verzeichnissen (trusted.overlay.opaque).
#
# Ablauf:
#   1. In OTA den Arbeitsplatz einmal starten. Fehlt sein Container, baut OTA
#      ihn neu auf — mit derselben Kennung, also demselben Namen ota-s-…, und
#      dem Image der Vorlage. (Der erste Versuch meldet manchmal „nicht
#      gefunden“; dann ein zweites Mal starten.)
#   2. Den Arbeitsplatz in OTA anhalten.
#   3. Dieses Skript: Es kopiert <kopie> genau an die Stelle der neuen
#      Schicht (rsync mit --delete, also danach derselbe Stand wie in der
#      Kopie). Löschmarken und Rechte bleiben erhalten.
#   4. In OTA fortsetzen.
#
# **Das Image muss dasselbe sein** wie beim alten Container: Die Schicht
# enthält nur die Unterschiede zu ihm. Mit --bild prüft das Skript, ob der
# neue Container auf dem erwarteten Image läuft, und bricht sonst ab.
#
#   --bild <image>   erwartetes Image (wie es `docker inspect` als
#                    .Config.Image zeigt); bei Abweichung Abbruch
#   --probe          nur zeigen, was geschähe (rsync -n)
#   --ja             nicht nachfragen
set -uo pipefail

C="" QUELLE="" BILD="" PROBE=0 JA=0
while [ $# -gt 0 ]; do
  case "$1" in
    --bild) BILD="${2:-}"; shift 2 ;;
    --probe) PROBE=1; shift ;;
    --ja) JA=1; shift ;;
    -h|--help) sed -n '2,37p' "$0"; exit 0 ;;
    -*) echo "Unbekannte Option: $1" >&2; exit 2 ;;
    *) if [ -z "$C" ]; then C=$1; elif [ -z "$QUELLE" ]; then QUELLE=$1
       else echo "Zu viele Angaben: $1" >&2; exit 2; fi; shift ;;
  esac
done
[ -n "$C" ] && [ -n "$QUELLE" ] || { sed -n '2,37p' "$0"; exit 2; }
[ "$(id -u)" = 0 ] || { echo "Bitte als root (sudo)." >&2; exit 1; }
command -v ctr >/dev/null || { echo "ctr fehlt (gehört zu containerd)." >&2; exit 1; }
command -v rsync >/dev/null || { echo "rsync fehlt." >&2; exit 1; }

QUELLE=${QUELLE%/}
[ -d "$QUELLE" ] || { echo "Kopie $QUELLE gibt es nicht." >&2; exit 1; }
[ -n "$(ls -A "$QUELLE")" ] || { echo "Kopie $QUELLE ist leer." >&2; exit 1; }

ID=$(docker inspect -f '{{.Id}}' "$C" 2>/dev/null) || {
  echo "Container $C gibt es nicht. Erst den Arbeitsplatz in OTA starten (baut ihn neu auf), dann anhalten." >&2
  exit 1; }
ZUSTAND=$(docker inspect -f '{{.State.Status}}' "$C")
case "$ZUSTAND" in
  exited|created) ;;
  *) echo "Container $C ist „$ZUSTAND“. Erst in OTA anhalten." >&2; exit 1 ;;
esac
IMAGE=$(docker inspect -f '{{.Config.Image}}' "$C")
if [ -n "$BILD" ] && [ "$IMAGE" != "$BILD" ]; then
  echo "Image passt nicht:" >&2
  echo "  erwartet: $BILD" >&2
  echo "  Container: $IMAGE" >&2
  echo "Die Schicht enthält nur die Unterschiede zum alten Image — auf einem anderen" >&2
  echo "fehlen Dateien oder es entstehen Mischstände. Abbruch." >&2
  exit 1
fi

# Die beschreibbare Schicht: aktiver Snapshot mit der Kennung des Containers.
# `ctr snapshots mounts` gibt nur den Mount-Befehl aus, hängt nichts ein.
MOUNT=$(ctr -n moby snapshots mounts /ota-zurueckspielen "$ID" 2>/dev/null)
OBEN=$(printf '%s\n' "$MOUNT" | grep -o 'upperdir=[^,]*' | head -1 | cut -d= -f2)
[ -n "$OBEN" ] && [ -d "$OBEN" ] || {
  echo "Die Schicht von $C ist nicht zu finden (Docker ohne containerd-Speicher?)." >&2
  printf '%s\n' "$MOUNT" >&2; exit 1; }
case "$OBEN" in
  */io.containerd.snapshotter.v1.overlayfs/snapshots/*/fs) ;;
  *) echo "Unerwarteter Ort der Schicht: $OBEN — Abbruch." >&2; exit 1 ;;
esac
# Die Kopie darf nicht selbst eine Schicht dieses containerd sein.
[ "$(realpath "$QUELLE")" != "$(realpath "$OBEN")" ] || { echo "Kopie und Ziel sind dasselbe." >&2; exit 1; }

MARKEN=$(find "$QUELLE" -type c 2>/dev/null | wc -l)
echo "Container : $C ($ZUSTAND)"
echo "Image     : $IMAGE"
echo "Kopie     : $QUELLE ($(du -sh "$QUELLE" | cut -f1), $MARKEN Löschmarken)"
echo "Ziel      : $OBEN ($(du -sh "$OBEN" | cut -f1) — wird ersetzt)"
[ -z "$BILD" ] && echo "Hinweis   : ohne --bild ist nicht geprüft, ob das Image dasselbe ist wie vorher."

R=(rsync -aHAXS --numeric-ids --delete)
if [ "$PROBE" = 1 ]; then
  echo; echo "Probe — es wird nichts geändert:"
  "${R[@]}" -n --itemize-changes "$QUELLE"/ "$OBEN"/ | head -40
  exit 0
fi
if [ "$JA" = 0 ]; then
  read -r -p "Zurückspielen? [j/N] " a
  case "$a" in j|J|ja|Ja) ;; *) echo "Abgebrochen."; exit 1 ;; esac
fi

"${R[@]}" "$QUELLE"/ "$OBEN"/ || { echo "rsync ist fehlgeschlagen. Der Container wurde nicht gestartet." >&2; exit 1; }
# Gegenprobe: danach darf es keinen Unterschied mehr geben.
REST=$("${R[@]}" -n --itemize-changes "$QUELLE"/ "$OBEN"/ | head -5)
if [ -n "$REST" ]; then
  echo "Nach dem Kopieren gibt es noch Unterschiede:" >&2; echo "$REST" >&2; exit 1
fi
echo "✓ Zurückgespielt. Jetzt den Arbeitsplatz in OTA fortsetzen."
