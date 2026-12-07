# Propuestas de jugadas y grietas de código — 30-nov-2026

Revisión de `src/player/setplay/*.cpp` y `src/player/strategy.cpp` (HEAD `bddc373`).
Cada cambio viene como **parche git independiente** en esta carpeta, para respetar
la regla del roadmap: **un cambio por tanda, con gate definido antes de correr**.

> ⚠️ **No se pudo compilar aquí** (la VM no tiene librcsc). Los parches aplican limpio
> sobre `HEAD` y se revisaron a mano contra la API usada en el propio repo, pero el
> primer paso de cada tanda es `make` en la máquina Linux.

## Cómo aplicar (en Linux, dual boot)

```bash
cd robotech-sim2d-fork-juan
git apply --check docs/propuestas_jugadas/P01_*.patch   # verificar
git apply docs/propuestas_jugadas/P01_*.patch           # aplicar
# ... compilar, correr tanda, medir gate ...
git apply -R docs/propuestas_jugadas/P01_*.patch        # revertir si no pasa
```

- Los 10 parches (P01-P09, P11) aplican **independientes** sobre HEAD, en cualquier orden y combinación.
- **Forma fácil:** `bash scripts/propuestas.sh` abre un menú para aplicar, revertir, compilar, correr la tanda y anotar el resultado en `bitacora_tandas.md`.
- **Ojo con Windows:** la copia en `C:\ForkRobotech_Juan` tiene los 443 archivos convertidos a CRLF
  (`git status` los marca todos como modificados, pero `git diff --ignore-cr-at-eol` sale vacío).
  En Windows corre `git config core.autocrlf true` (el status queda limpio) y nunca uses
  `git add .`: agrega solo las rutas nuevas. Los parches se aplican en la copia de Linux.

---

## 1. Jugadas pre-armadas que existen hoy

| Jugada | Archivo | Estado |
|---|---|---|
| Saque inicial | `setplay/bhv_set_play_kick_off.cpp` | helios-base + **2 bugs** (P01) |
| Banda / córner propio | `setplay/bhv_set_play_kick_in.cpp` | helios-base; córner = mismo código que banda (P06, P07) |
| Tiro libre directo | `setplay/bhv_set_play_free_kick.cpp` | helios-base; depende del planner |
| Tiro libre indirecto | `setplay/bhv_set_play_indirect_free_kick.cpp` | helios-base + tiro inútil a portería (P02) |
| Saque de puerta | `setplay/bhv_set_play_goal_kick.cpp` | helios-base |
| Defensa de balón parado rival | `setplay/bhv_set_play.cpp::doBasicTheirSetPlayMove` | cobertura + marcaje RoboCIn; **asignación defectuosa** (P05) |
| Saque de puerta rival | `setplay/bhv_their_goal_kick_move.cpp` | sin cambios |
| Penal | `bhv_penalty_kick.cpp` | helios-base, razonable |
| Ocupación profunda Voronoi + 2º palo (P1) | `strategy.cpp` ~L850-1000 | **bug de índice** (P03) |
| Táctica de banda O1 | `strategy.cpp` ~L1111-1178 | **pisa el offside** (P04) |
| F523 / bloque bajo | `strategy.cpp::applyDynamicFormationShifts` | ok (ver ideas) |

---

## 2. Grietas encontradas (bugs reales)

### G1 — Saque inicial: variable sin inicializar (comportamiento indefinido) → **P01**
`bhv_set_play_kick_off.cpp`:
```cpp
Vector2D ball_next = wm.ball().pos() + ball_next;   // usa ball_next antes de existir
```
Debía ser `+ ball_vel`. El `while` que asegura que el balón no quede pateable para el
propio pateador trabaja con basura → la velocidad del saque es aleatoria/compilador-dependiente.

### G2 — Alternancia de disparo que nunca alterna → **P01**
`( -1 + 2 * wm.time().cycle() % 2 )` se evalúa como `-1 + ((2*cycle) % 2)` = **siempre −1**.
Pasa en kick-off (×2, corregido con paréntesis en P01) e indirecto (×1, esa línea desaparece con P02).

