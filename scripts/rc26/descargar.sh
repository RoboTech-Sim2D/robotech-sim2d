#!/bin/bash
# =============================================================================
# descargar.sh — baja binarios y logs públicos de RoboCup 2026 (liga 2D)
# Fuente: https://www.rcss.dev/rc26/rc26-logsbins (carpetas públicas de Drive)
#
#   bash scripts/rc26/descargar.sh            # base: binarios de grupos + eventos (~233 MB)
#   bash scripts/rc26/descargar.sh logs       # solo replays + eventos del torneo (~1 GB)
#   bash scripts/rc26/descargar.sh rondas     # + binarios de rondas 2-4 y final (~735 MB)
#   bash scripts/rc26/descargar.sh todo       # todo (~2 GB)
#
# Destino: ~/rc/teams/rc26/   (descargas/, bins/, eventos/, logs/)
# Reanudable: lo que ya está completo no se vuelve a bajar.
# =============================================================================
set -u
DEST="${RC26_DIR:-$HOME/rc/teams/rc26}"
DL="$DEST/descargas"
mkdir -p "$DL" "$DEST/bins" "$DEST/eventos" "$DEST/logs"

if [ -t 1 ]; then G=$'\e[32m'; R=$'\e[31m'; Y=$'\e[33m'; B=$'\e[34m'; N=$'\e[0m'; else G=; R=; Y=; B=; N=; fi

# id | nombre | bytes | tipo(bins/eventos/logs) | grupo(base/logs/rondas)
ARCHIVOS=(
  "1PX14s2qcmCujdY54DlbZrqtXFfa5Pxv4|bins_seeding_20260702-110001.tar.gz|229510413|bins|base"
  "1k33rGyicySCo5oS6JGpJjRqfmecpUPb8|rc26_day1_events.tar.gz|607335|eventos|base"
  "1707HVnjM2Mi1SmfIC2wOAhyPP0dGa0FC|rc26_day2_round2_events.tar.gz|170137|eventos|base"
  "1k7T1vbiPn2YBGXpZ9fcmRVHxYJLHehCU|rc26_day2_round3_events.tar.gz|290507|eventos|base"
  "1cXrTPklcQ912fd9uTGa185JsAUZ0Fe4f|rc26_day3_main_round4_events.tar.gz|1629201|eventos|base"
  "1L4lE3cuSVGK7Ly3XrYGhk-tlsQ9TtxZG|rc26_day4_finals_events.tar.gz|658015|eventos|base"
  "19_deXXt4Eak9frwHXk3WQJIzYh6asuYr|rc26_day1_logs.tar.gz|213036820|logs|logs"
  "1MOSNslsSBWXdNTHiDS_wHSz7BqUgiwsT|rc26_day2_round2_logs.tar.gz|105663764|logs|logs"
  "1blXEZ_XVOmDDaR2mj8gCxnMRm8WmqtX5|rc26_day2_round3_logs.tar.gz|106885256|logs|logs"
  "1zZMQ_4EF-kHZGMUyIZuxEyba_88r-HvJ|rc26_day3_main_round4_logs.tar.gz|508895583|logs|logs"
  "1IpXRyGrj9O6maZDPbe1YXu6bVWw8e-hY|rc26_day4_finals_logs.tar.gz|96038677|logs|logs"
  "1wfNCsJPB4cVMjX7Fieolved24T-eFloH|bins_round2_20260703_0957.tar.gz|172093098|bins|rondas"
  "1Q0WFm3GW186H4h1lBLo2D9JfU9ILtM3b|bins_round3_20260703_1312.tar.gz|172719825|bins|rondas"
  "1LmhFdso07vJiZ6jvg4ke-OUBaU9fNQkC|bins_round4_20260704_0937.tar.gz|220449554|bins|rondas"
  "1Ln313nfNvLs4W-V9bIeWiLBZ-P90XMpE|bins_final_20260705_0821.tar.gz|170473305|bins|rondas"
)

