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
ANALIZADOR="$REPO/scripts/analizar_patrones_defensivos.py"
TACTICA_JSON="$TMP/tactica_msn_live.json"
TACTICA_CONF="$OURBIN/tactica_msn_live.conf"
ANALIZADOR_PID="$TMP/analizador_msn.pid"
DOCKER="${DOCKER:-sudo docker}"
DOCKER_Q="${DOCKER/sudo /sudo -n }"   # sin pedir contraseña (estado/limpieza)
IMAGE="${IMAGE:-ubuntu:22.04}"
OURNAME="RoboTech"
mkdir -p "$LOGDIR" "$TMP"

# ---- opciones (se cambian en el inciso i) ----------------------------------
HALF=300          # medio tiempo en ciclos/10 (300 = partido completo de 6000)
SYNCH=false       # false = tiempo real (para ver); true = rápido
LADO=izq          # de qué lado juega RoboTech

# ---- alineaciones (inciso k) ----------------------------------------------
# Se generan con: python3 scripts/generar_alineaciones.py
ALIN_DIR="$REPO/src/formations-alineaciones"
ALIN_FILE="$HOME/.robotech_alineacion"     # recuerda la última elegida
ALIN_NOMBRES=( "oficial" "bandas" "msn" "contraataque" )
ALIN_TITULOS=( "Alineación Oficial" "Alineación de Bandas" "Tridente MSN" "Alineación de Contraataque" )
ALINEACION=$(cat "$ALIN_FILE" 2>/dev/null || echo oficial)

titulo_alineacion() {   # $1 = nombre corto
  local i extra=""
  [ "$1" = msn ] && [ -f "$ALIN_DIR/msn.params.json" ] && extra=" (entrenada)"
  for i in "${!ALIN_NOMBRES[@]}"; do
    [ "${ALIN_NOMBRES[$i]}" = "$1" ] && { echo "${ALIN_TITULOS[$i]}$extra"; return; }
  done; echo "$1"
}

flag_alineacion() {     # imprime "-f DIR" o nada si es la oficial
  [ "$1" = oficial ] && return
  echo "-f $ALIN_DIR/$1"
}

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

# Rivales de RoboCup 2026 que pasaron la prueba de arranque
# (scripts/rc26/inventario.py --probar). Formato: nombre|runtime|dir|launcher|argstyle|imagen
RC26_CONF="${RC26_DIR:-$HOME/rc/teams/rc26}/rivales_rc26.conf"
if [ -f "$RC26_CONF" ]; then
  while IFS= read -r linea; do
    [ -z "$linea" ] || [ "${linea:0:1}" = "#" ] && continue
    OPPONENTS+=( "RC26:$linea" )
  done < "$RC26_CONF"
fi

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
servidor_on() { pgrep -x rcssserver >/dev/null 2>&1; }
monitor_on()  { pgrep -x rcssmonitor >/dev/null 2>&1; }

estado() {
  local s m t r
  s=$(servidor_on && echo "${G}encendido${N}" || echo "${Y}apagado${N}")
  m=$(monitor_on && echo "${G}abierto${N}" || echo "${Y}cerrado${N}")
  t=$(pgrep -fc "$OURBIN/sample_player" 2>/dev/null); t=${t:-0}
  r=$($DOCKER_Q ps -q -f name=rt_opp 2>/dev/null | grep -q . && echo "${G}docker activo${N}" || echo "-")
  echo "  Servidor: $s   Monitor: $m   Jugadores RoboTech: ${W}$t${N}   Rival docker: $r"
  echo "  Opciones: medio tiempo=${W}$HALF${N}  modo=${W}$([ "$SYNCH" = true ] && echo rápido || echo 'tiempo real')${N}  lado RoboTech=${W}$LADO${N}"
  echo "  Alineación RoboTech: ${W}$(titulo_alineacion "$ALINEACION")${N}"
}

