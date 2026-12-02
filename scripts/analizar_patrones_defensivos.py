#!/usr/bin/env python3
"""Analizador táctico en vivo para la alineación Tridente MSN.

Consume un replay ``.rcg`` mientras rcssserver lo escribe, o una secuencia
JSONL procedente de un entrenador/monitor. Mantiene una ventana móvil de la
defensa rival, detecta el espacio más repetido y publica una decisión común:

* ``equilibrado``: estructura 4-3-3 y riesgo controlado.
* ``ataque``: presión alta y más carreras del tridente.
* ``defensa``: bloque compacto y salida rápida con MSN.

El resultado se escribe de forma atómica para que un coach, panel o puente de
los jugadores pueda leerlo sin encontrar JSON incompleto.

Ejemplos::

    # Partido en vivo (el .rcg puede no existir todavía)
    python3 scripts/analizar_patrones_defensivos.py \
        ~/rc/logs/partidos/20261202_190000.rcg --seguir

    # Replay terminado
    python3 scripts/analizar_patrones_defensivos.py partido.rcg --quiet

    # Flujo del coach: un objeto por línea (coordenadas normalizadas; atacamos +x)
    python3 scripts/analizar_patrones_defensivos.py frames.jsonl --formato jsonl

Esquema JSONL mínimo::

    {"cycle": 1200, "score_our": 0, "score_opp": 1,
     "remaining": 4800, "ball": {"x": 12, "y": -8},
     "opponents": [{"unum": 2, "x": 31, "y": -18}, ...]}
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Deque, Dict, Iterator, List, Optional, Sequence, Tuple


LANES = ("izquierda", "centro", "derecha")
LANE_Y = {"izquierda": -22.0, "centro": 0.0, "derecha": 22.0}
TEAM_RE = re.compile(r"^\(team\s+\d+\s+(\S+)\s+(\S+)")
PLAYMODE_RE = re.compile(r"^\(playmode\s+\d+\s+([a-z_]+)")
SHOW_RE = re.compile(r"^\(show\s+(\d+)")
BALL_RE = re.compile(
    r"\(\(b\)\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+"
    r"([-+\d.eE]+)\s+([-+\d.eE]+)"
)
PLAYER_START_RE = re.compile(r"\(\(([lr])\s+(\d+)\)\s+")


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True)
class Opponent:
    unum: int
    pos: Point


@dataclass(frozen=True)
class Frame:
    cycle: int
    score_our: int
    score_opp: int
    remaining: int
    ball: Point
    opponents: Tuple[Opponent, ...]

    @classmethod
    def from_json(cls, raw: Dict[str, object], total_cycles: int) -> "Frame":
        ball_raw = raw.get("ball")
        opponents_raw = raw.get("opponents")
        if not isinstance(ball_raw, dict) or not isinstance(opponents_raw, list):
            raise ValueError("cada frame requiere 'ball' y la lista 'opponents'")

        cycle = int(raw["cycle"])
        side = str(raw.get("our_side", "l")).lower()
        sign = -1.0 if side == "r" and not raw.get("normalized", False) else 1.0
        ball = Point(float(ball_raw["x"]) * sign, float(ball_raw["y"]) * sign)
        opponents: List[Opponent] = []
        for item in opponents_raw:
            if not isinstance(item, dict):
                continue
            opponents.append(
                Opponent(
                    int(item["unum"]),
                    Point(float(item["x"]) * sign, float(item["y"]) * sign),
                )
            )
        return cls(
            cycle=cycle,
            score_our=int(raw.get("score_our", 0)),
            score_opp=int(raw.get("score_opp", 0)),
            remaining=max(0, int(raw.get("remaining", total_cycles - cycle))),
            ball=ball,
            opponents=tuple(opponents),
        )


@dataclass(frozen=True)
class Weakness:
    pattern: str
    lane: str
    confidence: float
    evidence: Dict[str, float]


@dataclass(frozen=True)
class TacticalDecision:
    cycle: int
    mode: str
    score: str
    remaining_cycles: int
    urgency: float
    weakness: Weakness
    team: Dict[str, object]
    roles: Dict[str, str]

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


class DefensivePatternAnalyzer:
    """Ventana móvil y decisión con histéresis para evitar parpadeos."""

    def __init__(
        self,
        window_cycles: int = 600,
        min_samples: int = 18,
        min_mode_hold: int = 120,
    ) -> None:
        self.window_cycles = window_cycles
        self.min_samples = min_samples
        self.min_mode_hold = min_mode_hold
        self.frames: Deque[Frame] = deque()
        self.mode = "equilibrado"
        self.last_mode_change = -10**9

    def ingest(self, frame: Frame) -> None:
        if self.frames and frame.cycle < self.frames[-1].cycle:
            self.frames.clear()
        self.frames.append(frame)
        oldest = frame.cycle - self.window_cycles
        while self.frames and self.frames[0].cycle < oldest:
            self.frames.popleft()

    @staticmethod
    def _back_line(frame: Frame) -> List[Opponent]:
        field_players = [op for op in frame.opponents if op.unum != 1]
        # El rival defiende su portería en +x tras normalizar el lado.
        return sorted(field_players, key=lambda op: op.pos.x, reverse=True)[:5]

    def detect_weakness(self) -> Weakness:
        lane_exposure: Dict[str, List[float]] = {lane: [] for lane in LANES}
        lane_progress: Dict[str, List[float]] = {lane: [] for lane in LANES}
        high_line: List[float] = []
        compactness: List[float] = []
        central_intervals: List[float] = []
        valid = 0
        previous: Optional[Frame] = None

        for frame in self.frames:
            defenders = self._back_line(frame)
            if len(defenders) < 3:
                previous = frame
                continue
            valid += 1
            xs = [op.pos.x for op in defenders]
            ys = sorted(op.pos.y for op in defenders)
            mean_x = sum(xs) / len(xs)
            high_line.append(clamp((32.0 - mean_x) / 18.0))
            compactness.append(clamp(1.0 - _stddev(xs) / 7.0))

            gaps = [b - a for a, b in zip(ys, ys[1:])]
            central_intervals.append(clamp(((max(gaps) if gaps else 0.0) - 8.0) / 14.0))

            for lane in LANES:
                target = Point(34.0, LANE_Y[lane])
                nearest = min(_distance(op.pos, target) for op in defenders)
                score = clamp((nearest - 4.0) / 20.0)
                # Un defensor muy retrasado en ese carril reduce el espacio real.
                lane_defenders = [
                    op for op in defenders if abs(op.pos.y - target.y) <= 10.0
                ]
                if lane_defenders:
                    deepest = max(op.pos.x for op in lane_defenders)
                    score *= 0.65 + 0.35 * clamp((43.0 - deepest) / 16.0)
                lane_exposure[lane].append(score)

            if previous and frame.cycle > previous.cycle:
                advance = frame.ball.x - previous.ball.x
                if advance >= 5.0:
                    lane = _lane_for_y((frame.ball.y + previous.ball.y) / 2.0)
                    lane_progress[lane].append(clamp(advance / 18.0))
            previous = frame

        if valid < self.min_samples:
            return Weakness(
                pattern="sin_datos_suficientes",
                lane="centro",
                confidence=clamp(valid / max(1.0, float(self.min_samples))) * 0.35,
                evidence={"samples": float(valid)},
            )

        lane_scores: Dict[str, float] = {}
        for lane in LANES:
            exposure = _mean(lane_exposure[lane])
            progress = _mean(lane_progress[lane]) if lane_progress[lane] else 0.0
            lane_scores[lane] = clamp(0.78 * exposure + 0.22 * progress)

        lane = max(LANES, key=lambda item: lane_scores[item])
        ordered = sorted(lane_scores.values(), reverse=True)
        separation = ordered[0] - ordered[1]
        behind_score = clamp(0.72 * _mean(high_line) + 0.28 * _mean(compactness))
        interval_score = clamp(
            0.70 * _mean(central_intervals) + 0.30 * lane_scores["centro"]
        )
        deep_block = clamp((1.0 - _mean(high_line)) * _mean(compactness))

        if behind_score >= 0.58 and behind_score >= lane_scores[lane] + 0.06:
            pattern = "espalda_de_linea_alta"
        elif interval_score >= 0.56 and lane_scores["centro"] >= ordered[1] - 0.05:
            pattern = "intervalo_entre_centrales"
            lane = "centro"
        elif deep_block >= 0.64:
            pattern = "bloque_bajo_cerrado"
        elif lane == "izquierda":
            pattern = "espacio_tras_lateral_derecho_rival"
        elif lane == "derecha":
            pattern = "espacio_tras_lateral_izquierdo_rival"
        else:
            pattern = "pasillo_central_sin_cobertura"

        sample_confidence = clamp(valid / max(float(self.min_samples * 2), 1.0))
        confidence = clamp(0.42 + 0.36 * sample_confidence + 0.55 * separation)
        evidence = {
            "samples": float(valid),
            "left_exposure": round(lane_scores["izquierda"], 3),
            "center_exposure": round(lane_scores["centro"], 3),
            "right_exposure": round(lane_scores["derecha"], 3),
            "high_line": round(_mean(high_line), 3),
            "central_gap": round(_mean(central_intervals), 3),
            "deep_block": round(deep_block, 3),
        }
        return Weakness(pattern, lane, round(confidence, 3), evidence)

    def decide(self) -> TacticalDecision:
        if not self.frames:
            raise RuntimeError("no hay observaciones")
        frame = self.frames[-1]
        weakness = self.detect_weakness()
        desired = _desired_mode(frame.score_our - frame.score_opp, frame.remaining)

        critical = abs(frame.score_our - frame.score_opp) >= 2 or frame.remaining <= 300
        held = frame.cycle - self.last_mode_change
        if desired != self.mode and (critical or held >= self.min_mode_hold):
            self.mode = desired
            self.last_mode_change = frame.cycle

        urgency = _urgency(frame.score_our - frame.score_opp, frame.remaining)
        team, roles = _msn_plan(self.mode, weakness, urgency)
        return TacticalDecision(
            cycle=frame.cycle,
            mode=self.mode,
            score=f"{frame.score_our}-{frame.score_opp}",
            remaining_cycles=frame.remaining,
            urgency=round(urgency, 3),
            weakness=weakness,
            team=team,
            roles=roles,
        )


class RcgStreamParser:
    """Parser tolerante de ULG/RCG para las señales que usa el analizador."""

    def __init__(self, our_team: str = "RoboTech", total_cycles: int = 6000) -> None:
        self.our_team = our_team
        self.total_cycles = total_cycles
        self.our_side: Optional[str] = None
        self.play_on = False
        self.score = {"l": 0, "r": 0}
        self.last_playmode = ""

    def feed(self, line: str) -> Optional[Frame]:
        team_match = TEAM_RE.match(line)
        if team_match:
            left, right = team_match.groups()
            if left == self.our_team:
                self.our_side = "l"
            elif right == self.our_team:
                self.our_side = "r"
            return None

        playmode_match = PLAYMODE_RE.match(line)
        if playmode_match:
            mode = playmode_match.group(1)
            self.play_on = mode == "play_on"
            if mode != self.last_playmode and mode in ("goal_l", "goal_r"):
                self.score[mode[-1]] += 1
            self.last_playmode = mode
            return None

        show_match = SHOW_RE.match(line)
        ball_match = BALL_RE.search(line)
        if not (self.play_on and self.our_side and show_match and ball_match):
            return None

        cycle = int(show_match.group(1))
        sign = 1.0 if self.our_side == "l" else -1.0
        bx = float(ball_match.group(1)) * sign
        by = float(ball_match.group(2)) * sign
        opponent_side = "r" if self.our_side == "l" else "l"
        opponents: List[Opponent] = []
        for side, unum, x, y in _parse_players(line):
            if side == opponent_side:
                opponents.append(Opponent(unum, Point(x * sign, y * sign)))

        return Frame(
            cycle=cycle,
            score_our=self.score[self.our_side],
            score_opp=self.score[opponent_side],
            remaining=max(0, self.total_cycles - cycle),
            ball=Point(bx, by),
            opponents=tuple(opponents),
        )


def _parse_players(line: str) -> List[Tuple[str, int, float, float]]:
    starts = list(PLAYER_START_RE.finditer(line))
    result: List[Tuple[str, int, float, float]] = []
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(line)
        raw_tokens = line[match.end():end].replace(")", " ").split()
        if not raw_tokens:
            continue
        coord_index = 0
        if raw_tokens[0].lower().startswith("0x"):
            coord_index = 1
        elif (
            len(raw_tokens) >= 4
            and re.fullmatch(r"-?\d+", raw_tokens[0])
            and raw_tokens[1].lower().startswith("0x")
        ):
            coord_index = 2
        if len(raw_tokens) <= coord_index + 1:
            continue
        try:
            x = float(raw_tokens[coord_index])
            y = float(raw_tokens[coord_index + 1])
        except ValueError:
            continue
        if -60.0 <= x <= 60.0 and -45.0 <= y <= 45.0:
            result.append((match.group(1), int(match.group(2)), x, y))
    return result


def _desired_mode(score_diff: int, remaining: int) -> str:
    if score_diff <= -2:
        return "ataque"
    if score_diff == -1 and remaining <= 1200:
        return "ataque"
    if score_diff >= 2:
        return "defensa"
    if score_diff == 1 and remaining <= 1000:
        return "defensa"
    return "equilibrado"


def _urgency(score_diff: int, remaining: int) -> float:
    clock = 1.0 - clamp(remaining / 1800.0)
    if score_diff < 0:
        return clamp(0.35 + 0.25 * min(2, -score_diff) + 0.45 * clock)
    if score_diff > 0:
        return clamp(0.20 + 0.16 * min(2, score_diff) + 0.35 * clock)
    return clamp(0.15 + 0.25 * clock)


def _msn_plan(
    mode: str, weakness: Weakness, urgency: float
) -> Tuple[Dict[str, object], Dict[str, str]]:
    lane = weakness.lane
    if mode == "ataque":
        team = {
            "formation_phase": "offense",
            "pressing": "alto tras perdida",
            "defensive_line": "media-alta con Busquets de cobertura",
            "risk": round(0.68 + 0.27 * urgency, 2),
            "target_lane": lane,
        }
    elif mode == "defensa":
        team = {
            "formation_phase": "defense",
            "pressing": "medio; saltar solo con pase rival defectuoso",
            "defensive_line": "bloque 5-2-3 compacto",
            "risk": round(0.28 - 0.10 * urgency, 2),
            "target_lane": lane,
        }
    else:
        team = {
            "formation_phase": "normal",
            "pressing": "medio-alto con coberturas",
            "defensive_line": "media",
            "risk": round(0.46 + 0.12 * urgency, 2),
            "target_lane": lane,
        }

    if lane == "izquierda":
        msn = {
            "9 Neymar": "recibir abierto a la izquierda y atacar al lateral en 1v1",
            "10 Messi": "venir al half-space derecho y buscar diagonal hacia Neymar",
            "11 Suarez": "fijar centrales y atacar primer palo/espalda",
            "4 Alba": "doblar por fuera solo con Busquets colocado",
            "5 Alves": "guardar rest-defense; no subir a la vez que Alba",
        }
    elif lane == "derecha":
        msn = {
            "9 Neymar": "cerrar al segundo palo y amenazar la diagonal",
            "10 Messi": "recibir entre lineas en derecha y conducir hacia dentro",
            "11 Suarez": "fijar al central izquierdo y atacar el intervalo",
            "4 Alba": "equilibrar por detras de Neymar",
            "5 Alves": "dar amplitud y crear 2v1 con Messi",
        }
    else:
        msn = {
            "9 Neymar": "partir abierto y romper hacia dentro tras el pase de Messi",
            "10 Messi": "recibir entre lineas y filtrar al intervalo central",
            "11 Suarez": "fijar ambos centrales y atacar su separacion",
            "4 Alba": "altura controlada para estirar al lateral rival",
            "5 Alves": "amplitud derecha sin abandonar la cobertura de Rakitic",
        }

    if weakness.pattern == "espalda_de_linea_alta":
        msn["11 Suarez"] = "priorizar ruptura inmediata a la espalda; no venir al pie"
        msn["9 Neymar"] += "; segunda ruptura en diagonal"
    elif weakness.pattern == "bloque_bajo_cerrado":
        msn["10 Messi"] = "atraer por dentro y cambiar de orientacion antes del ultimo pase"
        msn["11 Suarez"] = "fijar centrales y descargar de cara; buscar pase atras"

    if mode == "defensa":
        msn["9 Neymar"] += "; quedar como salida izquierda"
        msn["10 Messi"] += "; quedar como salida derecha/interior"
        msn["11 Suarez"] = "fijar arriba y ofrecer pase largo para respirar"

    roles = {
        **msn,
        "6 Busquets": "anclar delante de centrales y cerrar la perdida",
        "7 Iniesta": "conectar con Neymar y ocupar el half-space izquierdo",
        "8 Rakitic": "cubrir la subida de Alves y equilibrar el lado debil",
    }
    return team, roles


def _lane_for_y(y: float) -> str:
    if y < -11.0:
        return "izquierda"
    if y > 11.0:
        return "derecha"
    return "centro"


def _distance(a: Point, b: Point) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _stddev(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    mean = _mean(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))


def _follow_lines(path: Path, follow: bool, poll: float) -> Iterator[str]:
    while not path.exists():
        if not follow:
            raise FileNotFoundError(path)
        time.sleep(poll)
    with path.open("r", encoding="utf-8", errors="ignore") as handle:
        while True:
            line = handle.readline()
            if line:
                yield line
                continue
            if not follow:
                break
            time.sleep(poll)


def _atomic_write_json(path: Path, decision: TacticalDecision) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "decision": decision.to_dict(),
    }
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _atomic_write_conf(path: Path, decision: TacticalDecision) -> None:
    """Formato mínimo, deliberadamente fácil de leer desde C++ sin JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    lines = (
        "# Generado por analizar_patrones_defensivos.py\n"
        f"cycle {decision.cycle}\n"
        f"mode {decision.mode}\n"
        f"lane {decision.weakness.lane}\n"
        f"confidence {decision.weakness.confidence:.3f}\n"
        f"risk {float(decision.team['risk']):.3f}\n"
    )
    with temporary.open("w", encoding="ascii", newline="\n") as handle:
        handle.write(lines)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _emit(
    decision: TacticalDecision,
    output: Path,
    quiet: bool,
    output_conf: Optional[Path] = None,
) -> None:
    _atomic_write_json(output, decision)
    if output_conf is not None:
        _atomic_write_conf(output_conf, decision)
    if not quiet:
        print(
            f"ciclo={decision.cycle:4d} marcador={decision.score} "
            f"restan={decision.remaining_cycles:4d} modo={decision.mode:11s} "
            f"patron={decision.weakness.pattern} carril={decision.weakness.lane} "
            f"conf={decision.weakness.confidence:.2f}",
            flush=True,
        )


