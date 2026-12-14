"""Erase one person from the files bodybaseline reads and writes, and write a receipt.

`erase` takes files and folders. It reads every file first and recognises the kinds bodybaseline
writes. In each one it removes only that person: their rows, events or entries, or the whole file
when the file is only about them (the advice JSON and the report). Everyone else's records stay.
A file it does not recognise is listed as not checked; nothing is passed over in silence.

After the changes it reads every file again. The receipt says, for each file, what was removed and
whether the person is gone, with a SHA-256 of the file before and after. It holds the person id
and counts, never a health value. It calls the erasure complete only when every file was
recognised and checked, and when no recording kept rows that might still be the person's.

Model recordings hold no person id. A row made by `advise` carries a random mark instead, and the
subjects map kept next to the recording says whose mark it is: the person's rows go, and rows with
someone else's mark stay. A row with no mark, or a mark that no map given here explains, is
matched by rebuilding the person's prompts from their daily data, which is why everything is read
before anything changes. A row that is neither the person's nor shown to be someone else's keeps
the erasure from being called complete: it could still be theirs.

What this cannot reach: backups, copies of these files elsewhere, and what was already sent to a
model provider. Deleting a file also does not wipe the disk blocks it used; encryption at rest is
what keeps those unreadable.
"""

from __future__ import annotations

import csv
import json
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from importlib import metadata
from pathlib import Path
from typing import Any

from bodybaseline import consent, daily, judge, llm, openwearables, store
from bodybaseline.advice import PAYLOAD_SCHEMA, advise, check, system_prompt
from bodybaseline.findings import FINDINGS_SCHEMA, Finding, analyse_person
from bodybaseline.rules import Rules
from bodybaseline.safety import SafetyRules

SCHEMA = "bodybaseline.erasure/1"
RETENTION_SCHEMA = "bodybaseline.retention/1"
RECEIPTS = (SCHEMA, RETENTION_SCHEMA)

DAILY = "daily data"
CONSENT = "consent"
FINDINGS = "findings"
ADVICE = "advice"
REPORT = "report"
RECORDING = "model recording"
SUBJECTS = "recording subjects"
USERS = "Open Wearables users"
TRUTH = "synthetic truth"
RECEIPT = "erasure receipt"
EMPTY = "empty file"

# The JSON files that list records, each with a person_id: schema -> (kind, unit).
LISTS = {
    daily.SCHEMA: (DAILY, "row"),
    consent.SCHEMA: (CONSENT, "event"),
    FINDINGS_SCHEMA: (FINDINGS, "entry"),
    llm.SUBJECTS_SCHEMA: (SUBJECTS, "entry"),
    openwearables.USERS_SCHEMA: (USERS, "entry"),
}
LIST_KEYS = {
    DAILY: "observations",
    CONSENT: "events",
    FINDINGS: "people",
    TRUTH: "people",
    SUBJECTS: "subjects",
    USERS: "users",
}
JSON_LISTS = (DAILY, CONSENT, FINDINGS, TRUTH, SUBJECTS, USERS)
WHOLE_FILE = (ADVICE, REPORT)
UNREADABLE = (OSError, ValueError, KeyError, TypeError, csv.Error)


@dataclass
class Item:
    """One file: what it is, how many of the person's records it held, and what is left."""

    path: Path
    kind: str | None
    reason: str = ""
    unit: str = ""
    found: int = 0
    before: str = ""
    after: str | None = None
    left: int | None = None
    unattributed: int = 0
    someone_elses: int = 0
    error: str = ""

    @property
    def checked(self) -> bool:
        return self.kind is not None

    @property
    def clear(self) -> bool:
        """Read again after the erasure, the file holds nothing of the person that could be told
        apart, and, for a recording, every row left is shown to be someone else's."""
        if self.kind is None:
            return False
        if self.kind in (RECEIPT, EMPTY):
            return True
        return self.left == 0 and self.unattributed == 0 and not self.error


@dataclass
class Erasure:
    person_id: str
    items: list[Item]
    recordings: str = ""
    dry_run: bool = False
    at: datetime = field(default_factory=lambda: datetime.now(UTC))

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
                    "result": result(item),
                    "sha256_before": item.before,
                    "sha256_after": item.after,
                    "person_left": item.left,
                }
                if item.someone_elses:
                    record["rows_left_marked_as_someone_elses"] = item.someone_elses
                if item.unattributed:
                    record["rows_left_unattributed"] = item.unattributed
                if item.error:
                    record["error"] = item.error
            files.append(record)
        return {
            "schema": SCHEMA,
            "person_id": self.person_id,
            "erased_at": self.at.isoformat(timespec="seconds"),
            "bodybaseline": _version(),
            "complete": self.complete,
            "records_removed": self.found,
            "recordings": self.recordings,
            "files": files,
            "not_reached": (
                "backups, copies of these files elsewhere, and what was already sent to a model "
                "provider; deleted files are not wiped from the disk"
            ),
        }


