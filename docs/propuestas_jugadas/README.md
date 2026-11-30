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

- Los 7 aplican **independientes** sobre HEAD, en cualquier orden y combinación.
- **Forma fácil:** `bash scripts/propuestas.sh` abre un menú para aplicar, revertir, compilar, correr la tanda y anotar el resultado en `bitacora_tandas.md`.
- **Ojo con Windows:** la copia en `C:\ForkRobotech_Juan` tiene los 443 archivos convertidos a CRLF
  (`git status` los marca todos como modificados, pero `git diff --ignore-cr-at-eol` sale vacío).
  No hagas commit desde Windows así; aplica los parches en la copia de Linux o corre
  `git config core.autocrlf input` antes.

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
