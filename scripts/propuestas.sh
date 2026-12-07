#!/bin/bash
# =============================================================================
# propuestas.sh — menú para probar los parches de docs/propuestas_jugadas
#
#   bash scripts/propuestas.sh
#
# Regla del roadmap: UN cambio por tanda. El menú avisa si hay más de uno.
# =============================================================================
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
PDIR="$REPO/docs/propuestas_jugadas"
BITACORA="$PDIR/bitacora_tandas.md"
cd "$REPO" || exit 1

# ---- colores ----------------------------------------------------------------
if [ -t 1 ]; then
  R=$'\e[31m'; G=$'\e[32m'; Y=$'\e[33m'; B=$'\e[34m'; C=$'\e[36m'; W=$'\e[1m'; N=$'\e[0m'
else
  R=; G=; Y=; B=; C=; W=; N=
fi

pausa() { echo; read -r -p "${C}Enter para volver al menú...${N}" _; }

mapfile -t PATCHES < <(ls "$PDIR"/P*.patch 2>/dev/null | sort)
[ ${#PATCHES[@]} -gt 0 ] || { echo "${R}No hay parches en $PDIR${N}"; exit 1; }

# estado: aplicado | disponible | conflicto
estado() {
  if git apply -R --check "$1" >/dev/null 2>&1; then echo aplicado
  elif git apply --check "$1" >/dev/null 2>&1; then echo disponible
  else echo conflicto; fi
}

descripcion() {
  case "$(basename "$1")" in
    P01*) echo "Bugfix saque inicial (variable sin inicializar + alternancia)";;
    P02*) echo "Indirecto: no disparar directo a portería";;
    P03*) echo "Voronoi: dos delanteros al mismo hueco + margen offside";;
    P04*) echo "Táctica de banda O1 sin fuera de juego";;
    P05*) echo "Marcaje en balón parado rival (asignación greedy)";;
    P06*) echo "JUGADA NUEVA: córner ensayado (5 posiciones)";;
    P07*) echo "JUGADA NUEVA: saque de banda rápido";;
    P16*) echo "DEFENSA: saque de puerta corto al lateral abierto      [A]";;
    P08*) echo "Optimización: Voronoi del evaluador 1 vez por ciclo";;
    P09*) echo "MEDIOS: 7 y 8 respetan su casilla en jugada de banda (O1)";;
    P11*) echo "Planificador ve más opciones (250→350)  [solo con P08]";;
    P12*) echo "RC26: bloque compacto al defender (suave)  [o P12 o P13]";;
    P13*) echo "RC26: BLOQUE ALTO y compacto (fuerte)      [o P12 o P13]";;
    *)    echo "";;
  esac
}

mostrar_estado() {
  echo
  echo "${W} #  Parche   Estado        Descripción${N}"
  echo " ------------------------------------------------------------------"
  local i=1 n_apl=0
  for p in "${PATCHES[@]}"; do
    local e; e=$(estado "$p")
    local col=$Y
    [ "$e" = aplicado ] && { col=$G; n_apl=$((n_apl+1)); }
    [ "$e" = conflicto ] && col=$R
    printf " %-2s %-8s %s%-12s%s  %s\n" "$i" "$(basename "$p" | cut -d_ -f1)" "$col" "$e" "$N" "$(descripcion "$p")"
    i=$((i+1))
  done
  echo
  if [ $n_apl -gt 1 ]; then
    echo "${Y}⚠  Hay $n_apl parches aplicados. Para medir uno por tanda, deja solo uno"
    echo "   (excepción aceptada: P01+P02 juntos).${N}"
  fi
}

elegir_parche() {
  mostrar_estado >&2
  read -r -p "Número del parche (Enter = cancelar): " k
  [[ "$k" =~ ^[0-9]+$ ]] && [ "$k" -ge 1 ] && [ "$k" -le ${#PATCHES[@]} ] || { echo ""; return; }
  echo "${PATCHES[$((k-1))]}"
}

aplicar() {
  local p; p=$(elegir_parche); [ -n "$p" ] || return
  case "$(estado "$p")" in
    aplicado)  echo "${Y}Ya estaba aplicado.${N}";;
    conflicto) echo "${R}No aplica limpio. ¿Editaste a mano ese archivo? Revisa con la opción 2.${N}"
               git apply --check "$p";;
    *)         git apply "$p" && echo "${G}✔ Aplicado $(basename "$p"). Siguiente paso: compilar (opción 4).${N}";;
  esac
}

revertir() {
  local p; p=$(elegir_parche); [ -n "$p" ] || return
  if [ "$(estado "$p")" = aplicado ]; then
    git apply -R "$p" && echo "${G}✔ Revertido $(basename "$p"). Recompila antes de la siguiente tanda.${N}"
  else
    echo "${Y}Ese parche no está aplicado.${N}"
  fi
}

