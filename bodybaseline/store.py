"""Changing a file in one step: a crash leaves the old file or the new one, never half of each."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import shutil
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path


def replace(path: Path, text: str, check: Callable[[Path], None] | None = None) -> None:
    """Write `text` over `path` in one step, keeping its permissions. `check`, when given, reads
    the new file before it takes the old one's place, and stops the change by raising."""
    temporary = path.with_name(f".{path.stem}.writing{path.suffix}")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        shutil.copymode(path, temporary)
        if check is not None:
            check(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def rewrite_csv(
    path: Path,
    drop: Callable[[dict[str, str]], bool],
    add: Iterable[Sequence[str]] = (),
    check: Callable[[Path], None] | None = None,
) -> None:
    """Write the CSV again without the rows `drop` picks and with the rows `add` at the end,
    keeping the header, the other rows as they were and the line ending."""
    raw = path.read_bytes()
    ending = "\r\n" if b"\r\n" in raw else "\n"
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""))
    header = next(reader)
    names = [h.strip() for h in header]
    rows = [r for r in reader if not drop(dict(zip(names, r, strict=False)))]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator=ending)
    writer.writerow(header)
    writer.writerows(rows)
    writer.writerows(add)
    replace(path, buffer.getvalue(), check)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
