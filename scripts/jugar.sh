#!/bin/bash
# =============================================================================
# jugar.sh — menú para correr partidos con monitor, sin escribir comandos.
#
#   bash scripts/jugar.sh
#
# Usa lo mismo que scripts/log_collect/collect_logs.sh: rcssserver del PATH,
# nuestro equipo en build/bin y los rivales en ~/rc/teams/base_teams.
# =============================================================================
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
OURBIN="$REPO/build/bin"
BT="${BT:-$HOME/rc/teams/base_teams}"
SRV="${RCSS_SERVER:-$(command -v rcssserver 2>/dev/null)}"
MON="$(command -v rcssmonitor 2>/dev/null)"
LOGPLAYER="$(command -v rcsslogplayer 2>/dev/null)"
LOGDIR="${LOGDIR:-$HOME/rc/logs/partidos}"
TMP="/tmp/robotech_jugar"
DOCKER="${DOCKER:-sudo docker}"
DOCKER_Q="${DOCKER/sudo /sudo -n }"   # sin pedir contraseña (estado/limpieza)
IMAGE="${IMAGE:-ubuntu:22.04}"
OURNAME="RoboTech"
mkdir -p "$LOGDIR" "$TMP"

# ---- opciones (se cambian en el inciso i) ----------------------------------
HALF=300          # medio tiempo en ciclos/10 (300 = partido completo de 6000)
SYNCH=false       # false = tiempo real (para ver); true = rápido
LADO=izq          # de qué lado juega RoboTech

# name | runtime | dir | launcher | argstyle   (misma tabla que collect_logs.sh)
OPPONENTS=(
  "HELIOS-base|native|$BT/helios-base-support-v18/src|./start.sh|hp"
  "SRBIAU2D|native|$BT/SRBIAU2D|./start.sh|hp"
  "HELIOS2025|docker|$BT/HELIOS2025|./start.sh|none"
  "RoboCIn|docker|$BT/RoboCIn|./startAll|none"
  "TitasdaRobotica|docker|$BT/TitasdaRobotica|./start.sh|hp"
  "YuShan2025|docker|$BT/YuShan2025|./start.sh|hp"
  "FRA-UNIted|docker|$BT/FRA-UNIted|./startlocal.sh|none"
)

if [ -t 1 ]; then
  R=$'\e[31m'; G=$'\e[32m'; Y=$'\e[33m'; B=$'\e[34m'; C=$'\e[36m'; W=$'\e[1m'; N=$'\e[0m'
else
  R=; G=; Y=; B=; C=; W=; N=
fi

pausa() { echo; read -r -p "${C}Enter para volver al menú...${N}" _; }
ok()    { echo "${G}✔ $*${N}"; }
err()   { echo "${R}✘ $*${N}"; }
info()  { echo "${B}» $*${N}"; }

# ---- estado ----------------------------------------------------------------
corriendo() { pgrep -f "$1" >/dev/null 2>&1; }

estado() {
  local s m t r
  s=$(corriendo "rcssserver" && echo "${G}encendido${N}" || echo "${Y}apagado${N}")
  m=$(corriendo "rcssmonitor" && echo "${G}abierto${N}" || echo "${Y}cerrado${N}")
  t=$(pgrep -fc "$OURBIN/sample_player" 2>/dev/null); t=${t:-0}
  r=$($DOCKER_Q ps -q -f name=rt_opp 2>/dev/null | grep -q . && echo "${G}docker activo${N}" || echo "-")
  echo "  Servidor: $s   Monitor: $m   Jugadores RoboTech: ${W}$t${N}   Rival docker: $r"
  echo "  Opciones: medio tiempo=${W}$HALF${N}  modo=${W}$([ "$SYNCH" = true ] && echo rápido || echo 'tiempo real')${N}  lado RoboTech=${W}$LADO${N}"
}

check_basico() {
  [ -n "$SRV" ] && [ -x "$SRV" ] || { err "No encuentro rcssserver. Exporta RCSS_SERVER=/ruta/rcssserver"; return 1; }
  [ -x "$OURBIN/start.sh" ] || { err "Falta $OURBIN/start.sh: compila primero (inciso h)."; return 1; }
  return 0
}

# ---- piezas ----------------------------------------------------------------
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

detener_todo() {
  pkill -f "$OURBIN/sample_player" 2>/dev/null
  pkill -f "$OURBIN/sample_coach" 2>/dev/null
  $DOCKER_Q rm -f rt_opp >/dev/null 2>&1
  for row in "${OPPONENTS[@]}"; do
    IFS='|' read -r name rt dir _ _ <<< "$row"
    [ "$rt" = native ] && pkill -f "$dir/" 2>/dev/null
  done
  pkill -x rcssserver 2>/dev/null; pkill -f "(^|/)rcssserver( |$)" 2>/dev/null
  [ -n "$SRV" ] && pkill -f "$SRV" 2>/dev/null
  sleep 1
}

