
"""Compare repeater attribution before and after directory expansion."""

import sqlite3
import sys
from collections import Counter

from wardriving.protocol import build_index, classify

old_db, new_db = sys.argv[1:3]


def load_directory(path):
    with sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in db.execute(
                "SELECT public_key, name, lat, lon FROM repeaters"
            )
        ]


def classify_packets(path, directory):
    index = build_index(directory)
    counts = Counter()
    results = {}

    with sqlite3.connect(path) as db:
        rows = db.execute(
            """
            SELECT id, payload_hex
            FROM observations
            WHERE kind = 'packet'
              AND payload_hex IS NOT NULL
              AND payload_hex != ''
            """
        )

        for packet_id, payload in rows:
            result = classify(payload, index)
            evidence = result.get("evidence", "unknown")
            counts[evidence] += 1
            results[packet_id] = (
                evidence,
                result.get("repeater_key"),
            )

    return counts, results


old_directory = load_directory(old_db)
new_directory = load_directory(new_db)

old_counts, old_results = classify_packets(old_db, old_directory)
new_counts, new_results = classify_packets(old_db, new_directory)

print("Original directory:", len(old_directory))
print("Updated directory:", len(new_directory))
print("Packets analysed:", len(old_results))
print()

print(f"{'Evidence':<20} {'Original':>10} {'Updated':>10}")
print("-" * 42)

for evidence in sorted(set(old_counts) | set(new_counts)):
    print(
        f"{evidence:<20}"
        f"{old_counts[evidence]:>10}"
        f"{new_counts[evidence]:>10}"
    )

transitions = Counter(
    (old_results[packet_id][0], new_results[packet_id][0])
    for packet_id in old_results
)

print("\nEvidence transitions:")
for (before, after), count in sorted(transitions.items()):
    print(f"  {before} -> {after}: {count}")

changed_keys = sum(
    1 for packet_id in old_results
    if old_results[packet_id][1] != new_results[packet_id][1]
)

print("\nPackets with changed repeater attribution:", changed_keys)
