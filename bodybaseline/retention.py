"""Keep only the last days: remove from bodybaseline's files everything about an earlier day, and
write a receipt.

The limit is the product's decision; `prune` applies it to the files it is given. Daily data loses
its rows from before the first day kept. The advice JSON, the report and `findings --json` are
pictures of one moment, made again from the data kept, so a file that holds anything from before
that day is deleted whole. Consent events, subjects maps and receipts hold no health value and are
the record of what was allowed and done: they are kept, and `erase` removes a person from them.

As in `erase`, every file is read before anything changes, each change is written in one step,
and every file is read again. The receipt calls the pruning complete only when every file was
recognised and nothing older, or nothing that cannot be dated, is left. Model recordings carry no
date, so their rows cannot be shown to be recent.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from bodybaseline import erase, store
from bodybaseline.erase import (
    ADVICE,
    CONSENT,
    DAILY,
    EMPTY,
    FINDINGS,
    RECEIPT,
    RECORDING,
    REPORT,
    SUBJECTS,
    TRUTH,
    UNREADABLE,
    USERS,
)

SCHEMA = erase.RETENTION_SCHEMA

# The kinds that are kept as they are, and why.
KEPT = {
    CONSENT: "the record of what was allowed (erase removes a person's events)",
    SUBJECTS: "random marks with no health value (erase removes a person's entry)",
    USERS: "which Open Wearables user is which person (erase removes a person's entry)",
    TRUTH: "synthetic, it says how the data was made",
    RECEIPT: "a receipt",
    EMPTY: "empty",
}
# Pictures of one moment, deleted whole when they hold an earlier day.
WHOLE_FILE = (ADVICE, FINDINGS, REPORT)
# Where the JSON outputs keep the days they are about.
DAY_KEYS = ("day", "start", "end", "confirmed_on", "as_of")


@dataclass
class Item:
    """One file: how many of its records are about an earlier day, and what is left."""

    path: Path
    kind: str | None
    reason: str = ""
    unit: str = ""
    found: int = 0
    undated: int = 0
    before: str = ""
    after: str | None = None
    left: int | None = None
    error: str = ""

    @property
    def checked(self) -> bool:
        return self.kind is not None

    @property
    def clear(self) -> bool:
        """Read again, nothing in the file is about an earlier day, and every record has a day."""
        if self.kind is None:
            return False
        if self.kind in KEPT:
            return True
        return self.left == 0 and self.undated == 0 and not self.error


@dataclass
class Pruning:
    keep_days: int
    today: date
    items: list[Item]
    dry_run: bool = False
    at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def first_kept(self) -> date:
        return first_kept(self.today, self.keep_days)

    @property
    def found(self) -> int:
        return sum(i.found for i in self.items)

    @property
    def complete(self) -> bool:
        return not self.dry_run and all(i.clear for i in self.items)

    def as_dict(self) -> dict[str, Any]:
        files = []
        for item in self.items:
            record: dict[str, Any] = {"path": str(item.path), "kind": item.kind}
            if item.kind is None:
                record["not_checked"] = item.reason
            else:
                record |= {
                    "found": item.found,
                    "unit": item.unit,
                    "result": result(item, self.first_kept),
                    "sha256_before": item.before,
                    "sha256_after": item.after,
                }
                if item.kind not in KEPT:
                    record["older_left"] = item.left
                    record["undated_left"] = item.undated
                if item.error:
                    record["error"] = item.error
            files.append(record)
        return {
            "schema": SCHEMA,
            "pruned_at": self.at.isoformat(timespec="seconds"),
            "bodybaseline": erase._version(),
            "keep_days": self.keep_days,
            "today": self.today.isoformat(),
            "first_day_kept": self.first_kept.isoformat(),
            "complete": self.complete,
            "records_removed": self.found,
            "files": files,
            "kept_as_they_are": (
                "consent events, subjects maps and receipts: they hold no health value and are "
                "the record of what was allowed and done; erase removes a person from them"
            ),
            "not_reached": (
                "backups, copies of these files elsewhere, the product's own stores, and what was "
                "already sent to a model provider; deleted files are not wiped from the disk"
            ),
        }


def first_kept(today: date, keep_days: int) -> date:
    """The first day kept: `keep_days` days, today included."""
    if keep_days < 1:
        raise ValueError("keep at least 1 day")
    return today - timedelta(days=keep_days - 1)


def result(item: Item, first: date) -> str:
    if item.kind is None:
        return f"not checked: {item.reason}"
    if item.error:
        return item.error
    if item.kind in KEPT:
        return f"kept: {KEPT[item.kind]}" if item.kind != EMPTY else "empty"
    if item.kind == RECORDING:
        rows = f"{item.undated} row{'s' if item.undated != 1 else ''}"
        return f"{rows} with no date" if item.undated else "no rows"
    if item.kind in WHOLE_FILE:
        if item.found:
            return "file deleted"
        return "cannot be dated" if item.undated else f"kept: nothing before {first}"
    text = (
        f"{item.found} {item.unit}{'s' if item.found != 1 else ''} removed"
        if item.found
        else f"nothing before {first}"
    )
    if item.undated:
        text += f"; {item.undated} with a day that cannot be read"
    return text


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _days(document: Any) -> Iterator[Any]:
    """Every value under one of DAY_KEYS, anywhere in a JSON document."""
    if isinstance(document, dict):
        for key, value in document.items():
            if key in DAY_KEYS and not isinstance(value, dict | list):
                yield value
            else:
                yield from _days(value)
    elif isinstance(document, list):
        for value in document:
            yield from _days(value)


def _rows(path: Path, kind: str) -> list[Any]:
    """The daily rows of a daily file, as dicts."""
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            names = [h.strip() for h in next(reader)]
            return [dict(zip(names, row, strict=False)) for row in reader]
    return erase._list(erase._json(path), kind)


def ages(path: Path, kind: str, first: date) -> tuple[int, int]:
    """(records about a day before `first`, records with no day that can be read) for one file.
    A file deleted whole counts as one record. No day is returned: the receipt does not say when
    anyone's data or findings began."""
    if kind in KEPT:
        return 0, 0
    if kind == RECORDING:
        return 0, len(erase._jsonl(path))
    if kind == DAILY:
        days = [
            _day(row.get("day")) if isinstance(row, dict) else None for row in _rows(path, kind)
        ]
    elif kind == REPORT:
        days = [_day(erase._meta(path).get("bodybaseline-data-from", ""))]
    elif kind in (ADVICE, FINDINGS):
        days = [_day(value) for value in _days(erase._json(path))] or [None]
    else:
        raise ValueError(f"unknown kind {kind!r}")
    known = [d for d in days if d is not None]
    older = sum(1 for d in known if d < first)
    if kind in WHOLE_FILE:
        return int(older > 0), int(not known)
    return older, len(days) - len(known)


