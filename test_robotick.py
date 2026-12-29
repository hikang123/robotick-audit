import csv
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from robotick import audit, batch, read_rows, render

ROOT = Path(__file__).resolve().parent
DEMO = ROOT / "demo.csv"


def one(ticks, sensors, limit=10):
    rows = [("a", "act", t) for t in ticks] + [("a", "cam", t) for t in sensors]
    return audit(rows, "act", {"cam": limit})[0]


class Timing(unittest.TestCase):
    def test_exact_threshold_and_future_tie(self):
        r = one([10, 20], [10, 30])
        self.assertEqual(r["events"], [])

    def test_one_ns_over(self):
        start = 1700000000000000000
        r = one([start + 11], [start, start + 12])
        self.assertEqual((r["stale"], r["nearer_future"]), (1, 1))
        self.assertEqual(r["events"][0]["next_lead_ns"], 1)

    def test_missing_topic(self):
        r = one([1, 2], [])
        self.assertEqual(r["missing"], 2)
        self.assertIsNone(r["p95_age_ns"])

    def test_future_only(self):
        r = one([1], [2])
        self.assertEqual((r["missing"], r["nearer_future"]), (1, 1))

    def test_no_lookahead(self):
        self.assertEqual(one([8], [1, 9])["events"][0]["age_ns"], 7)

    def test_p95(self):
        self.assertEqual(one(range(1, 21), [0])["p95_age_ns"], 19)

    def test_ordering(self):
        for times in ([1, 1], [2, 1], [-1], [2**63]):
            with self.assertRaises(ValueError):
                one([1], times)

    def test_no_actions(self):
        with self.assertRaises(ValueError):
            one([], [1])

    def test_episode_reset(self):
        rows = audit(read_rows(DEMO), "/action", {"/camera": 20000000})
        self.assertEqual([r["missing"] for r in rows], [0, 1])
        self.assertEqual([r["stale"] for r in rows], [1, 0])

    def test_html_escaping(self):
        r = one([5], [1])
        r["topic"] = "<script>"
        self.assertIn("&lt;script&gt;", "".join(render([r])))

    def test_db3(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "demo.db3"
            db = sqlite3.connect(p)
            db.executescript("""
                CREATE TABLE topics(id INTEGER PRIMARY KEY, name TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY,topic_id INTEGER,timestamp INTEGER,data BLOB);
                INSERT INTO topics VALUES(1,'act'),(2,'cam');
                INSERT INTO messages VALUES(1,2,5,NULL),(2,1,7,NULL);
            """)
            db.close()
            before = p.read_bytes()
            self.assertEqual(audit(read_rows(p), "act", {"cam": 2})[0]["p95_age_ns"], 2)
            self.assertEqual(p.read_bytes(), before)

    def test_cli(self):
        def run(*args):
            return subprocess.run([sys.executable, "robotick.py", "demo.csv", "--action",
                                   "/action", "--sensor", *args], cwd=ROOT,
                                  capture_output=True, text=True)
        self.assertEqual(run("/joints=5").returncode, 0)
        result = run("/camera=20", "--format", "json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(json.loads(result.stdout)), 2)
        self.assertEqual(run("/camera=-1").returncode, 2)

    def test_future_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pair.csv"
            with p.open("w", newline="") as f:
                csv.writer(f).writerows([["episode","topic","timestamp_ns"],
                                         ["a","cam",0], ["a","act",8], ["a","cam",9]])
            cmd = [sys.executable, str(ROOT / "robotick.py"), str(p),
                   "--action", "act", "--sensor", "cam=1"]
            for extra, expected in [([], 0), (["--fail-on-future"], 1)]:
                self.assertEqual(subprocess.run(cmd + extra, capture_output=True).returncode,
                                 expected)


class Review(unittest.TestCase):
    def test_missing_then_stale(self):
        row = one([1, 4, 8, 12, 20], [2, 19], limit=1)
        self.assertEqual(row["longest_gap"], dict(actions=4, start_ns=1, end_ns=12))
        self.assertEqual(row["timeline"], ["missing", "stale", "stale", "stale", "fresh"])

    def test_first_tied_gap_wins(self):
        r = one([1, 2, 3, 4, 5], [3], limit=0)
        self.assertEqual(r["longest_gap"], dict(actions=2, start_ns=1, end_ns=2))

    def test_isolated_failure_survives_compression(self):
        row = one(range(500), [i for i in range(500) if i != 201], limit=0)
        self.assertEqual(len(row["timeline"]), 72)
        self.assertEqual(row["timeline"].count("stale"), 1)
        self.assertEqual(row["timeline"][201*72//500], "stale")

    def test_future_only_warning(self):
        row = one([8], [1, 9])
        self.assertIsNone(row["longest_gap"])
        self.assertIn("0 of 1 checks failed", "".join(render([row])))
        self.assertIn("1 of 1 checks failed", "".join(render([row], True)))

    def test_batch(self):
        rows = batch([DEMO, ROOT / "recovery.csv"], "/action", {"/camera": 20000000})
        self.assertEqual([r["recording_index"] for r in rows], [1, 1, 2, 2])
        self.assertEqual([r["missing"] + r["stale"] for r in rows], [1, 1, 0, 0])
        self.assertIn("2 of 4 checks failed", "".join(render(rows)))

    def test_invalid_second_file(self):
        result = subprocess.run([sys.executable, "robotick.py", "demo.csv", "absent.csv",
                                 "--action", "/action", "--sensor", "/camera=20",
                                 "--format", "json"], cwd=ROOT, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"absent.csv", result.stderr)


if __name__ == "__main__":
    unittest.main()
