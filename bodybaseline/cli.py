"""The bodybaseline command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from bodybaseline import daily


def _check(args: argparse.Namespace) -> int:
    observations = daily.read(args.file)
    if not observations:
        print(f"{args.file}: no observations")
        return 0
    grouped = daily.group(observations)
    first = min(o.day for o in observations)
    last = max(o.day for o in observations)
    print(f"{args.file}: {len(grouped)} people, {len(observations)} values, {first} to {last}")
    for person_id, metrics in grouped.items():
        for metric, series in metrics.items():
            days = list(series)
            span = (days[-1] - days[0]).days + 1
            implausible = sum(1 for o in series.values() if not o.plausible)
            devices = len({o.device for o in series.values()})
            line = (
                f"  {person_id:<10} {metric.value:<20} {len(days):>4} of {span:>4} days"
                f"  missing {span - len(days):>3}  implausible {implausible:>2}  devices {devices}"
            )
            print(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bodybaseline",
        description="Personal baselines from wearable data. Not a medical device.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="read a daily metrics file and summarise it")
    check.add_argument("file", help="a .csv or .json file of daily metrics")
    check.set_defaults(run=_check)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (daily.DataError, OSError) as exc:
        print(f"bodybaseline: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