def _version() -> str:
    try:
        return metadata.version("bodybaseline")
    except metadata.PackageNotFoundError:
        return "unknown"


def result(item: Item) -> str:
    if item.kind is None:
        return f"not checked: {item.reason}"
    if item.error:
        return item.error
    if item.kind == RECEIPT:
        return "kept: a receipt"
    if item.kind == RECORDING and not item.found:
        return "no row matched"
    if item.kind == EMPTY or not item.found:
        return "nothing of this person"
    if item.unit == "file":
        return "file deleted"
    return f"{item.found} {item.unit}{'s' if item.found != 1 else ''} removed"


class _Meta(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "meta":
            values = dict(attrs)
            if values.get("name"):
                self.meta[str(values["name"])] = values.get("content") or ""


def _meta(path: Path) -> dict[str, str]:
    parser = _Meta()
    parser.feed(path.read_text(encoding="utf-8"))
    return parser.meta


def _jsonl(path: Path) -> list[Any]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Match:
    """How a recording row is told apart: by a random mark from a subjects map, or by a prompt
    rebuilt from the person's daily data."""

    keys: frozenset[str] = frozenset()
    mine: frozenset[str] = frozenset()
    others: frozenset[str] = frozenset()

    def theirs(self, row: dict[str, Any]) -> bool:
        return row.get("subject") in self.mine or row["key"] in self.keys

    def someone_elses(self, row: dict[str, Any]) -> bool:
        return not self.theirs(row) and row.get("subject") in self.others


def classify(path: Path) -> tuple[str | None, str, str]:
    """(kind, unit, reason): the kind of file and the unit its records come in, or None and why
    the file is not checked."""
    suffix = path.suffix.lower()
    try:
        if path.stat().st_size == 0:
            return EMPTY, "", ""
        if suffix == ".csv":
            with path.open(newline="", encoding="utf-8") as handle:
                header = {h.strip() for h in next(csv.reader(handle), [])}
            if set(daily.FIELDS) <= header:
                return DAILY, "row", ""
            return None, "", "a CSV without the daily columns"
        if suffix == ".json":
            document = _json(path)
            schema = document.get("schema") if isinstance(document, dict) else None
            if schema in LISTS:
                kind, unit = LISTS[schema]
                return kind, unit, ""
            if schema == PAYLOAD_SCHEMA:
                return ADVICE, "file", ""
            if schema in RECEIPTS:
                return RECEIPT, "", ""
            generator = document.get("generator") if isinstance(document, dict) else None
            if isinstance(generator, dict) and generator.get("name") == "bodybaseline.synth":
                return TRUTH, "entry", ""
            return None, "", "JSON that is not a bodybaseline file"
        if suffix == ".jsonl":
            rows = _jsonl(path)
            if all(isinstance(r, dict) and {"key", "model", "text"} <= r.keys() for r in rows):
                return RECORDING, "row", ""
            return None, "", "JSON lines that are not a model recording"
        if suffix in (".html", ".htm"):
            if _meta(path).get("generator") == "bodybaseline":
                return REPORT, "file", ""
            return None, "", "HTML that is not a bodybaseline report"
    except (OSError, UnicodeDecodeError, ValueError):
        return None, "", "cannot be read"
    return None, "", "not a kind of file bodybaseline writes"


def _theirs(record: Any, person_id: str) -> bool:
    return isinstance(record, dict) and str(record.get("person_id", "")).strip() == person_id


def _list(document: Any, kind: str) -> list[Any]:
    key = LIST_KEYS[kind]
    items = document.get(key) if isinstance(document, dict) else None
    if not isinstance(items, list):
        raise ValueError(f"no list under {key!r}")
    return items


def count(path: Path, kind: str, person_id: str, match: Match) -> int:
    """How many of the person's records a file holds: rows, events, entries, or 1 for a file
    that is only about them."""
    if kind in (RECEIPT, EMPTY):
        return 0
    if kind == DAILY and path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8") as handle:
            return sum(1 for row in csv.DictReader(handle) if _theirs(row, person_id))
    if kind in JSON_LISTS:
        return sum(1 for item in _list(_json(path), kind) if _theirs(item, person_id))
    if kind == ADVICE:
        return int(_theirs(_json(path), person_id))
    if kind == REPORT:
        return int(_meta(path).get("bodybaseline-person") == person_id)
    if kind == RECORDING:
        return sum(1 for row in _jsonl(path) if match.theirs(row))
    raise ValueError(f"unknown kind {kind!r}")


def remove(path: Path, kind: str, person_id: str, match: Match) -> None:
    if kind in WHOLE_FILE:
        path.unlink()
    elif kind == DAILY and path.suffix.lower() == ".csv":
        store.rewrite_csv(path, lambda row: _theirs(row, person_id))
    elif kind in JSON_LISTS:
        document = _json(path)
        items = _list(document, kind)
        items[:] = [item for item in items if not _theirs(item, person_id)]
        store.replace(path, json.dumps(document, indent=1) + "\n")
    elif kind == RECORDING:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if not (line.strip() and match.theirs(json.loads(line)))]
        store.replace(path, "".join(kept))


