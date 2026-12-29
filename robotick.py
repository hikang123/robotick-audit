"""Audit recorded sensor availability at action timestamps, offline."""
import argparse
import csv
import html
import json
import sqlite3
import sys
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from pathlib import Path


def read_rows(path):
    if path.suffix.lower() == ".db3":
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            query = """SELECT t.name, m.timestamp FROM messages AS m
                       JOIN topics AS t ON t.id=m.topic_id ORDER BY m.id"""
            for name, stamp in db.execute(query):
                yield path.stem, name, stamp
    else:
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = csv.reader(f, strict=True)
            if next(rows, None) != ["episode", "topic", "timestamp_ns"]:
                raise ValueError("expected CSV header episode,topic,timestamp_ns")
            for line, row in enumerate(rows, 2):
                if len(row) != 3 or not row[2].isascii() or not row[2].isdigit():
                    raise ValueError(f"invalid CSV record {line}")
                yield row[0], row[1], int(row[2])


def audit(rows, action, limits):
    episodes = defaultdict(lambda: defaultdict(list))
    for episode, topic, stamp in rows:
        if (not isinstance(episode, str) or not episode.strip()
                or not isinstance(topic, str) or not topic.strip()
                or type(stamp) is not int or not 0 <= stamp < 2**63):
            raise ValueError("expected nonempty names and nonnegative int64 timestamps")
        streams = episodes[episode]
        if topic == action or topic in limits:
            times = streams[topic]
            if times and stamp <= times[-1]:
                raise ValueError(f"{episode!r} {topic!r}: duplicate or reversed time at {stamp}")
            times.append(stamp)
    if not episodes:
        raise ValueError("empty recording")
    results = []
    for episode, streams in episodes.items():
        actions = streams[action]
        if not actions:
            raise ValueError(f"{episode!r}: no action topic {action!r}")
        for topic, limit in limits.items():
            times = streams[topic]
            ages, events = [], []
            missing = stale = future = 0
            for tick in actions:
                pos = bisect_right(times, tick)
                age = tick - times[pos - 1] if pos else None
                lead = times[pos] - tick if pos < len(times) else None
                nearer_future = lead is not None and (age is None or lead < age)
                if age is not None:
                    ages.append(age)
                status = "missing" if age is None else "stale" if age > limit else "ok"
                missing += status == "missing"
                stale += status == "stale"
                future += nearer_future
                if status != "ok" or nearer_future:
                    events.append(dict(action_ns=tick, status=status, age_ns=age,
                                       nearer_future=nearer_future, next_lead_ns=lead))
            ages.sort()
            p95 = ages[(95 * len(ages) - 1) // 100] if ages else None
            results.append(dict(episode=episode, topic=topic, actions=len(actions),
                                samples=len(times), limit_ns=limit, missing=missing,
                                stale=stale, nearer_future=future, p95_age_ns=p95,
                                events=events))
    return results


def ms(ns):
    return "n/a" if ns is None else f"{ns / 1_000_000:g} ms"


def render(results):
    yield """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RoboTick Audit | Recorded sensor timing</title>
<style>
body{margin:5% auto;padding:0 5%;max-width:960px;background:#101a28;color:#eef4ff;
font:16px/1.6 system-ui,sans-serif}header{color:#57dfc4;letter-spacing:.18em}
h1{font-size:clamp(28px,5vw,48px);line-height:1.1;letter-spacing:-.04em}
article{padding:20px;margin:18px 0;background:#1a293d;border-radius:14px;overflow-wrap:anywhere}
h2{margin:0;font-size:20px}p,small{color:#c2cfe2}summary{cursor:pointer}
meter{width:100%;height:18px}pre{white-space:pre-wrap;overflow-wrap:anywhere}
</style><header>ROBOTICK / TIMING AUDIT</header><h1>Sensor availability at each action</h1>
<p>Coverage uses the latest sample at or before each action. A closer future sample
is a warning about nearest-time matching, even if the prior sample was fresh.</p>"""
    for row in results:
        n = row["actions"]
        good = n - row["missing"] - row["stale"]
        yield f'<article><h2>{html.escape(row["episode"])} · {html.escape(row["topic"])}</h2>'
        yield f'<meter aria-label="Fresh samples" value="{good}" max="{n}"></meter>'
        yield f'<p>{good}/{n} fresh · {row["stale"]} stale · {row["missing"]} missing · {row["nearer_future"]} closer future</p>'
        yield f'<small>Age limit {ms(row["limit_ns"])} · p95 age {ms(row["p95_age_ns"])}</small>'
        if row["events"]:
            yield "<details><summary>Inspect flagged actions (first 100)</summary><pre>"
            for e in row["events"][:100]:
                label = " · closer future" if e["nearer_future"] else ""
                yield f'{e["action_ns"]} ns · {e["status"]} · age {ms(e["age_ns"])}{label}'
            yield "</pre></details>"
        yield "</article>"
    yield "</html>"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--action", required=True, help="reference topic")
    parser.add_argument("--sensor", action="append", required=True, metavar="TOPIC=MS",
                        help="maximum inclusive age in whole milliseconds, repeatable")
    parser.add_argument("--format", choices=["text", "json", "html"], default="text")
    parser.add_argument("--fail-on-future", action="store_true",
                        help="also fail if a future sample is strictly closer")
    args = parser.parse_args()
    limits = {}
    for spec in args.sensor:
        topic, _, value = spec.rpartition("=")
        if (not topic.strip() or topic in limits or topic == args.action or not value.isascii()
                or not value.isdigit() or len(value) > 12):
            parser.error("use unique sensor topics and 1–12 digits for the age limit")
        limits[topic] = int(value) * 1_000_000
    try:
        results = audit(read_rows(args.recording), args.action, limits)
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        parser.error(str(exc))
    if args.format == "json":
        print(json.dumps(results, indent=2))
    elif args.format == "html":
        print("\n".join(render(results)))
    else:
        for r in results:
            print(f'{r["episode"]} {r["topic"]} | actions={r["actions"]} '
                  f'missing={r["missing"]} stale={r["stale"]} '
                  f'closer_future={r["nearer_future"]} p95={ms(r["p95_age_ns"])}')
    return int(any(r["missing"] or r["stale"] or
                   (args.fail_on_future and r["nearer_future"]) for r in results))


if __name__ == "__main__":
    sys.exit(main())