arrancar_servidor() {
  if corriendo "rcssserver"; then
    info "Ya hay un servidor encendido; lo reinicio para el partido nuevo."
    detener_todo
  fi
  local tag; tag="$(date +%Y%m%d_%H%M%S)"
  "$SRV" server::synch_mode=$SYNCH \
      server::half_time=$HALF server::nr_normal_halfs=2 server::nr_extra_halfs=0 \
      server::penalty_shoot_outs=false \
      server::game_logging=true server::text_logging=false \
      server::game_log_dir="'$LOGDIR'" server::game_log_fixed=true \
      server::game_log_fixed_name="'$tag'" server::game_log_compression=0 \
      > "$TMP/server.out" 2>&1 &
  sleep 2
  if corriendo "rcssserver"; then
    ok "Servidor encendido (replay: $LOGDIR/$tag.rcg)"
  else
    err "El servidor no arrancó. Mira $TMP/server.out"; return 1
  fi
}

abrir_monitor() {
  [ -n "$MON" ] || { err "rcssmonitor no está instalado o no está en el PATH."; return 1; }
  if corriendo "rcssmonitor"; then info "El monitor ya está abierto."; return 0; fi
  "$MON" --server-host localhost --auto-reconnect-mode on --auto-reconnect-wait 2 \
      > "$TMP/monitor.out" 2>&1 &
  sleep 1
  ok "Monitor abierto (se reconecta solo en cada partido)."
}

lanzar_robotech() {   # $1 = nombre de equipo (default RoboTech)
  local nombre="${1:-$OURNAME}"
  ( cd "$OURBIN" && ./start.sh -h localhost -p 6000 -t "$nombre" > "$TMP/robotech_$nombre.out" 2>&1 )
  ok "RoboTech conectado como '$nombre'."
}

lanzar_rival() {   # $1 = fila de OPPONENTS
  local name rt dir launch style args=""
  IFS='|' read -r name rt dir launch style <<< "$1"
  [ -d "$dir" ] || { err "No existe $dir"; return 1; }
  if [ "$name" = HELIOS-base ] && [ ! -x "$dir/sample_player" ]; then
    err "$name no está compilado (falta $dir/sample_player)."; return 1
  fi
  [ "$style" = hp ] && args="-h localhost -p 6000"
  if [ "$rt" = native ]; then
    ( cd "$dir" && $launch $args > "$TMP/rival.out" 2>&1 )
  else
    info "$name corre en docker (te puede pedir tu contraseña de sudo)."
    $DOCKER rm -f rt_opp >/dev/null 2>&1
    $DOCKER run -d --rm --name rt_opp --network host \
        -v "$dir":/team -w /team "$IMAGE" \
        bash -c "$launch $args; sleep 900" > "$TMP/rival.out" 2>&1 \
      || { err "Docker falló. Mira $TMP/rival.out"; return 1; }
  fi
  ok "$name conectado."
}

elegir_rival() {   # imprime la fila elegida en stdout
  local i=1 letras=(a b c d e f g h)
  echo >&2
  echo "${W}  ¿Contra quién?${N}" >&2
  for row in "${OPPONENTS[@]}"; do
    IFS='|' read -r name rt dir _ _ <<< "$row"
    local nota=""
    [ "$rt" = docker ] && nota=" (docker, pide sudo)"
    [ "$name" = FRA-UNIted ] && nota=" (docker, SOLO tiempo real)"
    [ -d "$dir" ] || nota=" ${R}(no instalado)${N}"
    [ "$name" = HELIOS-base ] && [ -d "$dir" ] && [ ! -x "$dir/sample_player" ] && nota=" ${R}(sin compilar)${N}"
    echo "   ${letras[$((i-1))]}) $name$nota" >&2
    i=$((i+1))
  done
  read -r -p "  Inciso: " k
  for idx in "${!OPPONENTS[@]}"; do
    [ "$k" = "${letras[$idx]}" ] && { echo "${OPPONENTS[$idx]}"; return; }
  done
  echo ""
}

# ---- incisos ---------------------------------------------------------------
partido_vs_rival() {
  check_basico || return
  local row; row=$(elegir_rival); [ -n "$row" ] || { info "Cancelado."; return; }
  local name; name=$(echo "$row" | cut -d'|' -f1)
  if [ "$name" = FRA-UNIted ] && [ "$SYNCH" = true ]; then
    info "FRA-UNIted no aguanta modo rápido: uso tiempo real para este partido."
    SYNCH=false
  fi
  arrancar_servidor || return
  abrir_monitor
  if [ "$LADO" = izq ]; then
    lanzar_robotech; sleep 1; lanzar_rival "$row"
  else
    lanzar_rival "$row"; sleep 1; lanzar_robotech
  fi
  echo
  ok "Partido listo: el servidor arranca solo cuando están los 22 jugadores."
  echo "   Si no arranca, en el monitor usa ${W}Ctrl+K${N} (kick-off)."
}

partido_vs_nosotros() {
  check_basico || return
  arrancar_servidor || return
  abrir_monitor
  lanzar_robotech "RoboTech"; sleep 1; lanzar_robotech "RoboTech_B"
  ok "RoboTech vs RoboTech_B listo. Kick-off en el monitor con ${W}Ctrl+K${N}."
}