check_basico() {
  [ -n "$SRV" ] && [ -x "$SRV" ] || { err "No encuentro rcssserver. Exporta RCSS_SERVER=/ruta/rcssserver"; return 1; }
  [ -x "$OURBIN/start.sh" ] || { err "Falta $OURBIN/start.sh: compila primero (inciso h)."; return 1; }
  local b
  for b in sample_player sample_coach; do
    [ -x "$OURBIN/$b" ] || { err "Falta $OURBIN/$b: RoboTech no está compilado o la compilación falló (inciso h)."; return 1; }
  done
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
  if [ -f "$ANALIZADOR_PID" ]; then
    local analizador_pid
    analizador_pid=$(cat "$ANALIZADOR_PID")
    if ps -p "$analizador_pid" -o args= 2>/dev/null | grep -q "analizar_patrones_defensivos.py"; then
      kill "$analizador_pid" 2>/dev/null
    fi
    rm -f "$ANALIZADOR_PID"
  fi
  if [ -f "$TMP/rival.pgid" ]; then
    kill -- -"$(cat "$TMP/rival.pgid")" 2>/dev/null; rm -f "$TMP/rival.pgid"
  fi
  pkill -f "$OURBIN/sample_player" 2>/dev/null
  pkill -f "$OURBIN/sample_coach" 2>/dev/null
  $DOCKER_Q rm -f rt_opp >/dev/null 2>&1
  for row in "${OPPONENTS[@]}"; do
    IFS='|' read -r name rt dir _ _ <<< "$row"
    [ "$rt" = native ] && pkill -f "$dir/" 2>/dev/null
  done
  pkill -x rcssserver 2>/dev/null
  [ -n "$SRV" ] && pkill -f "$SRV" 2>/dev/null
  sleep 1
}

arrancar_servidor() {
  if servidor_on; then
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
  if servidor_on; then
    ok "Servidor encendido (replay: $LOGDIR/$tag.rcg)"
    rm -f "$TACTICA_CONF"
    if [ "$ALINEACION" = msn ] && command -v python3 >/dev/null 2>&1; then
      python3 "$ANALIZADOR" "$LOGDIR/$tag.rcg" --seguir \
        --salida "$TACTICA_JSON" --salida-conf "$TACTICA_CONF" \
        --ciclos-totales "$((HALF * 20))" \
        > "$TMP/analizador_msn.out" 2>&1 &
      echo $! > "$ANALIZADOR_PID"
      info "Analizador MSN activo (decisión: $TACTICA_JSON)"
    fi
  else
    err "El servidor no arrancó. Mira $TMP/server.out"; return 1
  fi
}

abrir_monitor() {
  [ -n "$MON" ] || { err "rcssmonitor no está instalado o no está en el PATH."; return 1; }
  if monitor_on; then info "El monitor ya está abierto."; return 0; fi
  "$MON" --server-host localhost --auto-reconnect-mode on --auto-reconnect-wait 2 \
      > "$TMP/monitor.out" 2>&1 &
  sleep 1
  ok "Monitor abierto (se reconecta solo en cada partido)."
}

lanzar_robotech() {   # $1 = nombre de equipo   $2 = alineación (default: la elegida)
  local nombre="${1:-$OURNAME}"
  local alin="${2:-$ALINEACION}"
  if [ "$alin" != oficial ] && [ ! -d "$ALIN_DIR/$alin" ]; then
    err "No existe $ALIN_DIR/$alin. Genera las alineaciones: python3 scripts/generar_alineaciones.py"
    return 1
  fi
  local antes despues
  antes=$(pgrep -fc "$OURBIN/sample_player" 2>/dev/null); antes=${antes:-0}
  # start.sh con ruta absoluta: así cada proceso lleva "$OURBIN/sample_player"
  # en su línea de comandos y estado()/detener_todo() lo encuentran
  # shellcheck disable=SC2046
  ( cd "$OURBIN" && "$OURBIN/start.sh" -h localhost -p 6000 -t "$nombre" $(flag_alineacion "$alin") > "$TMP/robotech_$nombre.out" 2>&1 )
  sleep 1
  despues=$(pgrep -fc "$OURBIN/sample_player" 2>/dev/null); despues=${despues:-0}
  if [ $((despues - antes)) -lt 11 ]; then
    err "Solo arrancaron $((despues - antes)) de 11 jugadores de '$nombre'. Mira $TMP/robotech_$nombre.out"
    return 1
  fi
  ok "RoboTech conectado como '$nombre' con ${W}$(titulo_alineacion "$alin")${N}."
}