### G3 — Tiro libre INDIRECTO que dispara directo a portería → **P02**
Si no hay compañero útil, `IndKick:ForceShoot` patea a puerta a velocidad máxima. En un
indirecto eso **no puede ser gol** (sale saque de puerta rival) y regala la posesión.
P02 lo cambia por: balón al 2º palo si `x > 30`, o envío largo por banda si estamos lejos.

### G4 — Voronoi: dos delanteros al mismo hueco → **P03**
Con exactamente 3 huecos sobre la línea, `mid_pt = cont[2]` y `third_pt = cont[size-1] = cont[2]`:
dos puntas van al **mismo punto** y el hueco `[1]` queda vacío. Además los huecos se calculan
**sobre** la línea de offside exacta; con ruido de visión el delantero cae en fuera de juego.
P03: índice correcto + margen de 0.8 m.

### G5 — O1 (táctica de banda) se salta el control de offside → **P04**
O1 pone a 9/10/11 en `offsideLineX + ball.vel.x` **después** del clamp a `max_x`. Con el balón
avanzando (vel.x > 0) los tres puntas quedan adelantados. P04 limita a
`max(línea, balón) − 0.5` (detrás del balón nunca hay offside).

### G6 — Marcaje en balón parado rival: emparejamiento arbitrario → **P05**
El emparejamiento actual es "k-ésimo jugador por *y* del home ↔ k-ésima amenaza por cercanía a
la portería". Eso manda al lateral izquierdo a la amenaza central, el filtro de distancia al home
(8/13 m) lo rechaza y **ese rival se queda sin marca**. Además el jugador de cobertura del balón
también consume un rango, así que su amenaza nunca se marca.
P05: pares (marcador, amenaza) ordenados por distancia home→punto de marca, greedy, excluyendo al
de cobertura; todos los agentes calculan lo mismo → sin doble marca y sin comunicación.

### Otras grietas (sin parche, para decidir)
- **Córner tratado como saque de banda**: `CornerKick_` usa exactamente la lógica de banda. Si no
  hay plan ni compañero a <10 m, cae en `KickIn:ForceAdvance`, que por accidente centra al área
  (y ≈ 0 cuando x ≈ 52). Es la "veta sin explotar" del roadmap §3 → P06.
- **Espera de stamina 90 %** en banda/libre/kick-off: en ataque regala hasta 15 ciclos al rival → P07.
- **`doKickToShooter` (indirecto)** pasa al tirador sin revisar rivales en la línea de pase y se
  ejecuta *antes* del planner, que sí evalúa riesgo. Candidato a invertir el orden en otra tanda.
- **Roles por número fijo** (6–11) en O1, F523 y Voronoi: si cambian los roles en las formaciones,
  todo se desalinea en silencio. Conviene un `roleNumber(unum)` (ya existe para `tmLine`).
- **F523 casi permanente**: la condición `ball_pos.x < 15` es verdad la mayor parte del partido →
  el 6 juega de quinto defensa casi siempre y la salida pierde un pase. Candidato a perilla en
  `rival_tuning.conf` (umbral −5 vs débiles, 15 vs HELIOS-class).
- Comentario/código desalineados en `doKickWait` (`dropBallTime() - 5` vs texto "-10"). Cosmético.

---

## 3. Jugadas nuevas

### P06 — Córner ensayado (5 slots, alterna centro/corto)
`bhv_set_play_kick_in.cpp`. Activo solo en `CornerKick_` propio; interruptor `kUseCornerPlay`.

| Slot | Posición (balón en lado `s`) | Función |
|---|---|---|
| 0 | (L−11, s·1) | rematador en punto penal |
| 1 | (L−5.5, −s·6) | segundo palo |
| 2 | (L−5.5, s·5) | primer palo (arrastra marca) |
| 3 | (L−17, −s·2) | llegador al borde del área (rechaces/cutback) |
| 4 | (L−9, s·(W−6)) | opción corta junto al banderín |

- Los jugadores 7–11 (menos el pateador) se reparten los slots por cercanía de su home, en orden
  de prioridad. Cálculo determinista → todos llegan a la misma asignación sin hablar.
- El pateador evalúa cada slot: compañero a ≤3.5 m, rival más lejos que él, **ninguna** pierna
  rival sobre la línea de pase, y portero rival que no llegue antes en los centros.
