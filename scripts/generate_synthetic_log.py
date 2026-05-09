"""Generate a synthetic Falcon sensor + Windows event JSON log.

SYNTHETIC DATA NOTICE: This file is illustrative only. The event structure
and field names are inspired by the CrowdStrike 2024-07-19 RCA document
(channel file 291, IPC template type, csagent.sys), but the records are
entirely fabricated and do not represent real telemetry from any system.
Seeded with random.seed(42) for reproducibility.
"""

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

SEED = 42
OUTPUT_PATH = Path("data/sources/jsonlog/falcon-events.json")

# Incident window: 2024-07-19 04:00 → 08:00 UTC
WINDOW_START = datetime(2024, 7, 19, 4, 0, 0, tzinfo=UTC)
WINDOW_END = datetime(2024, 7, 19, 8, 0, 0, tzinfo=UTC)
WINDOW_SECONDS = int((WINDOW_END - WINDOW_START).total_seconds())

HOST_IDS = [
    "host_abc123", "host_def456", "host_ghi789",
    "host_jkl012", "host_mno345", "host_pqr678",
    "host_stu901", "host_vwx234", "host_yza567",
    "host_bcd890",
]

STOP_CODES = ["0x00000050", "0xDEADDEAD", "0x0000007E", "0x0000003B"]
FAULTING_MODULES = ["csagent.sys", "ntoskrnl.exe", "win32k.sys"]
SENSOR_VERSIONS = ["7.11.0", "7.10.0", "7.09.0", "7.11.1"]


def random_ts(rng: random.Random) -> str:
    offset_secs = rng.randint(0, WINDOW_SECONDS)
    ts = WINDOW_START + timedelta(seconds=offset_secs)
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_channel_file_delivery(rng: random.Random, n: int) -> dict:
    host_id = rng.choice(HOST_IDS)
    return {
        "event_id": f"evt_{n:04d}",
        "event_type": "channel_file_delivery",
        "timestamp": random_ts(rng),
        "host_id": host_id,
        "channel_file_id": 291,
        "template_type": "IPC",
        "delivery_status": rng.choice(["delivered", "rolled_back"]),
        "bytes": 39936,
    }


def make_bsod_event(rng: random.Random, n: int) -> dict:
    host_id = rng.choice(HOST_IDS)
    return {
        "event_id": f"evt_{n:04d}",
        "event_type": "bsod_event",
        "timestamp": random_ts(rng),
        "host_id": host_id,
        "stop_code": rng.choice(STOP_CODES),
        "faulting_module": rng.choice(FAULTING_MODULES),
        "minidump_path": f"C:\\Windows\\Minidump\\071924-{rng.randint(10000, 99999)}-01.dmp",
    }


def make_falcon_sensor_status(rng: random.Random, n: int) -> dict:
    host_id = rng.choice(HOST_IDS)
    return {
        "event_id": f"evt_{n:04d}",
        "event_type": "falcon_sensor_status",
        "timestamp": random_ts(rng),
        "host_id": host_id,
        "sensor_version": rng.choice(SENSOR_VERSIONS),
        "status": rng.choice(["running", "crashed", "rolled_back"]),
    }


def main() -> None:
    rng = random.Random(SEED)

    TARGET = 51  # ~17 of each type
    events: list[dict] = []

    # Interleave event types evenly
    type_fns = [make_channel_file_delivery, make_bsod_event, make_falcon_sensor_status]
    for i in range(TARGET):
        fn = type_fns[i % 3]
        events.append(fn(rng, i + 1))

    # Sort by timestamp for realism
    events.sort(key=lambda e: e["timestamp"])

    payload = {
        "_notice": (
            "SYNTHETIC DATA. Illustrative only. Field names inspired by "
            "CrowdStrike 2024-07-19 RCA (channel file 291, IPC template, csagent.sys). "
            "Not real telemetry."
        ),
        "generated_at": "2024-07-19T09:00:00Z",
        "incident_window_utc": "2024-07-19T04:00:00Z / 2024-07-19T08:00:00Z",
        "event_count": len(events),
        "events": events,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)

    print(f"Generated {len(events)} synthetic events → {OUTPUT_PATH}")
    from collections import Counter
    counts = Counter(e["event_type"] for e in events)
    for t, c in sorted(counts.items()):
        print(f"  {t}: {c}")


if __name__ == "__main__":
    main()
