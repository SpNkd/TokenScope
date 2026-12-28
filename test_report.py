import sqlite3
import tempfile
from pathlib import Path
import subprocess
import sys
import unittest
import json


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "codex"
        (self.src / "sessions").mkdir(parents=True)
        self.db = self.root / "opencode.db"

    def run_report(self, *flags):
        subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("tokenscope.py")),
                "--codex-home",
                str(self.src),
                "--output",
                str(self.root / "reports"),
                "--opencode-db",
                str(self.db),
                *flags,
            ],
            check=True,
            capture_output=True,
        )

    def test_isolated_demo(self):
        self.run_report("--demo")
        demo = self.root / "reports/demo"
        self.assertIn("Compass", (demo / "index.html").read_text())
        self.assertFalse((demo / "events.json").exists())
        self.assertFalse((self.root / "reports/live").exists())

    def test_empty(self):
        self.run_report()
        self.assertIn(
            "Нет данных.", (self.root / "reports/live/index.html").read_text()
        )

    def test_private_input_does_not_enter_report(self):
        marker = "NOT_FOR_EXPORT"
        f = self.src / "sessions/test.jsonl"
        payloads = [
            (
                "session_meta",
                {"id": "fictional", "cwd": "/tmp/synthetic", "extra": marker},
            ),
            ("turn_context", {"model": "gpt-6.3-astra"}),
            ("event_msg", {"type": "user_message", "message": marker}),
            (
                "event_msg",
                {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {"total_tokens": 22},
                        "last_token_usage": {
                            "input_tokens": 20,
                            "cached_input_tokens": 12,
                            "output_tokens": 2,
                        },
                    },
                },
            ),
        ]
        f.write_text(
            "".join(
                json.dumps(
                    dict(timestamp="2026-03-01T10:00:00Z", type=k, payload=v),
                    separators=(",", ":"),
                )
                + "\n"
                for k, v in payloads
            )
        )
        self.run_report()
        self.run_report()
        root = self.root / "reports/live"
        self.assertIn("8;12;2;22;1;", (root / "usage.csv").read_text())
        for output in root.iterdir():
            self.assertNotIn(marker, output.read_text())

    def test_opencode_legacy(self):
        db = sqlite3.connect(self.db)
        db.executescript(
            "create table session(id text,directory text);create table message(id text,session_id text,time_created integer,data text);insert into session values ('id','/tmp/Orchid');"
        )
        db.execute(
            "insert into message values ('msg','id',1700000000000,?)",
            (
                json.dumps(
                    {
                        "role": "assistant",
                        "modelID": "local",
                        "tokens": dict(
                            input=15,
                            output=8,
                            reasoning=2,
                            cache=dict(read=200, write=7),
                        ),
                    }
                ),
            ),
        )
        db.commit()
        db.close()
        self.run_report()
        self.assertIn(
            "Orchid;OpenCode;local;22;200;10;232;1;",
            (self.root / "reports/live/usage.csv").read_text(),
        )