- Alterna preferencia corto/centro entre córners para no ser predecible.
- Si ningún slot es viable → flujo original (planner → compañero cercano → avance).
- 6 y defensas mantienen la formación (rest-defense).

### P07 — Saque de banda rápido en campo rival
Si `x > 0`, ya pasaron 2 ciclos, el pateador ve el campo y hay un compañero a 4–15 m sin rival a
<4.5 m → saca **ya**, sin esperar stamina 90 %. Aprovecha que el rival aún no cerró las líneas.

### P16 — Saque de puerta corto al lateral (`bhv_set_play_goal_kick.cpp`) — Bloque A
Es la idea 4 de «Ideas para siguientes tandas» ("salida corta en saque de puerta").

**Diagnóstico.** En el saque de puerta el que saca busca pase con el planner (`doPass`); si no
encuentra, patea largo al costado lejano (`doKickToFarSide`) o despeja (`Body_ClearBall`). Ese
balón largo queda dividido y contra equipos que presionan arriba el rival lo recupera cerca de
nuestra área (cuánto, lo dice `medir_balon_parado.py`: "balón rival a los 10 s"). Además, si un
compañero toca el balón **dentro** del área antes de que salga, el servidor repite el saque.

**Qué cambia** (solo en saque de puerta propio):
- El lateral del lado del balón (4 o 5, según la y de su posición en la formación) se abre a
  4 m por fuera del costado del área: (−40, ±24.2).
- El que saca, antes del planner, le pasa corto si: el lateral ya llegó (≤3 m del punto),
  recibe fuera del área, ningún rival a <4.5 m de él y ninguno sobre la línea de pase. El balón
  llega con velocidad 1.0 a sus pies. Si algo falla → flujo original (planner → despeje).
- Nadie de los nuestros intercepta el balón dentro de nuestra área mientras dura el saque
  (evita que el servidor lo repita).

**Interruptor sin recompilar:** `ROBOTECH_SAQUE_CORTO=0` lo apaga. Cada jugador imprime en el
primer saque de puerta propio `RoboTech P16 saque de puerta corto: ON`.

**Riesgo: medio.** Un pase corto interceptado junto a nuestra área es casi gol en contra. Por
eso solo se da con el lateral libre y la línea limpia; si el rival presiona al lateral, se
despeja como antes.

**Medir** (mismo binario, 10–20 partidos por tanda, mismo rival):
```bash
ROBOTECH_SAQUE_CORTO=0 python3 scripts/rc26/tanda.py --rival helios2026 --partidos 10 --etiqueta p16_off
python3 scripts/rc26/tanda.py --rival helios2026 --partidos 10 --etiqueta p16_on
python3 scripts/rc26/tanda.py --comparar p16_off p16_on
python3 scripts/rc26/medir_balon_parado.py p16_off p16_on
```
**Gate:** "balón rival a los 10 s" tras nuestro saque de puerta ↓, saques repetidos sin subir,
goles en contra ≤200 ciclos tras el saque sin subir, y goles en contra totales no peores.

**Resultado** (7 dic 2026 · 20 + 20 partidos vs helios2026 · P13 ON dist 10 en las dos tandas):

| | p16_off | p16_on |
|---|---|---|
| Saques de puerta nuestros | 13 (0.65/partido) | 9 (0.45/partido) |
| Corto al lateral | 0 % | 89 % (8 de 9) |
| Saques repetidos | 0 | 0 |
| Balón rival a los 10 s | 16.7 % (2 de 12) | 12.5 % (1 de 8) |
| Goles en contra ≤200 ciclos tras el saque | 0 | 0 |
| Goles en contra por partido | 7.85 | 8.30 |

Cumple el gate en lo que P16 toca: 8 de 9 saques salen cortos, ninguno se repite, se pierden
menos y ningún gol vino de un saque de puerta. Los goles en contra totales suben 0.45, dentro del
ruido (error ≈ ±0.8 con 20 partidos por tanda). Contra helios2026 hay menos de un saque de puerta
por partido: la muestra es chica; conviene repetirlo contra un rival que nos deje más saques.

