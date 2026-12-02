import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "analizar_patrones_defensivos.py"
SPEC = importlib.util.spec_from_file_location("analizador_msn", SCRIPT)
mod = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = mod
SPEC.loader.exec_module(mod)


def frame(cycle, our=0, opp=0, remaining=4000, open_lane="izquierda"):
    ys = {
        "izquierda": (0, 10, 18, 25, 30),
        "centro": (-28, -20, 18, 25, 30),
        "derecha": (-30, -24, -16, -8, 0),
    }[open_lane]
    opponents = tuple(
        mod.Opponent(index + 2, mod.Point(35.0 + index % 2, y))
        for index, y in enumerate(ys)
    )
    return mod.Frame(
        cycle, our, opp, remaining, mod.Point(10.0 + cycle / 100.0, -20.0), opponents
    )


class AnalyzerTests(unittest.TestCase):
    def test_detects_repeated_open_left_lane(self):
        analyzer = mod.DefensivePatternAnalyzer(min_samples=5)
        for cycle in range(0, 120, 10):
            analyzer.ingest(frame(cycle, open_lane="izquierda"))
        weakness = analyzer.detect_weakness()
        self.assertEqual(weakness.lane, "izquierda")
        self.assertGreater(weakness.confidence, 0.5)

    def test_losing_late_switches_to_attack(self):
        analyzer = mod.DefensivePatternAnalyzer(min_samples=1)
        analyzer.ingest(frame(5200, our=0, opp=1, remaining=800))
        decision = analyzer.decide()
        self.assertEqual(decision.mode, "ataque")
        self.assertIn("10 Messi", decision.roles)

    def test_winning_late_switches_to_defense(self):
        analyzer = mod.DefensivePatternAnalyzer(min_samples=1)
        analyzer.ingest(frame(5300, our=2, opp=1, remaining=700))
        self.assertEqual(analyzer.decide().mode, "defensa")

    def test_rcg_parser_normalizes_right_side(self):
        parser = mod.RcgStreamParser("RoboTech", 6000)
        parser.feed("(team 0 Rival RoboTech)\n")
        parser.feed("(playmode 1 play_on)\n")
        line = (
            "(show 10 ((b) -4 3 0 0) "
            "((l 2) 0 0x1 -35 -12 0 0) ((l 3) 0 0x1 -36 9 0 0) "
            "((l 4) 0 0x1 -34 22 0 0) ((r 9) 0 0x1 5 2 0 0))\n"
        )
        result = parser.feed(line)
        self.assertIsNotNone(result)
        self.assertEqual(result.ball, mod.Point(4.0, -3.0))
        self.assertEqual(len(result.opponents), 3)
        self.assertAlmostEqual(result.opponents[0].pos.x, 35.0)

    def test_jsonl_cli_writes_atomic_decision(self):
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            source = temp_path / "frames.jsonl"
            output = temp_path / "decision.json"
            output_conf = temp_path / "decision.conf"
            rows = []
            for cycle in range(0, 120, 10):
                f = frame(cycle)
                rows.append(
                    {
                        "cycle": f.cycle,
                        "score_our": 0,
                        "score_opp": 0,
                        "remaining": f.remaining,
                        "ball": {"x": f.ball.x, "y": f.ball.y},
                        "opponents": [
                            {"unum": op.unum, "x": op.pos.x, "y": op.pos.y}
                            for op in f.opponents
                        ],
                    }
                )
            source.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
            code = mod.main(
                [
                    str(source),
                    "--formato", "jsonl",
                    "--salida", str(output),
                    "--salida-conf", str(output_conf),
                    "--muestras-minimas", "5",
                    "--quiet",
                ]
            )
            self.assertEqual(code, 0)
            payload = json.loads(output.read_text())
            self.assertEqual(payload["schema_version"], 1)
            self.assertIn(payload["decision"]["mode"], ("equilibrado", "ataque", "defensa"))
            conf = output_conf.read_text()
            self.assertIn("mode equilibrado", conf)
            self.assertIn("lane izquierda", conf)


if __name__ == "__main__":
    unittest.main()