revertir_todos() {
  read -r -p "¿Revertir TODOS los parches aplicados? (s/N) " r
  [ "$r" = s ] || return
  for (( i=${#PATCHES[@]}-1; i>=0; i-- )); do
    p=${PATCHES[$i]}
    [ "$(estado "$p")" = aplicado ] && git apply -R "$p" && echo "  revertido $(basename "$p")"
  done
  echo "${G}✔ Listo.${N}"
}

# Busca dónde está instalada librcsc (lib + headers). LIBRCSC_DIR=... para forzar.
detectar_librcsc() {
  local d
  for d in "${LIBRCSC_DIR:-}" "$HOME/rc/tools" "$HOME/.local" "$HOME/local" /usr/local /usr; do
    [ -n "$d" ] || continue
    if ls "$d"/lib/librcsc.* >/dev/null 2>&1 && [ -f "$d/include/rcsc/types.h" ]; then
      echo "$d"; return 0
    fi
  done
  return 1
}

configurar_cmake() {   # se llama dentro de build/
  local dir
  if ! dir=$(detectar_librcsc); then
    echo "${R}✘ No encuentro librcsc. Búscala con:  find ~ -name 'librcsc.so*' 2>/dev/null${N}"
    echo "${Y}  y luego abre el menú así:  LIBRCSC_DIR=/carpeta/que/contiene/lib  bash $0${N}"
    return 1
  fi
  echo "${B}» librcsc encontrada en $dir${N}"
  rm -f CMakeCache.txt
  cmake -DLIBRCSC_INSTALL_DIR="$dir" ..
}

compilar() {
  mkdir -p build && cd build || return
  if [ ! -f Makefile ]; then
    configurar_cmake || { cd "$REPO"; return; }
  fi
  echo "${B}make -j$(nproc)${N}"
  make -j"$(nproc)" 2>&1 | tee /tmp/robotech_build.log
  local rc=${PIPESTATUS[0]}
  if [ "$rc" -eq 0 ]; then
    echo "${G}✔ Compiló bien.${N}"
  else
    echo "${R}✘ Falló la compilación. Log completo: /tmp/robotech_build.log${N}"
    echo "${Y}  Si el error viene de un parche, revértelo (opción 3) y avísame con el log.${N}"
  fi
  cd "$REPO"
}

aplicados() {
  for p in "${PATCHES[@]}"; do
    [ "$(estado "$p")" = aplicado ] && printf "%s " "$(basename "$p" | cut -d_ -f1)"
  done
}

tanda() {
  local ap; ap=$(aplicados)
  echo "Parches aplicados ahora: ${W}${ap:-ninguno (baseline)}${N}"
  read -r -p "Partidos por rival [10]: " n; n=${n:-10}
  read -r -p "Rivales [SRBIAU2D RoboCIn HELIOS2025]: " riv; riv=${riv:-SRBIAU2D RoboCIn HELIOS2025}
  read -r -p "Gate de esta tanda (qué tiene que mejorar): " gate
  echo "${B}scripts/log_collect/collect_logs.sh $n $riv${N}"
  # shellcheck disable=SC2086
  scripts/log_collect/collect_logs.sh "$n" $riv
  echo
  read -r -p "¿Pasó el gate? (s/n): " ok
  read -r -p "Nota / resultado (GF, GA, etc.): " nota
  [ -f "$BITACORA" ] || printf "# Bitácora de tandas\n\n| Fecha | Parches | Rivales | N | Gate | ¿Pasó? | Nota |\n|---|---|---|---|---|---|---|\n" > "$BITACORA"
  printf "| %s | %s | %s | %s | %s | %s | %s |\n" "$(date '+%Y-%m-%d %H:%M')" "${ap:-baseline}" "$riv" "$n" "$gate" "$ok" "$nota" >> "$BITACORA"
  echo "${G}✔ Anotado en docs/propuestas_jugadas/bitacora_tandas.md${N}"
  [ "$ok" = n ] && echo "${Y}No pasó → revierte el parche (opción 3).${N}"
}

actualizar() {
  if ! git diff --quiet; then
    echo "${Y}Tienes cambios locales (¿parches aplicados?). git pull podría chocar.${N}"
    read -r -p "¿Revertirlos todos y luego actualizar? (s/N) " r
    [ "$r" = s ] || return
    revertir_todos_sin_preguntar
  fi
  git pull --ff-only origin "$(git branch --show-current)" && echo "${G}✔ Actualizado.${N}"
  mapfile -t PATCHES < <(ls "$PDIR"/P*.patch 2>/dev/null | sort)
}

revertir_todos_sin_preguntar() {
  for (( i=${#PATCHES[@]}-1; i>=0; i-- )); do
    p=${PATCHES[$i]}
    [ "$(estado "$p")" = aplicado ] && git apply -R "$p"
  done
}

ver_cambios() {
  git --no-pager diff --stat
  echo
  read -r -p "¿Ver el diff completo? (s/N) " r
  [ "$r" = s ] && git diff
}

while true; do
  clear 2>/dev/null
  echo "${W}${B}=========  RoboTech · Propuestas de jugadas  =========${N}"
  mostrar_estado
  echo "  1) Aplicar un parche          5) Correr tanda y anotar resultado"
  echo "  2) Ver qué cambió (diff)      6) Actualizar desde GitHub (git pull)"
  echo "  3) Revertir un parche         7) Revertir TODOS"
  echo "  4) Compilar                   8) Leer el README de propuestas"
  echo "  0) Salir"
  echo
  read -r -p "Opción: " op
  case "$op" in
    1) aplicar; pausa;;
    2) ver_cambios; pausa;;
    3) revertir; pausa;;
    4) compilar; pausa;;
    5) tanda; pausa;;
    6) actualizar; pausa;;
    7) revertir_todos; pausa;;
    8) ${PAGER:-less} "$PDIR/README.md";;
    0) exit 0;;
  esac
done