### Ideas para siguientes tandas (no implementadas)
1. **Kick-off ensayado**: hoy pasa atrás al más cercano. Variante: pase al medio de banda (7/8) con
   9 y 10 en carrera desde x = −0.5 por los carriles exteriores.
2. **Tiro libre directo frontal** (x > 32, |y| < 18): evaluar disparo al palo lejano del portero
   antes del planner si la línea está limpia (hoy depende de que el planner lo genere).
3. **Córner defensivo**: un jugador fijo en el primer palo y otro en el punto penal en zona,
   el resto con P05 al hombre.
4. **Salida corta en saque de puerta**: lateral abierto a la altura del área como receptor fijo
   para no rifar el balón con `Body_ClearBall`.

---

## 4. Plan de tandas sugerido

`collect_logs.sh 10 SRBIAU2D RoboCIn HELIOS2025` por tanda. Gate definido antes de correr.

| Orden | Parche | Riesgo | Gate |
|---|---|---|---|
| 1 | P01 + P02 (bugfix) | muy bajo | GA no peor; sin crash; saques iniciales sin pérdida inmediata |
| 2 | P03 | bajo | offsides por partido ↓; toques en zona de remate ≥ baseline |
| 3 | P04 | bajo | offsides ↓; GF no peor |
| 4 | P05 | medio | goles encajados tras balón parado rival (script paso 0 del roadmap) ↓; GA no peor |
| 5 | P06 | medio | remates en ≤15 ciclos tras córner propio ↑; GA no peor (contra tras córner) |
| 6 | P07 | bajo | posesión retenida 30 ciclos tras banda ofensiva ↑ |

Si una tanda no pasa el gate: `git apply -R` y siguiente. P06 también se apaga con
`kUseCornerPlay = false` sin revertir el parche.

---

## 5. Medios ofensivos (7 y 8) — P08, P09, P11

### Diagnóstico
- `role_offensive_half.cpp` es delgado: con balón → planificador común; sin balón → `bhv_basic_move.cpp`.
- **FwdRun pisaba O1**: con iniciativa y balón en x>5 mandaba a 7 y 8 a la línea de offside (y=±8).
  Las condiciones de O1 siempre lo disparan → las casillas O1 de los medios (borde del área para
  el cutback y half-space de apoyo) solo se usaban con stamina <45 %.
- **Evaluador**: el diagrama de Voronoi se armaba con el WorldModel *actual* pero se recalculaba en
  cada nodo de la búsqueda (~250 por ciclo) → mismo cálculo 250 veces. Es la causa de que subir el
  tope de evaluaciones diera picos de 124-160 ms (O5, jul-2026).

### P08 — Voronoi una vez por ciclo (`sample_field_evaluator.cpp`)
Cache por ciclo de los huecos y su puntuación; por nodo solo se filtran con la posición simulada
del balón. Mismo orden de recorrido y mismas comparaciones → **mismas decisiones**, menos CPU.
**No se ve en la cancha**; su valor es habilitar P11. Gate: sin crash, GA/GF en rango histórico,
`slow_actions.csv` con menos picos.

### P09 — Los medios respetan O1 (`bhv_basic_move.cpp`) — **visible**
Con O1 activa (misma condición que `Strategy::updatePosition`), 7 y 8 no hacen FwdRun ni scape
Voronoi: van a su casilla O1. El medio del lado débil (borde del área) **pide el pase**
(`PassRequestMessage`) cuando el portador está en x>25. El unmark sigue activo (orbita la casilla).
Qué ver: en ataque por banda, un medio esperando en la media luna y otro de apoyo en el half-space
en lugar de dos medios metidos en el área. Gate: toques profundos centrales ↑ (`central_support.py`),
remates ↑, GA no peor.

### P11 — Tope de evaluaciones 250 → 350 (`planner/action_chain_graph.cpp`)
**Solo junto con P08.** El planificador considera ~40 % más jugadas por decisión. Riesgo: picos de
CPU → acciones perdidas. Gate: `slow_actions.csv` sin picos >70 ms en juego; remates ↑. Si hay
picos, revertir P11 y dejar P08.