def _run_rcg(args: argparse.Namespace, analyzer: DefensivePatternAnalyzer) -> int:
    parser = RcgStreamParser(args.equipo, args.ciclos_totales)
    last_emit = -10**9
    for line in _follow_lines(args.entrada, args.seguir, args.poll):
        frame = parser.feed(line)
        if frame is None:
            continue
        analyzer.ingest(frame)
        if frame.cycle - last_emit >= args.cada:
            _emit(analyzer.decide(), args.salida, args.quiet, args.salida_conf)
            last_emit = frame.cycle
    if analyzer.frames and analyzer.frames[-1].cycle != last_emit:
        _emit(analyzer.decide(), args.salida, args.quiet, args.salida_conf)
    return 0 if analyzer.frames else 2


def _run_jsonl(args: argparse.Namespace, analyzer: DefensivePatternAnalyzer) -> int:
    last_emit = -10**9
    for line in _follow_lines(args.entrada, args.seguir, args.poll):
        if not line.strip():
            continue
        frame = Frame.from_json(json.loads(line), args.ciclos_totales)
        analyzer.ingest(frame)
        if frame.cycle - last_emit >= args.cada:
            _emit(analyzer.decide(), args.salida, args.quiet, args.salida_conf)
            last_emit = frame.cycle
    if analyzer.frames and analyzer.frames[-1].cycle != last_emit:
        _emit(analyzer.decide(), args.salida, args.quiet, args.salida_conf)
    return 0 if analyzer.frames else 2


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entrada", type=Path, help="replay .rcg o flujo .jsonl")
    parser.add_argument("--formato", choices=("auto", "rcg", "jsonl"), default="auto")
    parser.add_argument("--seguir", action="store_true", help="espera y sigue el archivo en vivo")
    parser.add_argument("--equipo", default="RoboTech", help="nombre exacto en el .rcg")
    parser.add_argument("--salida", type=Path, default=Path("tactica_msn_live.json"))
    parser.add_argument(
        "--salida-conf",
        type=Path,
        help="estado compacto para los jugadores (build/bin/tactica_msn_live.conf)",
    )
    parser.add_argument("--cada", type=int, default=50, help="ciclos entre decisiones")
    parser.add_argument("--ventana", type=int, default=600, help="ciclos de memoria")
    parser.add_argument("--muestras-minimas", type=int, default=18)
    parser.add_argument("--ciclos-totales", type=int, default=6000)
    parser.add_argument("--poll", type=float, default=0.10, help="espera al seguir el archivo")
    parser.add_argument("--quiet", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.cada <= 0 or args.ventana <= 0 or args.muestras_minimas <= 0:
        print("--cada, --ventana y --muestras-minimas deben ser positivos", file=sys.stderr)
        return 2
    fmt = args.formato
    if fmt == "auto":
        fmt = "jsonl" if args.entrada.suffix.lower() in (".jsonl", ".ndjson") else "rcg"
    analyzer = DefensivePatternAnalyzer(args.ventana, args.muestras_minimas)
    try:
        return _run_jsonl(args, analyzer) if fmt == "jsonl" else _run_rcg(args, analyzer)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        if analyzer.frames:
            _emit(analyzer.decide(), args.salida, args.quiet, args.salida_conf)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
