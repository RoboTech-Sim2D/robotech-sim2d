# Analizador de patrones defensivos para el Tridente MSN

`scripts/analizar_patrones_defensivos.py` es un motor táctico sin dependencias
externas. Lee el `.rcg` que `rcssserver` ya genera, incluso mientras el partido
sigue, y conserva los últimos 600 ciclos para evitar reaccionar a una sola
jugada aislada.

## Qué decide

- Detecta el carril rival menos protegido, intervalos entre centrales, línea
  alta explotable y bloque bajo compacto.
- Selecciona `equilibrado`, `ataque` o `defensa` con marcador y ciclos restantes.
- Usa histéresis: no cambia de modo antes de 120 ciclos, salvo urgencia crítica.
- Publica órdenes para Neymar (9), Messi (10), Suárez (11), Alba (4), Alves (5),
  Busquets (6), Iniesta (7) y Rakitić (8).
- Escribe `tactica_msn_live.json` de forma atómica. Un coach o puente puede
  consumir siempre un documento completo.
- Publica `build/bin/tactica_msn_live.conf`, que los jugadores recargan cada
  20 ciclos. Las decisiones vencen tras 140 ciclos: un analizador detenido no
  puede dejar al equipo atrapado en una táctica vieja.

## Partido en vivo

Primero elige `Tridente MSN` en `bash scripts/jugar.sh` (opción `k`) y arranca
el partido. El menú inicia automáticamente el analizador y muestra la ruta del
JSON. Para lanzarlo a mano:

```bash
python3 scripts/analizar_patrones_defensivos.py \
  "$HOME/rc/logs/partidos/20261202_190000.rcg" \
  --seguir --salida /tmp/tactica_msn_live.json \
  --salida-conf build/bin/tactica_msn_live.conf
```

La primera vez hay que recompilar para incluir `live_tactics.cpp`; después el
flujo es automático desde `jugar.sh`. Si se cambia la duración del partido al
lanzar el analizador manualmente, se debe pasar `--ciclos-totales`.

El archivo puede no existir todavía: `--seguir` espera su creación. Cada 50
ciclos se actualiza una decisión como esta:

```json
{
  "decision": {
    "mode": "ataque",
    "score": "0-1",
    "remaining_cycles": 720,
    "weakness": {
      "pattern": "espacio_tras_lateral_derecho_rival",
      "lane": "izquierda",
      "confidence": 0.78
    },
    "roles": {
      "9 Neymar": "recibir abierto a la izquierda y atacar al lateral en 1v1",
      "10 Messi": "venir al half-space derecho y buscar diagonal hacia Neymar",
      "11 Suarez": "fijar centrales y atacar primer palo/espalda"
    }
  }
}
```

## Flujo directo desde coach/monitor

Para no depender del replay, el script acepta JSONL. Las coordenadas deben
estar normalizadas para que RoboTech ataque hacia `+x`, o incluir
`"our_side": "r"` para que el script las rote:

```json
{"cycle":1200,"score_our":0,"score_opp":1,"remaining":4800,"ball":{"x":12,"y":-8},"opponents":[{"unum":2,"x":31,"y":-18},{"unum":3,"x":35,"y":-5},{"unum":4,"x":32,"y":8}]}
```

```bash
python3 scripts/analizar_patrones_defensivos.py frames.jsonl \
  --formato jsonl --seguir --salida /tmp/tactica_msn_live.json
```

## Política de modos

| Estado | Modo |
|---|---|
| Perdiendo por 2 o más | Ataque inmediato |
| Perdiendo por 1 y restan ≤1200 ciclos | Ataque |
| Ganando por 2 o más | Defensa |
| Ganando por 1 y restan ≤1000 ciclos | Defensa |
| Los demás casos | Equilibrado |

El modo defensivo no desmonta MSN: 9 y 10 quedan como salidas, 11 fija arriba,
el equipo repliega en 5-2-3 y solo presiona un pase rival defectuoso. El modo
de ataque tampoco libera ambos laterales a la vez; Busquets y Rakitić mantienen
la defensa de transición.

La integración mantiene dos seguros de la lógica existente: el modo ataque
solo se aplica cuando RoboTech disputa la carrera al balón, y el modo defensa
solo fuerza el bloque si el rival puede llegar o el balón aún no está asentado
en campo contrario. Sin archivo, con archivo viejo o con el analizador parado,
`strategy.cpp` vuelve automáticamente a su comportamiento anterior.

## Verificación

```bash
python3 -m unittest tests/test_analizar_patrones_defensivos.py -v
python3 -m py_compile scripts/analizar_patrones_defensivos.py
```

Antes de hacerlo actuar directamente sobre los binarios en competición, se
debe medir como las demás propuestas del repositorio: tanda A/B, goles a favor
y en contra, remates, pérdidas tras cambio de modo y falsos cambios de carril.
