import tempfile
import json
import unittest
from pathlib import Path
import metrics


class Check(unittest.TestCase):
    def test_cost(self):
        self.assertEqual(metrics.cost("gpt-6.3-astra", 1000000, 1000000, 1000000), 1210)
        self.assertIsNone(metrics.cost("other", 10, 20, 30))

    def test_incremental(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "fixture.jsonl"

            def add(kind, **p):
                with path.open("a") as f:
                    f.write(
                        json.dumps(
                            dict(
                                timestamp="2026-12-27T12:00:00Z", type=kind, payload=p
                            ),
                            separators=(",", ":"),
                        )
                        + "\n"
                    )

            add("session_meta", id="a", cwd="/tmp/demo")
            add("turn_context", model="gpt-6.3-astra")

            def step(total):
                add(
                    "event_msg",
                    type="token_count",
                    info={
                        "total_token_usage": {"total_tokens": total},
                        "last_token_usage": {
                            "input_tokens": 100,
                            "cached_input_tokens": 80,
                            "output_tokens": 10,
                        },
                    },
                )

            step(110)
            step(110)
            r = metrics.scan(path, {})
            self.assertEqual(len(r["calls"]), 1)
            self.assertEqual(r["calls"][0][2:5], [20, 80, 10])
            add("turn_context", model="gpt-6-luna")
            step(220)
            r = metrics.scan(path, r)
            self.assertEqual(
                [x[1] for x in r["calls"]], ["gpt-6.3-astra", "gpt-6-luna"]
            )