def files(paths: Sequence[str | Path]) -> list[Path]:
    """Every file under the paths given, in order, each once."""
    found: dict[Path, None] = {}
    for given in map(Path, paths):
        if given.is_dir():
            for root, dirs, names in os.walk(given):
                dirs.sort()
                for name in sorted(names):
                    found.setdefault(Path(root) / name, None)
        elif given.is_file():
            found.setdefault(given, None)
        else:
            raise FileNotFoundError(f"no such file or folder: {given}")
    return list(found)


def _observations(
    items: Iterable[Item], person_id: str
) -> tuple[list[list[daily.Observation]], int]:
    """The person's own daily rows in each daily file, read without parsing anyone else's, and
    how many of them could not be read."""
    per_file: list[list[daily.Observation]] = []
    unreadable = 0
    for item in items:
        if item.kind != DAILY:
            continue
        rows: list[daily.Observation] = []
        per_file.append(rows)
        try:
            if item.path.suffix.lower() == ".csv":
                with item.path.open(newline="", encoding="utf-8") as handle:
                    records = [
                        (f"{item.path}:{line}", row)
                        for line, row in enumerate(csv.DictReader(handle), start=2)
                    ]
            else:
                listed = enumerate(_list(_json(item.path), DAILY))
                records = [(f"{item.path}: observation {i}", r) for i, r in listed]
        except (OSError, ValueError, csv.Error):
            continue  # the count below marks the file as not readable
        for where, record in records:
            value = record.get("value") if isinstance(record, dict) else None
            if not _theirs(record, person_id) or value is None or not str(value).strip():
                continue
            try:
                rows.append(daily.from_record(record, where))
            except daily.DataError:
                unreadable += 1
    return [rows for rows in per_file if rows], unreadable


Prompted = dict[str, tuple[tuple[Finding, ...], frozenset[str]]]


def _prompts(
    observations: list[daily.Observation], person_id: str, rules: Rules, safety_rules: SafetyRules
) -> Prompted:
    """Every prompt this data gives, one for each day on which a model would be asked, with the
    findings it holds and the ids of those still going on."""
    metrics = daily.group(observations)[person_id]
    analysis = analyse_person(person_id, metrics, rules)
    days = sorted({day for series in metrics.values() for day in series})
    found: Prompted = {}
    for day in days:
        shown = advise(analysis, rules, safety_rules, None, day)
        if shown.prompt:
            facts = json.loads(shown.prompt.split("\n", 1)[1])
            ongoing = frozenset(f["id"] for f in facts if f["status"] == "ongoing")
            found[shown.prompt] = (shown.findings, ongoing)
    return found


def _judge_keys(
    recordings: Sequence[Item],
    writers: dict[str, tuple[str, str]],
    prompts: Prompted,
    rules: SafetyRules,
) -> set[str]:
    """The keys of the judge's calls on the answers to the person's prompts. The judge's prompt
    holds the sentences of an answer that passed the code checks, so it is rebuilt from each
    recorded answer to one of the person's prompts."""
    keys = set()
    for item in recordings:
        for row in _jsonl(item.path):
            if row.get("key") not in writers:
                continue
            model, prompt = writers[row["key"]]
            findings, ongoing = prompts[prompt]
            kept = check(str(row.get("text", "")), findings, rules, ongoing).kept
            if kept:
                asked = judge.prompt(prompt, [(s.text, s.finding_ids) for s in kept])
                keys.add(llm.prompt_key(model, judge.SYSTEM, asked))
    return keys


