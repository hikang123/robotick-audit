# RoboTick Audit

**Which sensor samples had arrived when the robot recorded an action?**

Check a robot demonstration before pairing observations with actions for imitation learning. Read a ROS 2 SQLite bag or a small CSV export, set a freshness budget for each sensor and inspect individual problem timestamps. Python 3.9+ · standard library only · MIT.

![At 50 ms, the previous camera sample is stale and the closest frame arrives 1 ms later](timing.svg)

The demo shows how nearest-time matching can hide a stale observation. The frame at 51 ms wins by distance, but a policy acting at 50 ms could only use the earlier frame under this recording clock. A future match is a diagnostic. It does not prove a training pipeline selected that sample.

## Run the two-episode demo

```sh
git clone https://github.com/hikang123/robotick-audit.git
cd robotick-audit
python3 robotick.py demo.csv --action /action --sensor /camera=20 --sensor /joints=5
```

The sample intentionally exits **1**. The camera fails both episodes for different reasons. Try the command again with only `--sensor /joints=5` for a passing check.

| Episode | Sensor | Actions | Missing | Stale | Closer future | p95 age |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| pick-01 | /camera | 3 | 0 | 1 | 1 | 30 ms |
| pick-01 | /joints | 3 | 0 | 0 | 0 | 3 ms |
| pick-02 | /camera | 2 | 1 | 0 | 1 | 19 ms |
| pick-02 | /joints | 2 | 0 | 0 | 0 | 1 ms |

## Compare two recordings offline

Run a single command to compare the original demo with [a second synthetic recording](recovery.csv) that uses a regular camera cadence. Both files use the same episode names and action times. The tool evaluates each file independently.

```sh
python3 robotick.py demo.csv recovery.csv --action /action --sensor /camera=20 --sensor /joints=5 --format html > review.html
```

Open `review.html` even though the command exits **1**. Two of eight checks fail. Select **Failures only** to isolate the camera in the first file. In the second file, all five camera observations are fresh. The joint streams are identical in both files.

- Each strip follows action order. Hover for the action range, counted from 1. A strip has at most 72 groups. Each group shows the highest priority status, from missing to stale to closer future to fresh. Width represents action count, not elapsed time.
- The longest gap spans consecutive missing or stale actions. A fresh action ends the streak, even when a later sample is closer. Ties use the earliest streak. The timestamps mark the first and last affected actions, not the duration of a sensor outage.
- JSON adds `recording` (basename), `recording_index` (one-based input position), `timeline` and `longest_gap` (null when all actions are fresh). Full event timestamps remain in `events`.
- CSV and DB3 inputs can be mixed. Any failed check fails the batch. Invalid input stops the batch with exit 2 and no partial report. The audit retains all findings in memory. Each input starts a new recording, so split files cannot share observations.

## Audit your recording

```sh
python3 robotick.py run.db3 --action /cmd_vel --sensor /camera/image_raw=80 --sensor /joint_states=15 --format html > review.html
python3 robotick.py demo.csv --action /action --sensor /camera=20 --format json --fail-on-future > findings.json
```

Open the HTML file locally and expand a sensor to inspect the first 100 flagged actions. JSON includes all flagged events. Preserve integer nanoseconds when reading JSON with tools that round large numbers. Reports contain topic names, episode identifiers and timestamps. Keep private recordings and reports out of public issues.

- **CSV** uses the exact header `episode,topic,timestamp_ns`. See [demo.csv](demo.csv). Use a shared clock and nonnegative integer nanoseconds. Each episode starts fresh. Topics can be interleaved. Timestamps must strictly increase within each selected topic per episode.
- **ROS 2** reads one closed, uncompressed SQLite `.db3` file as one episode, in message ID order. It reads topic names and recorded timestamps without decoding payloads. See the [ROS 2 SQLite storage implementation](https://github.com/ros2/rosbag2/blob/rolling/rosbag2_storage_sqlite3/src/rosbag2_storage_sqlite3/sqlite_storage.cpp). Split bags are not stitched together. MCAP, hardware capture times and controller state are outside this check.
- **Budgets** use whole milliseconds. Choose them for your task and sampling rates. The examples are illustrative. The tool loads selected timestamps and flagged events into memory.

## Interpret the result

For each action, use the last sample at or before its timestamp. Equal timestamps are treated as available. One sample may serve multiple actions.

| Finding | Rule |
| --- | --- |
| Missing | No prior or simultaneous sample, including absent topics |
| Stale | Sample age strictly exceeds the sensor budget |
| Closer future | A later sample is strictly closer, or only later samples exist. Ties favor the past |
| p95 age | Nearest-rank percentile over actions with an available sample, including stale samples |

Exit **0** means budgets passed. Exit **1** means missing or stale observations, or a closer future sample with `--fail-on-future`. Exit **2** means invalid input, such as duplicate timestamps or an absent action stream. Future counts may overlap other findings.

Recording timestamps are a proxy for availability. This check cannot establish physical synchronization, sensor correctness or deployment safety. It never controls a robot or edits a recording.

## Contribute

Run `python3 -m unittest -v`. [Share a small synthetic recording](https://github.com/hikang123/robotick-audit/issues/new) if the decision differs from what you expect. See the [contribution guide](CONTRIBUTING.md).

Background reading: [LeRobot discussion of hardware timestamps and video indexing](https://github.com/huggingface/lerobot/issues/3513). RoboTick checks timing before dataset conversion. It does not decode video or repair LeRobot datasets.
