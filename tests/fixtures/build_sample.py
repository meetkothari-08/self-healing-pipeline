"""Rebuild events_sample.jsonl from a recording, with IP addresses replaced.

Usage: uv run python tests/fixtures/build_sample.py data/recordings/<date>/<hour>.jsonl.gz
"""

import sys
from itertools import islice
from pathlib import Path

from healer.common.privacy import mask_ips
from healer.ingest.recording import read_recording

lines = [mask_ips(line) for line in islice(read_recording(Path(sys.argv[1])), 300)]
target = Path(__file__).with_name("events_sample.jsonl")
target.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
print(f"wrote {len(lines)} events to {target}")