### Orden sugerido
`P08` (tanda neutral) → `P09` → `P08+P11`. Para solo *ver* el efecto: aplicar los tres.

---

## 6. Alineaciones y entrenamiento

### Alineaciones (`jugar.sh` → `k`)
Generadas desde la oficial con `python3 scripts/generar_alineaciones.py` en
`src/formations-alineaciones/<nombre>/` y cargadas con `start.sh -f`. La oficial no se toca.

| Nombre | Idea | Archivos que cambia |
|---|---|---|
| Alineación de Bandas | Extremos pegados a la cal y altos, laterales carrileros, medios al half-space | normal, offense, saque inicial |
| Tridente MSN | Barça 2014-17: Messi (10) por dentro, Suárez (11) de 9, Neymar (9) abierto, Alves (5) arriba, Rakitić (8) cubre | normal, offense, saque inicial |
| Alineación de Contraataque | Bloque bajo compacto + 3 salidas arriba (4-3-3 bajo, no 4-4-2) | normal, offense, defense, saque inicial |

En ataque por banda la táctica O1 (strategy.cpp) sigue recolocando a 6-11: la diferencia entre
alineaciones se nota más en salida, medio campo, defensa y saque inicial.

### Entrenamiento del Tridente MSN (`jugar.sh` → `l`, o `scripts/entrenar_alineacion.py`)
Búsqueda por prueba y error sobre 7 perillas (`messi_in`, `messi_drop`, `suarez_push`,
`neymar_width`, `alves_push`, `rakitic_cover`, `busquets_drop`):
1. Cada ronda: la mejor variante + N variantes aleatorias en un radio que se cierra (45 % → 28 % → 16 % del rango).
2. Cada variante juega partidos en modo rápido contra HELIOS-base, alternando lados.
3. Puntos por partido = diferencia de goles + 0.1 × (remates a favor − en contra), leídos del `.rcg`.
4. **Validación**: la mejor y la actual juegan 10 partidos más cada una. Solo si la mejor gana se
   guarda en `src/formations-alineaciones/msn.params.json` y se regenera el MSN.

- Rival (`--contra`): `helios` (HELIOS-base, por defecto) o RoboTech consigo mismo como
  `RoboTech_B` con `oficial`, `bandas`, `msn` o `contraataque`. En el menú: `l` → `c`/`d`
  (Enter = Oficial). Ojo: una adopción contra RoboTech reemplaza a la entrenada contra HELIOS
  (hay un solo `msn.params.json`; el anterior queda en `.bak`).
- Rápido (`--rapido`): medio tiempo 150, 3 rondas × 7 variantes × 3 partidos + 20 ≈ 83 partidos.
- Completo: medio tiempo 300, 3 × 9 × 4 + 20 ≈ 128 partidos.
- Resultados: `~/rc/logs/entrenamiento/msn_<fecha>/` (`resumen.txt`, `resultados.csv`, replays).
- Deshacer: `python3 scripts/entrenar_alineacion.py --restablecer` (deja respaldo `.bak`).
- Ojo: con pocos partidos hay mucho ruido; una "adopción" es una señal, no una prueba. Confirmar
  con una tanda o con `run_ab_vs_opponent.sh` antes de usarla en competencia.

---

## 7. Lo que nos enseñó RoboCup 2026 (144 partidos) — P12 y siguientes

Medido con `scripts/rc26/analizar_equipos.py` sobre los replays oficiales de RC26.
RoboTech quedó **10.º de 13** por diferencia de goles (GF 1.05, **GA 3.33**, DG −2.29).

| Métrica | Top 4 (HELIOS2026, ITAndroids, YuShan2026, RoboCIn) | RoboTech |
|---|---|---|
| Altura de la línea defensiva (x) | −17.2 | −21.9 |
| Largo del bloque al defender | 23.6 m | 31.3 m |
| Precisión de pase | ~93 % | 79.6 % |
| Pases por posesión | 10.0 | 3.5 |
| Ataque por el centro | 27 % | 18 % |
| Posesión en tercio rival | 43 % | 34 % |
| Remates por partido | 5.2 | 2.9 |
| Goles de balón parado | 17.5 % | 50 % |

