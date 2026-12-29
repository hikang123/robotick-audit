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
            # Each bin retains its most severe finding, so short gaps stay visible.
            bins = [0] * min(72, len(actions))
            longest = None
            run = 0
            for index, tick in enumerate(actions):
                pos = bisect_right(times, tick)
                age = tick - times[pos - 1] if pos else None
                lead = times[pos] - tick if pos < len(times) else None
                nearer_future = lead is not None and (age is None or lead < age)
                if age is not None:
                    ages.append(age)
                status = "missing" if age is None else "stale" if age > limit else "ok"
                bucket = index * len(bins) // len(actions)
                severity = 3 if age is None else 2 if age > limit else int(nearer_future)
                bins[bucket] = max(bins[bucket], severity)
                run = run + 1 if status != "ok" else 0
                if run and (longest is None or run > longest["actions"]):
                    longest = dict(actions=run, start_ns=actions[index-run+1], end_ns=tick)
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
                                events=events, longest_gap=longest,
                                timeline=[("fresh", "future", "stale", "missing")[v]
                                          for v in bins]))
    return results


def ms(ns):
    return "n/a" if ns is None else f"{ns / 1_000_000:g} ms"


def batch(paths, action, limits):
    results = []
    for index, path in enumerate(paths, 1):
        try:
            rows = audit(read_rows(path), action, limits)
        except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
            raise ValueError(f"{path}: {exc}") from exc
        for row in rows:
            row.update(recording=path.name, recording_index=index)
        results.extend(rows)
    return results


def fails(row, strict):
    return bool(row["missing"] or row["stale"] or (strict and row["nearer_future"]))


def render(results, strict=False):
    failed = sum(fails(r, strict) for r in results)
    files = len({r.get("recording_index", 1) for r in results})
    yield """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RoboTick Audit | Sensor timing</title>
<style>
*{box-sizing:border-box}body{margin:auto;padding:4% 5%;max-width:1100px;background:#0e1725;
color:#eff4ff;font:16px/1.55 system-ui,sans-serif}header{letter-spacing:.16em;color:#62dec6}
h1{font-size:clamp(26px,5vw,46px);letter-spacing:-.04em;margin:20px 0 0}
article{padding:20px;margin:16px 0;background:#18273a;border:1px solid #2c4058;
border-radius:14px;overflow-wrap:anywhere;break-inside:avoid}
h2{margin:0;font-size:20px}p,small{color:#c2cfe2}summary,label{cursor:pointer}
pre{white-space:pre-wrap;overflow-wrap:anywhere}.bar{display:flex;gap:2px;margin:12px 0}
i{flex:1;height:14px;border-radius:2px}.fresh{background:#62dec6}.future{background:#83bfff}
.stale{background:#ffc775}.missing{background:#ff879b}span{display:inline-block;
width:10px;height:10px;border-radius:50%;margin-right:5px}b{float:right;color:#62dec6}
.fail b{color:#ff9eaa}label{display:inline-block;padding:5px 0;margin-right:14px}
#only:checked~article.pass{display:none}#warn:checked~article.quiet{display:none}
</style><header>ROBOTICK / RECORDING REVIEW</header>"""
    yield f"<h1>{failed} of {len(results)} checks failed</h1>"
    policy = "fail" if strict else "warn"
    yield f"<p>Recordings: {files} · One check per episode and sensor · Closer future: {policy}</p>"
    yield """<p><span class="fresh"></span>Fresh &nbsp; <span class="future"></span>Closer future
    &nbsp; <span class="stale"></span>Stale &nbsp; <span class="missing"></span>Missing</p>
    <small>Left to right by action index. Each segment shows the most severe status in its group.
    Future counts can overlap missing and stale counts.</small><br>
    <input id="only" type="checkbox"><label for="only">Failures only</label>
    <input id="warn" type="checkbox"><label for="warn">With closer future samples</label>"""
    for row in results:
        n = row["actions"]
        good = n - row["missing"] - row["stale"]
        state = "fail" if fails(row, strict) else "pass"
        flag = "warning" if row["nearer_future"] else "quiet"
        name = html.escape(row.get("recording", "recording"))
        yield f'<article class="{state} {flag}"><b>{state.upper()}</b>'
        yield f'<small>#{row.get("recording_index", 1)} {name}</small>'
        yield f'<h2>{html.escape(row["episode"])} · {html.escape(row["topic"])}</h2>'
        yield '<div class="bar">'
        size = len(row["timeline"])
        for i, status in enumerate(row["timeline"]):
            first = (i*n + size-1)//size + 1
            last = ((i+1)*n + size-1)//size
            yield f'<i class="{status}" title="Actions {first}–{last} · {status}"></i>'
        yield '</div>'
        yield f'<p>{good}/{n} fresh · {row["stale"]} stale · {row["missing"]} missing · {row["nearer_future"]} closer future</p>'
        yield f'<small>Age limit {ms(row["limit_ns"])} · p95 age {ms(row["p95_age_ns"])}</small>'
        gap = row["longest_gap"]
        if gap:
            yield f'<p>Longest failure streak: {gap["actions"]} consecutive freshness failures, {gap["start_ns"]}–{gap["end_ns"]} ns</p>'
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
    parser.add_argument("recording", type=Path, nargs="+")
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
        results = batch(args.recording, args.action, limits)
    except ValueError as exc:
        parser.error(str(exc))
    if args.format == "json":
        print(json.dumps(results, indent=2))
    elif args.format == "html":
        print("\n".join(render(results, args.fail_on_future)))
    else:
        for r in results:
            if len(args.recording) > 1:
                print(f'#{r["recording_index"]} {r["recording"]}', end=" | ")
            print(f'{r["episode"]} {r["topic"]} | actions={r["actions"]} '
                  f'missing={r["missing"]} stale={r["stale"]} '
                  f'closer_future={r["nearer_future"]} p95={ms(r["p95_age_ns"])}')
    return int(any(fails(r, args.fail_on_future) for r in results))


if __name__ == "__main__":
    sys.exit(main())
