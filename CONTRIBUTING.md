# Contributing

The project grows one milestone at a time, in the order of [ROADMAP.md](ROADMAP.md). Every change meets this bar before it is merged.

A security problem is reported privately, as [SECURITY.md](SECURITY.md) describes, not in a public issue.

## Code

- Python 3.12 or later, standard library first. A new runtime dependency is justified in `docs/adr/`.
- Type hints throughout, small functions, docstrings where the reason is not obvious.
- Behaviour a user can see is documented in README.md in the same change that adds it.

## Tests

- `pytest -q` passes offline. No test touches the network: use fake transports, synthetic people or recorded answers.
- New behaviour comes with tests for its edge cases and at least one end-to-end path.
- `ruff check .` and `ruff format --check .` pass.
- A milestone is done when it has also been run the way a user would run it, not only through unit tests.

## Numbers

- Every number in the docs comes from a command in this repository that was actually run. The text states the date, the command, the data and the machine.
- False alarms are reported next to detections, always. A detection rate without its false-alarm rate is not reported.
- Nothing is estimated or invented. What was not measured is listed as a limit.

## LLM calls

- Code that calls a model goes through `bodybaseline/llm.py` and has a record and replay mode. Demos and tests run on recorded answers.
- Every quality figure for a model names the model, the date and the data it was measured on.

## Health data and safety

- This is not a medical device. No output diagnoses, names a medication or gives a dose, and the README says so at the top.
- Test and demo data are synthetic, made by the project's own generator. Real personal health data is never committed, logged, or sent to a model by tests or demos.
- Clinical thresholds are never hidden in code. They live in the rules file, and each one cites its source or is marked as a placeholder for a health professional to set.
- Every finding carries the data points behind it. Every sentence of advice cites a finding; a sentence that does not is removed.
- A red flag always produces the fixed "talk to a doctor" message. A model is never asked to handle it.

## Data and safety

- Data is synthetic, generated from a fixed seed, or public with a licence that allows this use and credited.
- No personal data, secrets or credentials in the code, the tests or the history.

## Changes

- One milestone per change. Add an entry under "Unreleased" in CHANGELOG.md and tick the milestone in ROADMAP.md.
- Conventional commit messages: `feat: ...`, `fix: ...`, `test: ...`, `docs: ...`, `ci: ...`.
- Record a significant design decision in `docs/adr/NNNN-<decision>.md`, with these sections: Context, Decision, Alternatives considered, Consequences.

## Releases

1. On main, in one commit: set `version` in `pyproject.toml`, and for a final release move the "Unreleased" entries into a section `## [X.Y.Z] - YYYY-MM-DD` of `CHANGELOG.md`.
2. Check that they agree: `python scripts/release.py vX.Y.Z`.
3. Tag that commit and push the tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.

The release workflow then checks that the tagged commit is on main and that the tag, `pyproject.toml` and `CHANGELOG.md` agree. It builds the package once and tests it as CI does, then makes a GitHub release with the wheel, the source distribution and the changelog section as notes. A tag such as `vX.Y.Zrc1` makes a pre-release, with the "Unreleased" section as notes.

Publishing to PyPI is off. It runs only for a final release, when the repository variable `PUBLISH_TO_PYPI` is `true` and PyPI trusts this workflow through its `pypi` environment (trusted publishing, with no token stored).