def remove(path: Path, kind: str, first: date) -> None:
    if kind in WHOLE_FILE:
        path.unlink()
    elif kind == DAILY and path.suffix.lower() == ".csv":
        store.rewrite_csv(path, lambda row: (_day(row.get("day")) or first) < first)
    elif kind == DAILY:
        document = erase._json(path)
        rows = erase._list(document, kind)
        rows[:] = [
            r for r in rows if not (isinstance(r, dict) and (_day(r.get("day")) or first) < first)
        ]
        store.replace(path, json.dumps(document, indent=1) + "\n")


def prune(
    paths: Sequence[str | Path], keep_days: int, today: date, dry_run: bool = False
) -> Pruning:
    """Remove from every bodybaseline file under `paths` what is about a day before the last
    `keep_days` days up to `today`, then read each file again. With `dry_run`, only count."""
    first = first_kept(today, keep_days)
    items = []
    for path in erase.files(paths):
        kind, unit, reason = erase.classify(path)
        items.append(Item(path, kind, reason, unit, before=store.sha256(path)))
    for item in items:
        if item.kind is None:
            continue
        try:
            item.found, item.undated = ages(item.path, item.kind, first)
        except UNREADABLE:
            item.kind, item.reason = None, f"cannot be read as {item.kind}"
    pruning = Pruning(keep_days, today, items, dry_run)
    if dry_run:
        return pruning

    for item in items:
        if item.kind is not None and item.found:
            try:
                remove(item.path, item.kind, first)
            except UNREADABLE as exc:
                item.error = f"could not be changed ({type(exc).__name__})"
    for item in items:
        if item.kind is None:
            continue
        if not item.path.exists():
            item.left, item.undated, item.after = 0, 0, None
            continue
        try:
            item.after = store.sha256(item.path)
            item.left, item.undated = ages(item.path, item.kind, first)
        except UNREADABLE:
            item.left = None
    return pruning


def write_receipt(pruning: Pruning, path: str | Path) -> None:
    text = json.dumps(pruning.as_dict(), indent=1, ensure_ascii=False) + "\n"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