elegir_alineacion() {
  local letras=(a b c d) i
  echo
  echo "${W}  Alineación de RoboTech${N}  (ahora: $(titulo_alineacion "$ALINEACION"))"
  echo "   a) Alineación Oficial          — la de siempre (formations-dt)"
  echo "   b) Alineación de Bandas        — extremos abiertos y altos, laterales de carrileros"
  echo "   c) Tridente MSN                — Messi por dentro, Suárez de 9, Neymar abierto, Alves arriba"
  echo "   d) Alineación de Contraataque  — bloque bajo y compacto, 3 salidas rápidas arriba"
  read -r -p "  Inciso: " k
  for i in "${!letras[@]}"; do
    if [ "$k" = "${letras[$i]}" ]; then
      ALINEACION="${ALIN_NOMBRES[$i]}"
      echo "$ALINEACION" > "$ALIN_FILE"
      ok "Alineación elegida: $(titulo_alineacion "$ALINEACION"). Se aplica en el próximo partido."
      if [ "$ALINEACION" != oficial ] && [ ! -d "$ALIN_DIR/$ALINEACION" ]; then
        info "Aún no está generada; la genero ahora."
        python3 "$REPO/scripts/generar_alineaciones.py"
      fi
      return
    fi
  done
  info "Sin cambios."
}

lanzar_rival() {   # $1 = fila de OPPONENTS
  local name rt dir launch style img args="" cmd
  IFS='|' read -r name rt dir launch style img <<< "$1"
  img="${img:-$IMAGE}"
  [ -d "$dir" ] || { err "No existe $dir"; return 1; }
  # comando que arranca al equipo completo dentro de su carpeta
  if [ "$style" = ss2d ]; then
    # formato oficial del torneo (SS2DTR): ./start IP RUTA NUM, un jugador por llamada; 12 = coach
    cmd='for n in $(seq 1 12); do bash ./start 127.0.0.1 . $n & if [ $n = 1 ]; then sleep 2; else sleep 0.3; fi; done; wait'
  else
    [ "$style" = hp ] && args="-h localhost -p 6000"
    cmd="bash $launch $args"
  fi
  if [ "$name" = HELIOS-base ] && [ ! -x "$dir/sample_player" ]; then
    err "$name no está compilado (falta $dir/sample_player)."; return 1
  fi
  if [ "$rt" = native ]; then
    # en su propia sesión: así "Detener todo" lo apaga aunque sus procesos
    # no lleven la ruta del equipo en la línea de comandos
    # setsid -f: se separa de inmediato; el propio bash anota su PID (= su grupo)
    ( cd "$dir" && setsid -f bash -c 'echo $$ > "$1"; eval "$2"' _ "$TMP/rival.pgid" "$cmd" \
        > "$TMP/rival.out" 2>&1 < /dev/null )
  else
    info "$name corre en docker (te puede pedir tu contraseña de sudo)."
    $DOCKER rm -f rt_opp >/dev/null 2>&1
    $DOCKER run -d --rm --name rt_opp --network host \
        -v "$dir":/team -w /team "$img" \
        bash -c "$cmd; sleep 900" > "$TMP/rival.out" 2>&1 \
      || { err "Docker falló. Mira $TMP/rival.out"; return 1; }
  fi
  ok "${name#RC26:} conectado."
}

