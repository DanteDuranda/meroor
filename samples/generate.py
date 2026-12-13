"""Nagy mintafájl a kimenetre: python samples/generate.py --rows 50000 > nagy.csv"""

import argparse
import random
from datetime import UTC, datetime, timedelta


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=50_000)
    parser.add_argument("--meters", type=int, default=20)
    parser.add_argument("--prefix", default="GEN")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    rng = random.Random(args.seed)  # noqa: S311 - mintaadat, nem titok
    start = datetime(2026, 1, 1, tzinfo=UTC)
    print("meter_id,timestamp,value")
    for meter in range(args.meters):
        total = rng.uniform(100, 5000)
        for step in range(args.rows // args.meters):
            total += rng.uniform(0, 0.6)
            taken_at = start + timedelta(minutes=15 * step)
            print(f"{args.prefix}-{meter:03},{taken_at.isoformat()},{total:.3f}")


if __name__ == "__main__":
    main()