MODO="${1:-base}"
case "$MODO" in base|logs|rondas|todo) ;; *) echo "Uso: $0 [base|logs|rondas|todo]"; exit 1;; esac
quiero() {  # $1 = grupo del archivo
  [ "$MODO" = todo ] && return 0
  [ "$1" = base ] && return 0
  [ "$1" = "$MODO" ]
}

command -v curl >/dev/null || { echo "${R}✘ Falta curl: sudo apt install curl${N}"; exit 1; }

# espacio libre (MB)
libre=$(df -Pm "$DEST" | awk 'NR==2{print $4}')
echo "${B}» Destino: $DEST  (libre: ${libre} MB)${N}"
[ "$libre" -lt 3000 ] && echo "${Y}⚠ Menos de 3 GB libres: los logs descomprimidos ocupan varias veces su tamaño.${N}"

bajar() {   # $1 id  $2 nombre  $3 bytes
  local id="$1" nom="$2" bytes="$3" f="$DL/$2" tam
  if [ -f "$f" ] && [ "$(stat -c %s "$f")" = "$bytes" ]; then
    echo "  ${G}= ya está${N}  $nom"; return 0
  fi
  if [ "$bytes" -ge 1048576 ]; then tam="$((bytes / 1048576)) MB"; else tam="$((bytes / 1024)) KB"; fi
  echo "  ${B}↓${N} $nom ($tam)"
  curl -L --fail --retry 3 -C - -o "$f.part" \
    "https://drive.usercontent.google.com/download?id=${id}&export=download&confirm=t" \
    || { echo "  ${R}✘ falló la descarga de $nom${N}"; return 1; }
  local got; got=$(stat -c %s "$f.part")
  if [ "$got" != "$bytes" ]; then
    # Drive a veces devuelve una página HTML (cuota excedida / confirmación)
    if head -c 200 "$f.part" | grep -qi "<html"; then
      rm -f "$f.part"      # no reanudar sobre una página HTML
      echo "  ${R}✘ Drive devolvió una página en vez del archivo (cuota de descargas o aviso).${N}"
      echo "    Intenta más tarde, o con gdown:  pip3 install --user gdown && ~/.local/bin/gdown $id -O '$f'"
    else
      echo "  ${R}✘ tamaño inesperado ($got de $bytes bytes); vuelve a correr el script para reanudar.${N}"
    fi
    return 1
  fi
  mv "$f.part" "$f"
  echo "  ${G}✔${N} $nom"
}

extraer() {   # $1 nombre  $2 tipo
  local f="$DL/$1" marca="$DEST/.extraido_$1"
  [ -f "$marca" ] && return 0
  local destino="$DEST/$2"
  [ "$2" = bins ] && destino="$DEST/bins/${1%.tar.gz}"
  mkdir -p "$destino"
  echo "  ${B}⇲${N} extrayendo $1 → ${destino/#$HOME/~}"
  if tar -xzf "$f" -C "$destino"; then touch "$marca"; else echo "  ${R}✘ no se pudo extraer $1${N}"; return 1; fi
}

fallos=0
echo; echo "${B}== Descargando ($MODO) ==${N}"
for row in "${ARCHIVOS[@]}"; do
  IFS='|' read -r id nom bytes tipo grupo <<< "$row"
  quiero "$grupo" || continue
  # "logs" = solo replays y eventos (los binarios ya los tienes)
  [ "$MODO" = logs ] && [ "$tipo" = bins ] && continue
  bajar "$id" "$nom" "$bytes" || { fallos=$((fallos + 1)); continue; }
  extraer "$nom" "$tipo" || fallos=$((fallos + 1))
done

echo
if [ $fallos -eq 0 ]; then
  echo "${G}✔ Listo.${N} Siguiente paso:  python3 scripts/rc26/inventario.py --probar"
else
  echo "${Y}⚠ $fallos archivo(s) con problemas. Vuelve a correr el mismo comando para reintentar (reanuda).${N}"
fi