elegir_rival() {   # imprime la fila elegida en stdout
  local letras=( {a..z} {A..Z} ) vis=() ocultos=0 i row name rt dir nota filtro=""
  local total=0
  for row in "${OPPONENTS[@]}"; do
    IFS='|' read -r name rt dir _ <<< "$row"
    [ -d "$dir" ] && total=$((total + 1))
  done
  echo >&2
  if [ $total -gt ${#letras[@]} ]; then
    echo "${W}  Hay $total rivales instalados.${N} Escribe parte del nombre o del año" >&2
    echo "  (ej.: helios, cyrus, 2021, yushan). Enter = los primeros ${#letras[@]}." >&2
    read -r -p "  Buscar: " filtro
  fi
  for row in "${OPPONENTS[@]}"; do
    IFS='|' read -r name rt dir _ <<< "$row"
    if [ ! -d "$dir" ]; then ocultos=$((ocultos + 1)); continue; fi
    if [ -n "$filtro" ] && ! printf '%s' "${name#RC26:}" | grep -qi -- "$filtro"; then continue; fi
    vis+=( "$row" )
  done
  [ -n "$filtro" ] && [ ${#vis[@]} -eq 0 ] && { echo "  ${R}Ningún rival coincide con '$filtro'.${N}" >&2; echo ""; return; }
  [ ${#vis[@]} -gt ${#letras[@]} ] && echo "  ${C}(se muestran ${#letras[@]} de ${#vis[@]}; afina la búsqueda para ver otros)${N}" >&2
  echo "${W}  ¿Contra quién?${N}" >&2
  [ ${#vis[@]} -gt 0 ] || { err "No tienes ningún rival instalado." >&2; echo ""; return; }
  for i in "${!vis[@]}"; do
    [ "$i" -ge ${#letras[@]} ] && break
    IFS='|' read -r name rt dir _ <<< "${vis[$i]}"
    nota=""
    [ "$rt" = docker ] && nota=" (docker)"
    [ "$name" = FRA-UNIted ] && nota=" (docker, SOLO tiempo real)"
    [ "$name" = HELIOS-base ] && [ ! -x "$dir/sample_player" ] && nota=" ${R}(sin compilar)${N}"
    echo "   ${letras[$i]}) ${name#RC26:}$nota$( [ "${name#RC26:}" != "$name" ] && echo "  ${C}[RoboCup]${N}")" >&2
  done
  [ $ocultos -gt 0 ] && [ -z "$filtro" ] && echo "   ${C}($ocultos rivales de la tabla no están instalados y no se muestran)${N}" >&2
  read -r -p "  Inciso: " k
  for i in "${!vis[@]}"; do
    [ "$k" = "${letras[$i]}" ] && { echo "${vis[$i]}"; return; }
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
    # si RoboTech no arranca no lanzo al rival: se quedaría con nuestro lado
    lanzar_robotech || return; sleep 1; lanzar_rival "$row" || return
  else
    lanzar_rival "$row" || return; sleep 1; lanzar_robotech || return
  fi
  echo
  ok "Partido listo: el servidor arranca solo cuando están los 22 jugadores."
  echo "   Si no arranca, en el monitor usa ${W}Ctrl+K${N} (kick-off)."
}

ALIN_B_FILE="$HOME/.robotech_alineacion_b"   # recuerda la última del rival en práctica

# Una línea del submenú con la columna alineada (cuenta caracteres, no bytes).
opcion_alin() {   # $1 letra  $2 nombre  $3 descripción
  local pad=$(( 28 - ${#2} )); [ $pad -lt 1 ] && pad=1
  printf "   %s) %s%*s— %s\n" "$1" "$2" "$pad" "" "$3"
}

# Pregunta una de las 4 alineaciones; Enter = $2. Imprime el nombre corto.
pedir_alineacion() {   # $1 = encabezado   $2 = valor por defecto
  local letras=(a b c d) i k
  {
    echo
    echo "${W}  $1${N}  (Enter = $(titulo_alineacion "$2"))"
    opcion_alin a "Alineación Oficial" "la de siempre"
    opcion_alin b "Alineación de Bandas" "extremos abiertos, laterales carrileros"
    opcion_alin c "$(titulo_alineacion msn)" "Messi por dentro, Suárez de 9, Neymar abierto"
    opcion_alin d "Alineación de Contraataque" "bloque bajo, 3 salidas rápidas"
  } >&2
  read -r -p "  Inciso: " k
  for i in "${!letras[@]}"; do
    [ "$k" = "${letras[$i]}" ] && { echo "${ALIN_NOMBRES[$i]}"; return; }
  done
  echo "$2"
}

partido_vs_nosotros() {
  check_basico || return
  local def_b alin_b
  def_b=$(cat "$ALIN_B_FILE" 2>/dev/null || echo oficial)
  echo
  echo "  RoboTech juega con: ${W}$(titulo_alineacion "$ALINEACION")${N}  (se cambia con el inciso k)"
  alin_b=$(pedir_alineacion "¿Contra qué alineación quieres enfrentarte? (RoboTech_B)" "$def_b")
  echo "$alin_b" > "$ALIN_B_FILE"
  if [ "$alin_b" != oficial ] && [ ! -d "$ALIN_DIR/$alin_b" ]; then
    info "Esa alineación aún no está generada; la genero ahora."
    python3 "$REPO/scripts/generar_alineaciones.py" || return
  fi
  [ "$alin_b" = "$ALINEACION" ] && info "Ojo: los dos equipos juegan con la misma alineación (espejo)."
  arrancar_servidor || return
  abrir_monitor
  lanzar_robotech "RoboTech" || return; sleep 1; lanzar_robotech "RoboTech_B" "$alin_b" || return
  ok "RoboTech ($(titulo_alineacion "$ALINEACION")) vs RoboTech_B ($(titulo_alineacion "$alin_b"))."
  echo "   Kick-off en el monitor con ${W}Ctrl+K${N}."
}

solo_servidor_monitor() {
  [ -n "$SRV" ] || { err "No encuentro rcssserver."; return; }
  arrancar_servidor && abrir_monitor
  info "Conecta los equipos a mano o con los incisos d / e."
}

solo_robotech() {
  check_basico || return
  servidor_on || { err "No hay servidor encendido (usa el inciso c)."; return; }
  lanzar_robotech
}

solo_rival() {
  servidor_on || { err "No hay servidor encendido (usa el inciso c)."; return; }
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

entrenar() {
  local ENT="$REPO/scripts/entrenar_alineacion.py"
  [ -f "$ENT" ] || { err "Falta $ENT"; return; }
  echo
  echo "${W}  Entrenar el Tridente MSN${N}  (ahora: $(titulo_alineacion msn))"
  echo "   ${W}Contra HELIOS-base${N}"
  echo "   a) Rápido    — partidos cortos, ~30-45 min"
  echo "   b) Completo  — partidos completos, ~1-2 h (ideal de noche)"
  echo "   ${W}Contra RoboTech mismo (eliges la alineación rival; Enter = Oficial)${N}"
  echo "   c) Rápido    — partidos cortos, ~30-45 min"
  echo "   d) Completo  — partidos completos, ~1-2 h"
  echo "   ${W}Otros${N}"
  echo "   e) Ver el resultado del último entrenamiento"
  echo "   f) Restablecer el MSN de fábrica (deshacer lo entrenado)"
  read -r -p "  Inciso: " k
  local args=() contra
  case "$k" in
    a) args=(--rapido) ;;
    b) args=() ;;
    c|d)
      contra=$(pedir_alineacion "¿Contra qué alineación entrena el Tridente MSN? (RoboTech_B)" oficial)
      [ "$contra" = msn ] && info "Ojo: MSN contra MSN es un espejo; sirve poco para entrenar."
      args=(--contra "$contra"); [ "$k" = c ] && args+=(--rapido)
      ;;
    e)
      local ult; ult=$(ls -dt "$HOME"/rc/logs/entrenamiento/msn_*/ 2>/dev/null | head -1)
      if [ -n "$ult" ] && [ -f "$ult/resumen.txt" ]; then cat "$ult/resumen.txt"
      else err "Todavía no hay entrenamientos terminados."; fi
      return ;;
    f) python3 "$ENT" --restablecer; return ;;
    *) info "Cancelado."; return ;;
  esac
  if servidor_on; then
    info "Hay un partido corriendo; lo apago para entrenar."
    detener_todo; pkill -x rcssmonitor 2>/dev/null
  fi
  check_basico || return
  info "Ctrl+C detiene el entrenamiento. Puedes abrir el monitor (f) en otra terminal para mirar."
  python3 "$ENT" "${args[@]}"
}

# ---- menú ------------------------------------------------------------------
while true; do
  clear 2>/dev/null
  echo "${W}${B}============  RoboTech · Partidos  ============${N}"
  echo
  estado
  echo
  echo "  ${W}a)${N} Partido completo: RoboTech vs un rival  (servidor + monitor + equipos)"
  echo "  ${W}b)${N} Partido de práctica: RoboTech vs RoboTech (eliges la alineación rival)"
  echo "  ${W}c)${N} Solo servidor + monitor"
  echo "  ${W}d)${N} Conectar solo a RoboTech"
  echo "  ${W}e)${N} Conectar solo a un rival"
  echo "  ${W}f)${N} Abrir monitor"
  echo "  ${W}g)${N} Ver un replay (.rcg)"
  echo "  ${W}h)${N} Compilar RoboTech"
  echo "  ${W}i)${N} Opciones (medio tiempo, modo, lado)"
  echo "  ${W}k)${N} Elegir alineación (Oficial / Bandas / Tridente MSN / Contraataque)"
  echo "  ${W}l)${N} Entrenar Tridente MSN (contra HELIOS-base o contra RoboTech mismo)"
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
    k) elegir_alineacion; pausa;;
    l) entrenar; pausa;;
    j) detener_todo; pkill -x rcssmonitor 2>/dev/null; ok "Todo detenido (servidor, equipos y monitor)."; pausa;;
    x) if servidor_on || corriendo "$OURBIN/sample_player"; then
         read -r -p "Hay un partido corriendo. ¿Detenerlo antes de salir? (S/n) " r
         [ "$r" = n ] || { detener_todo; pkill -x rcssmonitor 2>/dev/null; }
       fi
       exit 0;;
  esac
done