solo_servidor_monitor() {
  [ -n "$SRV" ] || { err "No encuentro rcssserver."; return; }
  arrancar_servidor && abrir_monitor
  info "Conecta los equipos a mano o con los incisos d / e."
}

solo_robotech() {
  check_basico || return
  corriendo "rcssserver" || { err "No hay servidor encendido (usa el inciso c)."; return; }
  lanzar_robotech
}

solo_rival() {
  corriendo "rcssserver" || { err "No hay servidor encendido (usa el inciso c)."; return; }
  local row; row=$(elegir_rival); [ -n "$row" ] || return
  lanzar_rival "$row"
}

ver_replay() {
  [ -n "$LOGPLAYER" ] || { err "rcsslogplayer no está instalado; no puedo reproducir replays."; return; }
  mapfile -t rcgs < <(ls -t "$LOGDIR"/*.rcg 2>/dev/null | head -10)
  [ ${#rcgs[@]} -gt 0 ] || { err "No hay replays en $LOGDIR"; return; }
  local letras=(a b c d e f g h i j)
  echo; echo "${W}  Últimos replays:${N}"
  for i in "${!rcgs[@]}"; do echo "   ${letras[$i]}) $(basename "${rcgs[$i]}")"; done
  read -r -p "  Inciso: " k
  for i in "${!rcgs[@]}"; do
    if [ "$k" = "${letras[$i]}" ]; then
      "$LOGPLAYER" "${rcgs[$i]}" > "$TMP/logplayer.out" 2>&1 &
      ok "Abriendo $(basename "${rcgs[$i]}")"; return
    fi
  done
}

compilar() {
  mkdir -p "$REPO/build" && cd "$REPO/build" || return
  [ -f Makefile ] || configurar_cmake || { cd "$REPO"; return; }
  make -j"$(nproc)" 2>&1 | tee "$TMP/build.log"
  local rc=${PIPESTATUS[0]}
  cd "$REPO"
  [ "$rc" -eq 0 ] && ok "Compiló bien." || err "Falló la compilación. Log: $TMP/build.log"
}

opciones() {
  echo
  echo "   a) Medio tiempo        (ahora $HALF; 300 = partido completo, 30 = prueba corta)"
  echo "   b) Modo                (ahora $([ "$SYNCH" = true ] && echo rápido || echo 'tiempo real'))"
  echo "   c) Lado de RoboTech    (ahora $LADO)"
  read -r -p "  Inciso: " k
  case "$k" in
    a) read -r -p "  Nuevo medio tiempo: " v; [[ "$v" =~ ^[0-9]+$ ]] && HALF=$v && ok "Medio tiempo = $HALF";;
    b) [ "$SYNCH" = true ] && SYNCH=false || SYNCH=true; ok "Modo = $([ "$SYNCH" = true ] && echo rápido || echo 'tiempo real')";;
    c) [ "$LADO" = izq ] && LADO=der || LADO=izq; ok "RoboTech juega del lado $LADO";;
  esac
}

# ---- menú ------------------------------------------------------------------
while true; do
  clear 2>/dev/null
  echo "${W}${B}============  RoboTech · Partidos  ============${N}"
  echo
  estado
  echo
  echo "  ${W}a)${N} Partido completo: RoboTech vs un rival  (servidor + monitor + equipos)"
  echo "  ${W}b)${N} Partido de práctica: RoboTech vs RoboTech"
  echo "  ${W}c)${N} Solo servidor + monitor"
  echo "  ${W}d)${N} Conectar solo a RoboTech"
  echo "  ${W}e)${N} Conectar solo a un rival"
  echo "  ${W}f)${N} Abrir monitor"
  echo "  ${W}g)${N} Ver un replay (.rcg)"
  echo "  ${W}h)${N} Compilar RoboTech"
  echo "  ${W}i)${N} Opciones (medio tiempo, modo, lado)"
  echo "  ${W}j)${N} ${R}Detener todo${N}"
  echo "  ${W}x)${N} Salir"
  echo
  read -r -p "Inciso: " op
  case "$op" in
    a) partido_vs_rival; pausa;;
    b) partido_vs_nosotros; pausa;;
    c) solo_servidor_monitor; pausa;;
    d) solo_robotech; pausa;;
    e) solo_rival; pausa;;
    f) abrir_monitor; pausa;;
    g) ver_replay; pausa;;
    h) compilar; pausa;;
    i) opciones; pausa;;
    j) detener_todo; pkill -x rcssmonitor 2>/dev/null; pkill -f "(^|/)rcssmonitor( |$)" 2>/dev/null; ok "Todo detenido (servidor, equipos y monitor)."; pausa;;
    x) if corriendo "rcssserver" || corriendo "$OURBIN/sample_player"; then
         read -r -p "Hay un partido corriendo. ¿Detenerlo antes de salir? (S/n) " r
         [ "$r" = n ] || { detener_todo; pkill -x rcssmonitor 2>/dev/null; pkill -f "(^|/)rcssmonitor( |$)" 2>/dev/null; }
       fi
       exit 0;;
  esac
done
