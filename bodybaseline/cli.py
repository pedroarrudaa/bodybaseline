"""The bodybaseline command."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from bodybaseline import daily, synth


def _synth(args: argparse.Namespace) -> int:
    if args.scenario is not None:
        people = [
            synth.generate_person(f"p{i:03d}", args.seed, args.days, scenarios=args.scenario)
            for i in range(1, args.people + 1)
        ]
    else:
        people = synth.generate_cohort(args.people, args.seed, args.days)
    data_path, truth_path = synth.write_cohort(people, args.out, args.seed)
    values = sum(len(p.observations) for p in people)
    print(f"{len(people)} synthetic people, {args.days} days, seed {args.seed}: {values} values")
    for kind in synth.KINDS:
        count = synth.summary(people)[kind]
        role = "should be found" if kind in synth.EXPECTED else "should not raise a finding"
        print(f"  {kind:<18} {count:>4}  ({role})")
    print(f"wrote {data_path} and {truth_path}")
    return 0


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

    gen = commands.add_parser("synth", help="generate synthetic people with known scenarios")
    gen.add_argument("--people", type=int, default=50)
    gen.add_argument("--days", type=int, default=180)
    gen.add_argument("--seed", type=int, default=7)
    gen.add_argument(
        "--scenario",
        action="append",
        choices=synth.KINDS,
        help="give every person this scenario (repeat for several); default: drawn at random",
    )
    gen.add_argument("--out", required=True, help="directory for daily.csv and truth.json")
    gen.set_defaults(run=_synth)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except BrokenPipeError:
        # The reader went away (for example `| head`): stop quietly, as other tools do.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (daily.DataError, OSError) as exc:
        print(f"bodybaseline: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