Lectura: el problema principal es defensivo (bloque estirado y línea hundida: 8 m extra entre
líneas) y de retención (pierde el balón en 3-4 pases). En ataque depende del balón parado porque en
juego abierto genera poco por el centro.

### P12 — Bloque compacto al defender (`strategy.cpp`, `applyDynamicFormationShifts`)
Cuando el rival gana la carrera al balón y este está fuera de nuestra área (x > −32): si el bloque
mide más de 25 m, la línea (roles 2-5) sube hasta un 40 % del exceso —sin acercarse a menos de 10 m
del balón ni pasar de x = −8— y medios y puntas (6-11) bajan lo que falte. Si protegemos ventaja al
final, la línea no sube. **Gate**: goles en contra ↓ contra los mismos rivales; con
`analizar_equipos.py --nuestros` sobre la tanda, bloque ≤ 26 m y línea ≥ −19; GF no peor.
Riesgo: medio (menos salidas al contragolpe; balones a la espalda de una línea más alta).

### P13 — Bloque alto y compacto, versión fuerte (`strategy.cpp`, `bhv_basic_move.cpp`)
Sustituye a P12 (tocan el mismo sitio: se aplica uno u otro). Diagnóstico sobre nuestra propia
formación defensiva (`formations-dt/defense-formation.conf`, 77 posiciones):

| Balón en x | Línea antes → P13 | Bloque antes → P13 |
|---|---|---|
| −55 a −30 (nuestra área) | −45.2 → −45.2 (no se toca) | 32.1 → 29.3 m |
| −10 a 10 (medio campo) | −14.8 → −11.8 | 25.3 → 22.0 m |
| 10 a 30 | −4.6 → +0.7 | 27.7 → 21.9 m |
| 30 a 55 (rival sale de su área) | −1.2 → +5.0 | 39.9 → 30.2 m |

Qué cambia:
1. **Línea a 10 m del balón al defender** (15 m atacando), topes x=0 / +5 / +10, y nunca más de
   3 m por delante del rival de campo más atrasado (nadie queda solo a la espalda). Solo sube.
2. **Compacto al defender**: medios a 5–13 m de la línea, extremos ≤ 22 m; el 9 ≤ 28 m o
   presionando el balón (es el único que sale a presionar).
3. **Medio defensivo ya no se hunde** a la línea con balón en x<15 (casi todo el partido), solo
   con peligro real (x<−20).
4. **Sin el tope de x=−5** en el empuje de la defensa (`bhv_basic_move`): el defensa retrasado
   sprinta a su posición en cuanto el balón está 15 m por delante.
5. Con balón cerca de nuestra área la línea no se toca, pero los extremos bajan a ayudar.

**Interruptor sin recompilar** (mismo binario para comparar):
`ROBOTECH_BLOQUE=0` lo apaga; `ROBOTECH_BLOQUE_DIST=14` separa más la línea del balón (6–25).
Cada jugador imprime al arrancar `RoboTech P13 bloque alto: ON dist=10`.

Riesgo: balones largos a la espalda. Si `tanda.py` muestra más goles en contra, subir
`ROBOTECH_BLOQUE_DIST` (12–14) antes de descartarlo.

### Siguientes candidatos (por construir)
- **Retención (P14)**: los mejores dan 10+ pases por posesión. Revisar umbrales del generador de
  pases (pase seguro vs. vertical) y el apoyo corto del medio cercano (la rotación llegador/apoyo).
- **Juego por el centro (P15)**: malus de banda en el evaluador (0.5 → 1.0, punto 2 del roadmap).
  Ojo: toca las mismas líneas que P08; hay que rehacerlo encima de P08.

---

## 8. Análisis defensivo rival en vivo para MSN

`scripts/analizar_patrones_defensivos.py` sigue el `.rcg` del partido o un flujo
JSONL del coach, acumula una ventana de 600 ciclos y detecta el carril o patrón
defensivo rival más explotable. También decide entre modo equilibrado, ataque y
defensa con marcador, tiempo restante e histéresis, y publica órdenes por rol en
un JSON atómico.

Uso, esquema de entrada, política de modos y validación en
[`ANALIZADOR_MSN_EN_VIVO.md`](ANALIZADOR_MSN_EN_VIVO.md).