def marks(items: Sequence[Item], person_id: str) -> tuple[set[str], set[str], str]:
    """The person's random marks and everyone else's, from every subjects map among the files,
    and a sentence on what was found."""
    mine: set[str] = set()
    others: set[str] = set()
    maps = 0
    for item in items:
        if item.kind != SUBJECTS:
            continue
        try:
            entries = _list(_json(item.path), SUBJECTS)
        except UNREADABLE:
            continue  # the count below marks the file as not readable
        maps += 1
        for entry in entries:
            if isinstance(entry, dict) and entry.get("subject"):
                (mine if _theirs(entry, person_id) else others).add(str(entry["subject"]))
    plural = "s" if maps != 1 else ""
    if not maps:
        how = "no subjects map among the files, so no row could be matched by a random mark"
    elif not mine:
        how = f"no random mark for the person in {maps} subjects map{plural}"
    else:
        how = f"rows matched by the person's random mark from {maps} subjects map{plural}"
    return mine, others, how


def recording_keys(
    items: Sequence[Item], person_id: str, rules: Rules, safety_rules: SafetyRules
) -> tuple[set[str] | None, str]:
    """The keys of every prompt the person's data could have produced, for each model named in
    the recordings, and a sentence on how they were rebuilt. None when they could not be
    rebuilt, because none of the person's daily data was given."""
    recordings = [i for i in items if i.kind == RECORDING]
    if not recordings:
        return set(), ""
    per_file, unreadable = _observations(items, person_id)
    if not per_file:
        return None, (
            "none of the person's daily data was among the files, so no row could be matched by "
            "a prompt rebuilt from it"
        )
    # A recording may have been made from one file or from all of them together: rebuild both.
    sources = per_file + ([[o for rows in per_file for o in rows]] if len(per_file) > 1 else [])
    prompts: Prompted = {}
    for rows in sources:
        prompts |= _prompts(rows, person_id, rules, safety_rules)
    system = system_prompt(safety_rules)
    models = {row["model"] for item in recordings for row in _jsonl(item.path)}
    writers = {llm.prompt_key(m, system, p): (m, p) for m in models for p in prompts}
    judged = _judge_keys(recordings, writers, prompts, safety_rules)
    keys = set(writers) | judged
    where = (
        "1 daily file"
        if len(per_file) == 1
        else f"{len(per_file)} daily files, each alone and all together"
    )
    how = (
        f"rows matched against {len(prompts)} prompts rebuilt from the person's data in {where}, "
        f"and {len(judged)} judge prompt{'' if len(judged) == 1 else 's'} rebuilt from the "
        "recorded answers to them, "
        f"with rules version {rules.version} and safety rules version {safety_rules.version}"
    )
    if unreadable:
        how += f"; {unreadable} of the person's daily rows could not be read"
    return keys, how


def erase(
    person_id: str,
    paths: Sequence[str | Path],
    rules: Rules,
    safety_rules: SafetyRules,
    dry_run: bool = False,
) -> Erasure:
    """Remove `person_id` from every bodybaseline file under `paths`, then read each file again.
    With `dry_run`, only count what would be removed."""
    items = []
    for path in files(paths):
        kind, unit, reason = classify(path)
        items.append(Item(path, kind, reason, unit, before=store.sha256(path)))
    rebuilt, how = recording_keys(items, person_id, rules, safety_rules)
    if how:
        mine, others, by_mark = marks(items, person_id)
        how = f"{by_mark}; {how}"
    else:
        mine, others = set(), set()
    match = Match(frozenset(rebuilt or ()), frozenset(mine), frozenset(others))
    for item in items:
        if item.kind is None:
            continue
        try:
            item.found = count(item.path, item.kind, person_id, match)
        except UNREADABLE:
            item.kind, item.reason = None, f"cannot be read as {item.kind}"
    erasure = Erasure(person_id, items, how, dry_run)
    if dry_run:
        return erasure

    # One file that cannot be changed does not stop the others; the receipt says which.
    for item in items:
        if item.kind is not None and item.found:
            try:
                remove(item.path, item.kind, person_id, match)
            except UNREADABLE as exc:
                item.error = f"could not be changed ({type(exc).__name__})"
    for item in items:
        if item.kind is None:
            continue
        if not item.path.exists():
            item.left, item.after = 0, None
            continue
        try:
            item.after = store.sha256(item.path)
            item.left = count(item.path, item.kind, person_id, match)
            if item.kind == RECORDING:
                rows = _jsonl(item.path)
                item.someone_elses = sum(1 for row in rows if match.someone_elses(row))
                item.unattributed = len(rows) - item.left - item.someone_elses
                if rebuilt is None and item.unattributed and not item.left:
                    item.left = None  # rows without a known mark, and no prompt to match them
        except UNREADABLE:
            item.left = None
    return erasure


def write_receipt(erasure: Erasure, path: str | Path) -> None:
    text = json.dumps(erasure.as_dict(), indent=1, ensure_ascii=False) + "\n"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
