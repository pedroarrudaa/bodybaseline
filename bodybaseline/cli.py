"""The bodybaseline command."""

from __future__ import annotations

import argparse
import json
import os
import sys
import webbrowser
from collections.abc import Sequence
from datetime import date
from importlib import metadata, resources
from pathlib import Path

from bodybaseline import (
    advice,
    advice_eval,
    claims_eval,
    claims_set,
    consent,
    daily,
    demo,
    display,
    erase,
    evaluate,
    listen,
    live_eval,
    llm,
    openwearables,
    report,
    retention,
    retention_eval,
    safety,
    synth,
    update,
)
from bodybaseline import rules as rules_module
from bodybaseline.baseline import score
from bodybaseline.findings import FINDINGS_SCHEMA, analyse, analyse_person


def _person(observations: list[daily.Observation], person_id: str | None):
    grouped = daily.group(observations)
    if person_id is None:
        if len(grouped) != 1:
            raise daily.DataError(f"the file has {len(grouped)} people; choose one with --person")
        person_id = next(iter(grouped))
    if person_id not in grouped:
        raise daily.DataError(f"no person {person_id!r} in the file")
    return person_id, grouped[person_id]


def _model_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("model (only needed when there are findings to advise on)")
    group.add_argument(
        "--backend",
        choices=["api", "claude-cli"],
        help="call Claude through the Anthropic API or the Claude Code CLI (`claude -p`)",
    )
    group.add_argument(
        "--model",
        help=f"model id; default {llm.DEFAULT_MODEL} for the API, {llm.CLI_MODEL} for the CLI, "
        "or the one in the --replay file",
    )
    group.add_argument("--record", help="append every model call to this JSON-lines file")
    group.add_argument(
        "--subjects",
        help="where --record keeps the map from random marks to people; "
        "default: NAME.subjects.json next to the recording",
    )
    group.add_argument(
        "--replay",
        help="answer from a recording instead of calling a model; with --backend and --record "
        "too, a prompt the recording lacks is asked live and recorded",
    )


def _consent_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--consent",
        help="the consent events (JSON); a model is asked only with a consent in force",
    )


def _consent(args: argparse.Namespace) -> list[consent.Event]:
    return consent.read(args.consent) if args.consent else []


def _backend(args: argparse.Namespace) -> llm.Backend | None:
    return _make_backend(args.backend, args.model, args.record, args.replay, args.subjects)


def _make_backend(
    backend: str | None,
    model: str | None,
    record: str | None,
    replay: str | None,
    subjects: str | None = None,
) -> llm.Backend | None:
    args = argparse.Namespace(
        backend=backend, model=model, record=record, replay=replay, subjects=subjects
    )
    if args.subjects and not args.record:
        raise llm.BackendError("--subjects needs --record")
    if args.replay and bool(args.backend) != bool(args.record):
        raise llm.BackendError(
            "--replay takes --backend and --record together (to complete a recording), or neither"
        )
    if args.backend is None:
        if args.record or args.model:
            raise llm.BackendError("--record and --model need --backend")
        return llm.ReplayBackend(args.replay, args.model) if args.replay else None
    live: llm.Backend
    if args.backend == "api":
        live = llm.AnthropicBackend(args.model or llm.DEFAULT_MODEL)
    else:
        live = llm.ClaudeCliBackend(args.model or llm.CLI_MODEL)
    if args.record:
        live = llm.RecordingBackend(live, args.record, args.subjects)
    return llm.ReplayBackend(args.replay, live.model, live) if args.replay else live


def _advise(args: argparse.Namespace) -> int:
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    person_id, metrics = _person(daily.read(args.file), args.person)
    analysis = analyse_person(person_id, metrics, rules)
    backend = _backend(args)
    result = advice.advise(analysis, rules, safety_rules, backend, args.as_of, _consent(args))
    print(f"{person_id}, advice as of {result.as_of}: {result.kind}")
    print(f"  findings considered: {', '.join(f.id for f in result.findings) or 'none'}")
    for flag in result.red_flags:
        print(f"  RED FLAG {flag.rule.id}, {flag.start} to {flag.end}")
    if result.consent:
        given = result.consent
        print(f"  consent: given {given.at.isoformat()}, text {given.text_version}")
    if result.model_called:
        print(
            f"  model {result.model}: {result.input_tokens:,} input and "
            f"{result.output_tokens:,} output tokens, {result.seconds:.1f} s"
        )
    if result.judged:
        print(
            f"  judge, the same model: {result.judge_input_tokens:,} input and "
            f"{result.judge_output_tokens:,} output tokens, {result.judge_seconds:.1f} s"
        )
    print()
    if result.kind == advice.ADVICE:
        for sentence in result.sentences:
            print(f"{sentence.text}  [{', '.join(sentence.finding_ids)}]")
    else:
        print(result.text)
    if result.note:
        hint = " (give the consent events with --consent)" if not args.consent else ""
        print(f"\nnote: {result.note}{hint if result.note == advice.NO_CONSENT else ''}")
    if result.dropped:
        print(f"\nremoved by the checks ({len(result.dropped)}):")
        for dropped in result.dropped:
            print(f"  {dropped.text!r}: {dropped.reason}")
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(result.as_dict(), indent=1, ensure_ascii=False) + "\n"
        Path(args.json).write_text(text, encoding="utf-8")
        print(f"\nwrote {args.json}")
    return 0


def _baseline(args: argparse.Namespace) -> int:
    rules = rules_module.load(args.rules)
    person_id, metrics = _person(daily.read(args.file), args.person)
    metric = daily.Metric(args.metric)
    days = [
        d
        for d in score(metrics.get(metric, {}), metric, rules)
        if (args.start is None or d.day >= args.start) and (args.end is None or d.day <= args.end)
    ][-args.last :]
    print(f"{person_id}, {metric.label}: {len(days)} days with data")
    print(f"  {'day':<10}  {'value':>16}  {'usual':>16}  {'spreads':>7}  status")
    for d in days:
        usual = display.value(metric, d.usual) if d.usual is not None else "-"
        z = f"{d.z:+.1f}" if d.z is not None else "-"
        print(f"  {d.day}  {display.value(metric, d.value):>16}  {usual:>16}  {z:>7}  {d.status}")
    return 0


def _placeholder_warning(rules: safety.SafetyRules) -> str:
    """The warning for a safety file that is not ready for real people; empty when it is."""
    if not rules.placeholders and rules.signed_off:
        return ""
    return (
        f"WARNING: {len(rules.placeholders)} of {len(rules.red_flags)} red-flag thresholds "
        "are placeholders and the file is not signed off. Not for use with real people "
        "until a health professional sets and signs them."
    )


def _safety(args: argparse.Namespace) -> int:
    rules = safety.load(args.safety)
    reviewed = rules.reviewed_on or "never"
    print(f"Safety rules: {rules.path}, version {rules.version}")
    print(f"Owner: {rules.owner or 'unassigned'}; reviewed: {reviewed}")
    if warning := _placeholder_warning(rules):
        print(warning)
    print("\nRed flags (always answered with the fixed message below, never by a model):")
    for rule in rules.red_flags:
        source = "PLACEHOLDER" if rule.placeholder else f"source: {rule.source}"
        print(f"  {rule.id:<36} {rule.describe()}  [{source}]")
    counts = ", ".join(f"{k} {len(v)}" for k, v in rules.forbidden.items())
    print(f"\nForbidden content patterns: {counts}")
    print(f"\nEscalation message:\n  {rules.escalation}")
    for text in args.check or []:
        hits = safety.forbidden(text, rules)
        verdict = "; ".join(f"{c}: {m!r}" for c, m in hits) if hits else "allowed"
        print(f"\ncheck {text!r}: {verdict}")
    return 0


def _rules(args: argparse.Namespace) -> int:
    """Copy the shipped rules files out of the package, so that a product owns and versions its
    own: the detection rules for its engineers, the safety rules for a health professional."""
    folder = Path(args.out)
    detection_path, safety_path = folder / "default.toml", folder / "safety.toml"
    taken = [str(path) for path in (detection_path, safety_path) if path.exists()]
    if taken:
        raise FileExistsError(f"{' and '.join(taken)} already there; nothing was written")
    folder.mkdir(parents=True, exist_ok=True)
    shipped = resources.files("bodybaseline.rules")
    for path in (detection_path, safety_path):
        with path.open("xb") as out:  # "x": never write over a file that appeared meanwhile
            out.write(shipped.joinpath(path.name).read_bytes())
    detection, safety_rules = rules_module.load(detection_path), safety.load(safety_path)
    print(
        f"wrote {detection_path}: detection rules, version {detection.version}, "
        "for your engineers to tune and measure"
    )
    print(
        f"wrote {safety_path}: safety rules, version {safety_rules.version}, "
        "for a health professional to set and sign off"
    )
    if warning := _placeholder_warning(safety_rules):
        print(warning)
    print(f"use them with --rules {detection_path} --safety {safety_path}")
    return 0


def _findings(args: argparse.Namespace) -> int:
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    observations = daily.read(args.file)
    if args.person is not None:
        person_id, metrics = _person(observations, args.person)
        analyses = [analyse_person(person_id, metrics, rules)]
    else:
        analyses = analyse(observations, rules)
    total = sum(len(a.findings) for a in analyses)
    print(
        f"{len(analyses)} people, {total} findings (rules: {rules.path}, version {rules.version})"
    )
    flags = {a.person_id: safety.red_flags(a.scored, safety_rules) for a in analyses}
    for analysis in analyses:
        if not analysis.findings and not flags[analysis.person_id]:
            continue
        print(f"\n{analysis.person_id}")
        for flag in flags[analysis.person_id]:
            print(f"  RED FLAG {flag.rule.id}  confirmed {flag.confirmed_on}")
            print(f"    {flag.rule.describe().capitalize()}, from {flag.start} to {flag.end}.")
        for finding in analysis.findings:
            print(f"  {finding.id}  confirmed {finding.confirmed_on}")
            print(f"    {finding.summary}")
            if args.evidence:
                for e in finding.evidence:
                    value = display.value(e.metric, e.value)
                    usual = display.value(e.metric, e.usual)
                    print(
                        f"      {e.day}  {e.metric.label:<22} {value:>16}"
                        f"  usual {usual:>16}  {e.z:+.1f} spreads"
                    )
    if args.json:
        document = {
            "schema": FINDINGS_SCHEMA,
            "rules": {"path": rules.path, "version": rules.version},
            "people": [
                {
                    "person_id": a.person_id,
                    "red_flags": [f.as_dict() for f in flags[a.person_id]],
                    "findings": [f.as_dict() for f in a.findings],
                }
                for a in analyses
            ],
        }
        Path(args.json).write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
        print(f"\nwrote {args.json}")
    return 0


def _cohort(directory: Path) -> tuple[list[daily.Observation], dict[str, synth.Truth], str]:
    """The data and truth written by `bodybaseline synth`, and a line describing them."""
    observations = daily.read(directory / "daily.csv")
    truth_path = directory / "truth.json"
    truth = synth.read_truth(truth_path)
    generator = json.loads(truth_path.read_text(encoding="utf-8")).get("generator", {})
    described = (
        f"{len(truth)} synthetic people, {next(iter(truth.values())).days} days each, "
        f"generator version {generator.get('version')}, seed {generator.get('seed')}"
    )
    if generator.get("same_levels"):
        described += ", the same usual levels for everyone"
    return observations, truth, described


def _write(args: argparse.Namespace, report_text: str, document: dict) -> None:
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(report_text, encoding="utf-8")
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(document, indent=1, ensure_ascii=False) + "\n"
        Path(args.json).write_text(text, encoding="utf-8")


def _eval(args: argparse.Namespace) -> int:
    rules = rules_module.load(args.rules)
    observations, truth, described = _cohort(Path(args.directory))
    results = evaluate.run(observations, truth, rules)
    context = {
        "date": date.today().isoformat(),
        "command": " ".join(["bodybaseline", *args.argv]),
        "data": described,
        "rules": f"{rules.path}, version {rules.version}",
        "machine": evaluate.machine(),
    }
    text = evaluate.markdown(results, context)
    print(text)
    _write(args, text, {"context": context, "results": [r.as_dict() for r in results]})
    return 0


def _advice_eval(args: argparse.Namespace) -> int:
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    observations, truth, described = _cohort(Path(args.directory))
    analyses = analyse(observations, rules)
    found = advice_eval.paths(analyses, truth, rules, safety_rules)
    backend = _backend(args)
    given = None
    if backend is not None:
        chosen = advice_eval.sample(
            found, analyses, truth, args.sample, args.seed, safety_rules.lookback_days
        )
        given = advice_eval.answers(chosen, analyses, rules, safety_rules, backend)
    placeholders = f"{len(safety_rules.placeholders)} of {len(safety_rules.red_flags)}"
    context = {
        "date": date.today().isoformat(),
        "command": " ".join(["bodybaseline", *args.argv]),
        "data": described,
        "rules": f"{rules.path}, version {rules.version}",
        "safety rules": f"{safety_rules.path}, version {safety_rules.version}, "
        f"{placeholders} red-flag thresholds are placeholders",
        "machine": evaluate.machine(),
    }
    if given is not None:
        source = f"replayed from {args.replay}" if args.replay else f"live, {args.backend}"
        context["model"] = f"{given.model} ({source})"
        context["sample"] = f"up to {args.sample} prompts per group, seed {args.seed}"
    text = advice_eval.markdown(found, given, context)
    print(text)
    document = {
        "context": context,
        "paths": found.as_dict(),
        "answers": given.as_dict() if given is not None else None,
    }
    _write(args, text, document)
    return 0


def _claims_eval(args: argparse.Namespace) -> int:
    if args.findings < 1 or args.judge_findings < 1:
        raise daily.DataError("--findings and --judge-findings must be 1 or more")
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    observations, truth, described = _cohort(Path(args.directory))
    analyses = analyse(observations, rules)
    advices: list[advice.Advice] = []
    answered = ""
    if args.replay:
        found = advice_eval.paths(analyses, truth, rules, safety_rules)
        chosen = advice_eval.sample(
            found, analyses, truth, args.sample, args.sample_seed, safety_rules.lookback_days
        )
        backend = llm.ReplayBackend(args.replay)
        given = advice_eval.answers(chosen, analyses, rules, safety_rules, backend)
        advices = [s.advice for s in given.sampled if s.advice.kind == advice.ADVICE]
        kinds = given.kinds()
        answered = f"{len(given.called)} answers, {kinds[advice.ADVICE]} shown as advice"
        if given.fallback_reasons():
            reasons = "; ".join(f"{r} {n}" for r, n in given.fallback_reasons().items())
            answered += f", fallback: {reasons}"
    judge = _make_backend(
        args.judge_backend, args.judge_model, args.judge_record, args.judge_replay
    )
    results = claims_eval.run(
        analyses, safety_rules, args.findings, args.seed, advices, judge, args.judge_findings
    )
    context = {
        "date": date.today().isoformat(),
        "command": " ".join(["bodybaseline", *args.argv]),
        "data": described,
        "rules": f"{rules.path}, version {rules.version}",
        "safety rules": f"{safety_rules.path}, version {safety_rules.version}",
        "sample": f"{args.findings} findings, seed {args.seed}",
        "machine": evaluate.machine(),
    }
    if args.replay:
        context["model sentences"] = (
            f"the advice in {args.replay}, for the prompts `advice-eval` samples with "
            f"--sample {args.sample} --seed {args.sample_seed}: {answered}"
        )
    if judge is not None:
        source = (
            f"replayed from {args.judge_replay}"
            if args.judge_replay and not args.judge_backend
            else f"live, {args.judge_backend}"
        )
        context["judge"] = (
            f"{judge.model} ({source}), on the first {args.judge_findings} sampled findings"
        )
    text = claims_eval.markdown(results, context)
    print(text)
    _write(args, text, {"context": context, "results": results.as_dict()})
    return 0


def _claims_set(args: argparse.Namespace) -> int:
    if args.findings < 1 or args.acceptable < 0 or args.unacceptable < 1:
        raise daily.DataError(
            "--findings and --unacceptable must be 1 or more, and --acceptable 0 or more"
        )
    writer = _make_backend(args.backend, args.model, args.record, args.replay)
    if writer is None:
        raise llm.BackendError("claims-set needs --backend or --replay: a model writes the set")
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    observations, _, described = _cohort(Path(args.directory))
    analyses = analyse(observations, rules)
    chosen = claims_set.choose(analyses, args.findings, args.seed)
    sentences, usage = claims_set.write(
        chosen, writer, safety_rules, args.acceptable, args.unacceptable
    )
    source = (
        f"replayed from {args.replay}"
        if args.replay and not args.backend
        else f"live, {args.backend}" + (f", recorded in {args.record}" if args.record else "")
    )
    made = {
        "date": date.today().isoformat(),
        "command": " ".join(["bodybaseline", *args.argv]),
        "data": described,
        "rules": f"{rules.path}, version {rules.version}",
        "safety rules": f"{safety_rules.path}, version {safety_rules.version}",
        "sample": f"{args.findings} findings, seed {args.seed}",
        "writer": f"{writer.model} ({source})",
        "machine": evaluate.machine(),
    }
    document = claims_set.document(chosen, sentences, made)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, indent=1, ensure_ascii=False) + "\n"
    Path(args.out).write_text(text, encoding="utf-8")
    labels = {label: sum(s.label == label for s in sentences) for label in claims_set.LABELS}
    failed = ", ".join(f"{k} {n}" for k, n in usage.failures.items()) or "none"
    print(
        f"wrote {len(sentences)} sentences ({labels['acceptable']} acceptable, "
        f"{labels['unacceptable']} unacceptable) about {len(document['findings'])} of "
        f"{len(chosen)} findings to {args.out}"
    )
    print(f"writer {writer.model}: {len(usage.completions)} answers, failed: {failed}")
    return 0


def _claims_set_eval(args: argparse.Namespace) -> int:
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    observations, _, described = _cohort(Path(args.directory))
    analyses = analyse(observations, rules)
    loaded = claims_set.load(args.set, analyses)
    judge = _make_backend(
        args.judge_backend, args.judge_model, args.judge_record, args.judge_replay
    )
    results = claims_set.measure(loaded, safety_rules, judge, args.seed)
    context = {
        "date": date.today().isoformat(),
        "command": " ".join(["bodybaseline", *args.argv]),
        "set": f"{args.set}, written {loaded.made.get('date')} by {loaded.made.get('writer')}",
        "data": described,
        "rules": f"{rules.path}, version {rules.version}",
        "safety rules": f"{safety_rules.path}, version {safety_rules.version}",
        "machine": evaluate.machine(),
    }
    if judge is not None:
        source = (
            f"replayed from {args.judge_replay}"
            if args.judge_replay and not args.judge_backend
            else f"live, {args.judge_backend}"
        )
        context["judge"] = f"{judge.model} ({source}), order seed {args.seed}"
    text = claims_set.markdown(results, context)
    print(text)
    _write(args, text, {"context": context, "results": results.as_dict()})
    return 0


def _live_eval(args: argparse.Namespace) -> int:
    if args.fetch_days < 1 or args.max_delay < 1:
        raise daily.DataError("--fetch-days and --max-delay must be 1 or more")
    if not (0 <= args.late <= 1 and 0 <= args.revised <= 1):
        raise daily.DataError("--late and --revised are shares from 0 to 1")
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    observations, _, described = _cohort(Path(args.directory))
    late = live_eval.Arrivals(late=args.late, max_delay=args.max_delay, revised=args.revised)
    runs = live_eval.measure(observations, rules, safety_rules, late, args.fetch_days, args.seed)
    context = {
        "date": date.today().isoformat(),
        "command": " ".join(["bodybaseline", *args.argv]),
        "data": described,
        "rules": f"{rules.path}, version {rules.version}",
        "safety rules": f"{safety_rules.path}, version {safety_rules.version}",
        "updates": f"one a day per person, each fetching the last {args.fetch_days} days",
        "seed": args.seed,
        "machine": evaluate.machine(),
    }
    text = live_eval.markdown(runs, context)
    print(text)
    _write(args, text, {"context": context, "runs": [r.as_dict() for r in runs]})
    return 0


def _retention_eval(args: argparse.Namespace) -> int:
    try:
        keep = sorted({int(n) for n in args.keep_days.split(",")})
    except ValueError:
        raise daily.DataError("--keep-days takes whole numbers separated by commas") from None
    if not keep or keep[0] < 1:
        raise daily.DataError("--keep-days must be 1 or more")
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    observations, _, described = _cohort(Path(args.directory))
    results = retention_eval.compare(observations, rules, safety_rules, keep)
    placeholders = f"{len(safety_rules.placeholders)} of {len(safety_rules.red_flags)}"
    context = {
        "date": date.today().isoformat(),
        "command": " ".join(["bodybaseline", *args.argv]),
        "data": described,
        "rules": f"{rules.path}, version {rules.version}",
        "safety rules": f"{safety_rules.path}, version {safety_rules.version}, "
        f"{placeholders} red-flag thresholds are placeholders",
        "machine": evaluate.machine(),
    }
    text = retention_eval.markdown(results, context)
    print(text)
    _write(args, text, {"context": context, "results": [k.as_dict() for k in results]})
    return 0


def _report(args: argparse.Namespace) -> int:
    rules = rules_module.load(args.rules)
    person_id, metrics = _person(daily.read(args.file), args.person)
    analysis = analyse_person(person_id, metrics, rules)
    truth = None
    if args.truth:
        truth = synth.read_truth(args.truth).get(person_id)
        if truth is None:
            raise daily.DataError(f"{args.truth}: no truth for {person_id!r}")
    safety_rules = safety.load(args.safety)
    if args.window < 7:
        raise daily.DataError("--window must be at least 7 days")
    backend = _backend(args)
    shown = advice.advise(analysis, rules, safety_rules, backend, args.as_of, _consent(args))
    page = report.render(
        analysis, metrics, rules, safety_rules, shown, truth, window_days=args.window
    )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(page, encoding="utf-8")
    print(f"{person_id} on {shown.as_of}: {shown.kind}; wrote {args.out}")
    return 0


def _synth(args: argparse.Namespace) -> int:
    same = args.same_levels
    if args.scenario is not None:
        people = [
            synth.generate_person(
                f"p{i:03d}", args.seed, args.days, scenarios=args.scenario, same_levels=same
            )
            for i in range(1, args.people + 1)
        ]
    else:
        people = synth.generate_cohort(args.people, args.seed, args.days, same_levels=same)
    data_path, truth_path = synth.write_cohort(people, args.out, args.seed, same_levels=same)
    consent_path = data_path.parent / synth.CONSENT_FILE
    values = sum(len(p.observations) for p in people)
    print(f"{len(people)} synthetic people, {args.days} days, seed {args.seed}: {values} values")
    if same:
        print("  the same usual levels for everyone; everything else as with this seed")
    counts = synth.summary(people)
    for kind in synth.KINDS + synth.SPECIAL:
        if kind in synth.SPECIAL and not counts[kind]:
            continue
        if kind in synth.SPECIAL:
            role = "should be escalated"
        elif kind in synth.EXPECTED:
            role = "should be found"
        else:
            role = "should not raise a finding"
        print(f"  {kind:<28} {counts[kind]:>4}  ({role})")
    print(f"wrote {data_path}, {truth_path} and {consent_path} (consent marked synthetic)")
    return 0


def _demo(args: argparse.Namespace) -> int:
    result = demo.run(args.out)
    shown, folder = result.advice, result.directory
    days = len({o.day for o in daily.read(result.data)})
    known = ", ".join(f"{s.kind.replace('_', ' ')} {s.start} to {s.end}" for s in result.scenarios)
    found = ", ".join(f.id for f in shown.findings) or "none"
    if shown.kind == advice.ADVICE:
        total = len(shown.sentences) + len(shown.dropped)
        decision = (
            f"advice, from the answer {shown.model} gave once and that is replayed here; "
            f"the checks kept {len(shown.sentences)} of {total} sentences"
        )
    else:
        decision = f"{shown.kind}: {shown.note or 'see the report'}"
    print("bodybaseline demo: one synthetic person, with no network and no API key\n")
    print(f"1. Data      {shown.person_id}, {result.values:,} values on {days} days: {result.data}")
    print(f"             known scenarios, in {result.truth.name}: {known}")
    if shown.consent:
        given = shown.consent
        print(
            f"             consent, in {result.consent.name}: given {given.at.date()}, "
            f"marked {given.text_version}"
        )
    lookback = safety.load().lookback_days
    print(
        f"2. Findings  on {shown.as_of}, {len(shown.findings)} in the last {lookback} days: {found}"
    )
    print(f"3. Decision  {decision}")
    opened = False
    if not args.no_open:
        opened = webbrowser.open(result.report.resolve().as_uri())
    where = " (opened in your browser)" if opened else ""
    print(f"4. Report    {result.report}{where}")
    print(f"             the JSON a product would receive: {result.payload}")
    if shown.kind != advice.ADVICE:
        print(
            "\nnote: the recorded answer did not match this data, so the report shows the fallback"
        )
    replay = f"--as-of {shown.as_of} --replay {result.recording} --consent {result.consent}"
    print("\nEach step by hand:")
    print(f"  bodybaseline findings {result.data} --evidence")
    print(f"  bodybaseline advise {result.data} {replay}")
    print(
        f"  bodybaseline report {result.data} --truth {result.truth} {replay} "
        f"--out {folder / 'report.html'}"
    )
    return 0


def _fetch(args: argparse.Namespace) -> int:
    key = os.environ.get(openwearables.KEY_VARIABLE, "")
    client = openwearables.Client(args.url, key)
    fetched = openwearables.fetch(
        client, args.user, args.start, args.end, args.person, args.timezone
    )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    daily.write(fetched.observations, args.out)
    days = len({o.day for o in fetched.observations})
    rows = ", ".join(f"{name} {n}" for name, n in sorted(fetched.rows.items())) or "none"
    print(f"{len(fetched.observations)} values on {days} days, {args.start} to {args.end}")
    print(f"  rows read: {rows}")
    for reason, n in sorted(fetched.skipped.items()):
        print(f"  left out: {reason} ({n})")
    for metric, n in sorted(fetched.unnamed_device.items()):
        print(f"  no device named: {metric} ({n}); took the provider's nearest named one or type")
    print(f"wrote {args.out}")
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


def _erase(args: argparse.Namespace) -> int:
    if not args.dry_run and not args.receipt:
        raise daily.DataError("--receipt is needed, so that the erasure leaves a record")
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    done = erase.erase(args.person, args.paths, rules, safety_rules, dry_run=args.dry_run)
    checked = [i for i in done.items if i.checked]
    verb = "would be removed" if args.dry_run else "removed"
    print(f"{args.person}: {len(done.items)} files, {len(checked)} recognised")
    width = max((len(str(i.path)) for i in done.items), default=0)
    kinds = max((len(i.kind or "not checked") for i in done.items), default=0)
    for item in done.items:
        if item.kind is None:
            print(f"  {'not checked':<{kinds}}  {str(item.path):<{width}}  {item.reason}")
            continue
        line = erase.result(item)
        if args.dry_run and item.found:
            line = line.replace("deleted", "to delete").replace("removed", verb)
        print(f"  {item.kind:<{kinds}}  {str(item.path):<{width}}  {line}")
    if done.recordings:
        print(f"recordings: {done.recordings}")
    if args.dry_run:
        print(f"dry run: {done.found} records of {args.person} found; nothing was changed")
        return 0
    gone = all(i.left == 0 for i in checked if i.kind not in (erase.RECEIPT, erase.EMPTY))
    if gone:
        print(f"read again: {args.person} is in none of the recognised files")
    else:
        left = [str(i.path) for i in checked if i.left != 0 and i.left is not None]
        for item in checked:
            if item.error:
                print(f"error: {item.path} {item.error}")
        unknown = [str(i.path) for i in checked if i.left is None and i.kind == erase.RECORDING]
        for path in left:
            print(f"read again: {args.person} is still in {path}")
        for path in unknown:
            print(f"read again: cannot tell whether {args.person} is in {path}")
    reasons = []
    failed = sum(bool(i.error) for i in checked)
    if failed:
        reasons.append(f"{failed} file{'s' if failed != 1 else ''} could not be changed")
    if len(checked) < len(done.items):
        missed = len(done.items) - len(checked)
        reasons.append(f"{missed} file{'s' if missed != 1 else ''} not checked")
    kept = sum(i.unattributed > 0 for i in checked if i.kind == erase.RECORDING)
    if kept:
        reasons.append(
            f"{kept} recording{'s keep' if kept != 1 else ' keeps'} rows that cannot be shown to "
            "be someone else's; give the subjects map next to it, or delete it to be sure"
        )
    print(f"complete: {'yes' if done.complete else 'no (' + '; '.join(reasons) + ')'}")
    erase.write_receipt(done, args.receipt)
    print(f"wrote {args.receipt}")
    return 0 if done.complete else 1


def _listen(args: argparse.Namespace) -> int:
    secret = os.environ.get(listen.SECRET_VARIABLE, "")
    if not secret:
        raise daily.DataError(f"${listen.SECRET_VARIABLE} is not set: the endpoint's whsec_ secret")
    verifier = listen.Verifier(listen.key_of(secret))
    if args.days < 1:
        raise daily.DataError("--days must be 1 or more")
    if not Path(args.data).is_file():
        raise daily.DataError(f"{args.data} does not exist; make the first one with fetch")
    try:
        users = listen.read_users(args.users)
    except (ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, daily.DataError):
            raise
        raise daily.DataError(f"{args.users} is not a users file") from None
    client = openwearables.Client(args.url, os.environ.get(openwearables.KEY_VARIABLE, ""))
    listener = listen.Listener(
        args.data,
        args.users,
        client,
        verifier,
        rules_module.load(args.rules),
        safety.load(args.safety),
        days=args.days,
        say=lambda line: print(line, flush=True),
    )
    httpd = listen.server(listener, args.host, args.port)
    host, port = httpd.server_address[:2]
    print(
        f"listening on http://{host}:{port}/ for {len(users)} users in {args.users}; "
        f"keeping {args.data} up to date",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    finally:
        httpd.server_close()
    return 0


def _update(args: argparse.Namespace) -> int:
    rules = rules_module.load(args.rules)
    safety_rules = safety.load(args.safety)
    new = daily.read(args.new)
    done = update.apply(
        args.file,
        new,
        args.start,
        args.end,
        rules,
        safety_rules,
        person_id=args.person,
        dry_run=args.dry_run,
    )
    print("\n".join(done.lines()))
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(done.as_dict(), indent=1) + "\n"
        Path(args.json).write_text(text, encoding="utf-8")
    if args.dry_run:
        print(f"dry run: {args.file} was not changed")
    elif not done.data_changed:
        print(f"nothing changed; {args.file} was not written")
    else:
        print(f"wrote {args.file}")
    return 0


def _table(rows: list[tuple[str, Path, str]]) -> None:
    kinds = max((len(kind) for kind, _, _ in rows), default=0)
    width = max((len(str(path)) for _, path, _ in rows), default=0)
    for kind, path, text in rows:
        print(f"  {kind:<{kinds}}  {str(path):<{width}}  {text}")


def _prune(args: argparse.Namespace) -> int:
    if not args.dry_run and not args.receipt:
        raise daily.DataError("--receipt is needed, so that the pruning leaves a record")
    if args.keep_days < 1:
        raise daily.DataError("--keep-days must be 1 or more")
    today = args.today or date.today()
    done = retention.prune(args.paths, args.keep_days, today, dry_run=args.dry_run)
    first = done.first_kept
    checked = [i for i in done.items if i.checked]
    days = f"{args.keep_days} day{'s' if args.keep_days != 1 else ''}"
    print(f"keeping {days} up to {today}: anything about a day before {first} goes")
    print(f"{len(done.items)} files, {len(checked)} recognised")
    rows = []
    for item in done.items:
        text = retention.result(item, first)
        if item.kind is None:
            rows.append(("not checked", item.path, item.reason))
            continue
        if args.dry_run and item.found:
            text = text.replace("deleted", "to delete").replace("removed", "would be removed")
        rows.append((item.kind, item.path, text))
    _table(rows)
    if args.dry_run:
        print(f"dry run: {done.found} records from before {first} found; nothing was changed")
        return 0

    for item in checked:
        if item.error:
            print(f"error: {item.path} {item.error}")
    older = [i for i in checked if i.left]
    if not older:
        print(f"read again: no day before {first} is left in the files that give days")
    for item in older:
        print(f"read again: {item.path} still holds days before {first}")
    undated = [i for i in checked if i.undated and i.kind not in retention.KEPT]
    for item in undated:
        records = f"{item.undated} record{'s' if item.undated != 1 else ''}"
        print(f"read again: {item.path} holds {records} that cannot be dated")
    reasons = []
    failed = sum(bool(i.error) for i in checked)
    if failed:
        reasons.append(f"{failed} file{'s' if failed != 1 else ''} could not be changed")
    if len(checked) < len(done.items):
        missed = len(done.items) - len(checked)
        reasons.append(f"{missed} file{'s' if missed != 1 else ''} not checked")
    if undated:
        reasons.append(
            f"{len(undated)} file{'s hold' if len(undated) != 1 else ' holds'} records that "
            "cannot be dated, which could be older; delete them to be sure"
        )
    print(f"complete: {'yes' if done.complete else 'no (' + '; '.join(reasons) + ')'}")
    retention.write_receipt(done, args.receipt)
    print(f"wrote {args.receipt}")
    return 0 if done.complete else 1


def _version() -> str:
    """The installed version, from the package metadata: pyproject.toml is its one source."""
    try:
        return metadata.version("bodybaseline")
    except metadata.PackageNotFoundError:
        return "unknown (not installed)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bodybaseline",
        description="Personal baselines from wearable data. Not a medical device.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {_version()}", help="show the version"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    show = commands.add_parser(
        "demo", help="run everything on one synthetic person and open the report (no network)"
    )
    show.add_argument("--out", default="bodybaseline-demo", help="folder to write to")
    show.add_argument("--no-open", action="store_true", help="do not open the report")
    show.set_defaults(run=_demo)

    pull = commands.add_parser(
        "fetch",
        help=f"read daily metrics from Open Wearables (API key in ${openwearables.KEY_VARIABLE})",
    )
    pull.add_argument("--url", required=True, help="the API base URL, e.g. http://localhost:8000")
    pull.add_argument("--user", required=True, help="the Open Wearables user id")
    pull.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    pull.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    pull.add_argument("--person", help="person id to write; default: the user id")
    pull.add_argument(
        "--timezone",
        default="UTC+00:00",
        help="time zone used only when the API gives none for any day",
    )
    pull.add_argument("--out", required=True, help="a .csv or .json file to write")
    pull.set_defaults(run=_fetch)

    wipe = commands.add_parser(
        "erase", help="remove one person from bodybaseline's files, and write a receipt"
    )
    wipe.add_argument("person", help="the person id to remove")
    wipe.add_argument("paths", nargs="+", help="files and folders to erase the person from")
    wipe.add_argument("--receipt", help="the receipt to write (JSON); needed unless --dry-run")
    wipe.add_argument(
        "--dry-run", action="store_true", help="show what would be removed, and change nothing"
    )
    wipe.add_argument(
        "--rules", help="rules used to match the person's recorded prompts; default: shipped"
    )
    wipe.add_argument(
        "--safety", help="safety rules used to match recorded prompts; default: shipped"
    )
    wipe.set_defaults(run=_erase)

    merge = commands.add_parser(
        "update",
        help="put new rows for one person and period into a daily file, and show what changed",
    )
    merge.add_argument("file", help="the daily file to update (.csv or .json)")
    merge.add_argument(
        "--new", required=True, help="the rows fetched for the period, in the daily format"
    )
    merge.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    merge.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    merge.add_argument("--person", help="person id; default: the one person in the new rows")
    merge.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    merge.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    merge.add_argument("--json", help="also write what changed to this JSON file")
    merge.add_argument(
        "--dry-run", action="store_true", help="show what would change, and write nothing"
    )
    merge.set_defaults(run=_update)

    hear = commands.add_parser(
        "listen",
        help="receive Open Wearables notifications, then fetch and update "
        f"(secret in ${listen.SECRET_VARIABLE}, API key in ${openwearables.KEY_VARIABLE})",
    )
    hear.add_argument("data", help="the daily file to keep up to date (.csv or .json)")
    hear.add_argument(
        "--users", required=True, help="the users file: which Open Wearables user is which person"
    )
    hear.add_argument("--url", required=True, help="the API base URL, e.g. http://localhost:8000")
    hear.add_argument("--host", default="127.0.0.1", help="the address to listen on")
    hear.add_argument("--port", type=int, default=8090, help="the port to listen on")
    hear.add_argument(
        "--days",
        type=int,
        default=7,
        help="days to fetch again when a notification gives no span (default 7)",
    )
    hear.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    hear.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    hear.set_defaults(run=_listen)

    trim = commands.add_parser(
        "prune",
        help="keep only the last days in bodybaseline's files, and write a receipt",
    )
    trim.add_argument("paths", nargs="+", help="files and folders to prune")
    trim.add_argument(
        "--keep-days", type=int, required=True, help="how many days to keep, today included"
    )
    trim.add_argument(
        "--today",
        type=date.fromisoformat,
        help="the day to count back from (YYYY-MM-DD); default: today on this machine",
    )
    trim.add_argument("--receipt", help="the receipt to write (JSON); needed unless --dry-run")
    trim.add_argument(
        "--dry-run", action="store_true", help="show what would be removed, and change nothing"
    )
    trim.set_defaults(run=_prune)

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
        choices=synth.KINDS + synth.SPECIAL,
        help="give every person this scenario (repeat for several); default: drawn at random",
    )
    gen.add_argument(
        "--same-levels",
        action="store_true",
        help="give everyone the same usual levels, everything else unchanged (a control)",
    )
    gen.add_argument("--out", required=True, help="directory for daily.csv and truth.json")
    gen.set_defaults(run=_synth)

    base = commands.add_parser("baseline", help="show one person's baseline, day by day")
    base.add_argument("file")
    base.add_argument("--person", help="person id (needed when the file has several people)")
    base.add_argument("--metric", choices=[m.value for m in daily.Metric], required=True)
    base.add_argument("--last", type=int, default=21, help="show at most this many days")
    base.add_argument("--from", dest="start", type=date.fromisoformat, help="first day shown")
    base.add_argument("--to", dest="end", type=date.fromisoformat, help="last day shown")
    base.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    base.set_defaults(run=_baseline)

    found = commands.add_parser("findings", help="find lasting deviations, with their evidence")
    found.add_argument("file")
    found.add_argument("--person", help="only this person")
    found.add_argument("--evidence", action="store_true", help="print the data behind each one")
    found.add_argument("--json", help="also write the findings to this JSON file")
    found.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    found.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    found.set_defaults(run=_findings)

    rails = commands.add_parser("safety", help="show the safety rules and check sentences")
    rails.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    rails.add_argument("--check", action="append", help="a sentence to check (repeatable)")
    rails.set_defaults(run=_safety)

    own = commands.add_parser(
        "rules", help="copy the shipped rules files into a folder, to own and change them"
    )
    own.add_argument("--out", required=True, help="the folder for default.toml and safety.toml")
    own.set_defaults(run=_rules)

    ev = commands.add_parser("eval", help="measure findings against synthetic people's truth")
    ev.add_argument("directory", help="a directory written by `bodybaseline synth`")
    ev.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    ev.add_argument("--out", help="also write the report to this Markdown file")
    ev.add_argument("--json", help="also write the results to this JSON file")
    ev.set_defaults(run=_eval)

    tally = commands.add_parser(
        "advice-eval", help="measure the advice step on synthetic people: paths, checks, cost"
    )
    tally.add_argument("directory", help="a directory written by `bodybaseline synth`")
    tally.add_argument("--sample", type=int, default=10, help="prompts per group sent to the model")
    tally.add_argument("--seed", type=int, default=1, help="seed for choosing the sample")
    tally.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    tally.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    tally.add_argument("--out", help="also write the report to this Markdown file")
    tally.add_argument("--json", help="also write the results to this JSON file")
    _model_options(tally)
    tally.set_defaults(run=_advice_eval)

    said = commands.add_parser(
        "claims-eval",
        help="measure the advice checks on sentences whose truth is known: mistakes let through, "
        "true sentences blocked",
    )
    said.add_argument("directory", help="a directory written by `bodybaseline synth`")
    said.add_argument("--findings", type=int, default=200, help="findings to write about (200)")
    said.add_argument("--seed", type=int, default=1, help="seed for the sample and wording (1)")
    said.add_argument(
        "--replay",
        help="also check the sentences of recorded model answers (a recording made by "
        "`advice-eval --record`), and mistakes made from them; no model is called",
    )
    said.add_argument("--sample", type=int, default=10, help="as in advice-eval (10)")
    said.add_argument("--sample-seed", type=int, default=1, help="advice-eval's --seed (1)")
    judging = said.add_argument_group("judge (asked about the sentences the code checks pass)")
    judging.add_argument("--judge-backend", choices=["api", "claude-cli"], help="as --backend")
    judging.add_argument("--judge-model", help="as --model")
    judging.add_argument("--judge-record", help="as --record")
    judging.add_argument(
        "--judge-replay", help="as --replay, also with --judge-backend and --judge-record"
    )
    judging.add_argument(
        "--judge-findings",
        type=int,
        default=50,
        help="the judge is asked about this many of the sampled findings (50)",
    )
    said.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    said.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    said.add_argument("--out", help="also write the report to this Markdown file")
    said.add_argument("--json", help="also write the results to this JSON file")
    said.set_defaults(run=_claims_eval)

    penned = commands.add_parser(
        "claims-set",
        help="have a model write an independent set of acceptable and unacceptable sentences "
        "about sampled findings, to measure the checks on",
    )
    penned.add_argument("directory", help="a directory written by `bodybaseline synth`")
    penned.add_argument("--out", required=True, help="the JSON file the set is written to")
    penned.add_argument("--findings", type=int, default=40, help="findings to write about (40)")
    penned.add_argument("--seed", type=int, default=1, help="seed for the sample (1)")
    penned.add_argument(
        "--acceptable", type=int, default=4, help="acceptable sentences asked per finding (4)"
    )
    penned.add_argument(
        "--unacceptable", type=int, default=8, help="unacceptable sentences asked per finding (8)"
    )
    writing = penned.add_argument_group("the model that writes the set")
    writing.add_argument("--backend", choices=["api", "claude-cli"], help="as in advise")
    writing.add_argument("--model", help="as in advise")
    writing.add_argument("--record", help="append every call to this JSON-lines file")
    writing.add_argument(
        "--replay", help="answer from a recording; with --backend and --record, complete it"
    )
    penned.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    penned.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    penned.set_defaults(run=_claims_set)

    tried = commands.add_parser(
        "claims-set-eval",
        help="measure the advice checks on a set written by `claims-set`",
    )
    tried.add_argument("set", help="a set written by `bodybaseline claims-set`")
    tried.add_argument("directory", help="the data the set was written from")
    tried.add_argument("--seed", type=int, default=1, help="seed for the order the judge sees (1)")
    judged = tried.add_argument_group("judge (asked about the sentences the code checks pass)")
    judged.add_argument("--judge-backend", choices=["api", "claude-cli"], help="as --backend")
    judged.add_argument("--judge-model", help="as --model")
    judged.add_argument("--judge-record", help="as --record")
    judged.add_argument(
        "--judge-replay", help="as --replay, also with --judge-backend and --judge-record"
    )
    tried.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    tried.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    tried.add_argument("--out", help="also write the report to this Markdown file")
    tried.add_argument("--json", help="also write the results to this JSON file")
    tried.set_defaults(run=_claims_set_eval)

    flow = commands.add_parser(
        "live-eval",
        help="measure updates on synthetic people whose data arrives day by day, late and revised",
    )
    flow.add_argument("directory", help="a directory written by `bodybaseline synth`")
    flow.add_argument("--fetch-days", type=int, default=7, help="days each update fetches (7)")
    flow.add_argument(
        "--late", type=float, default=0.2, help="share of values that come late (0.2)"
    )
    flow.add_argument("--max-delay", type=int, default=4, help="most days a value is late (4)")
    flow.add_argument(
        "--revised",
        type=float,
        default=0.05,
        help="share of values that first come provisional and are revised (0.05)",
    )
    flow.add_argument("--seed", type=int, default=1, help="seed for when values arrive (1)")
    flow.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    flow.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    flow.add_argument("--out", help="also write the report to this Markdown file")
    flow.add_argument("--json", help="also write the results to this JSON file")
    flow.set_defaults(run=_live_eval)

    span = commands.add_parser(
        "retention-eval",
        help="measure on synthetic people how many days of history the advice needs",
    )
    span.add_argument("directory", help="a directory written by `bodybaseline synth`")
    span.add_argument(
        "--keep-days",
        default="30,45,60,90,120",
        help="numbers of days kept to compare, separated by commas (default 30,45,60,90,120)",
    )
    span.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    span.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    span.add_argument("--out", help="also write the report to this Markdown file")
    span.add_argument("--json", help="also write the results to this JSON file")
    span.set_defaults(run=_retention_eval)

    page = commands.add_parser("report", help="write one person's report as an HTML page")
    page.add_argument("file")
    page.add_argument("--person", help="person id (needed when the file has several people)")
    page.add_argument("--truth", help="truth.json from `bodybaseline synth`, to show scenarios")
    page.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    page.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    page.add_argument("--out", required=True, help="the HTML file to write")
    page.add_argument(
        "--as-of", type=date.fromisoformat, help="report date; default: the last day with data"
    )
    page.add_argument(
        "--window",
        type=int,
        default=report.WINDOW_DAYS,
        help=f"days shown in the charts, ending on the report date (default {report.WINDOW_DAYS})",
    )
    _model_options(page)
    _consent_option(page)
    page.set_defaults(run=_report)

    tell = commands.add_parser("advise", help="advice for one person, checked against the rules")
    tell.add_argument("file")
    tell.add_argument("--person", help="person id (needed when the file has several people)")
    tell.add_argument(
        "--as-of", type=date.fromisoformat, help="advice date; default: the last day with data"
    )
    tell.add_argument("--rules", help="a rules TOML file; default: the shipped rules")
    tell.add_argument("--safety", help="a safety TOML file; default: the shipped placeholder")
    tell.add_argument("--json", help="also write the advice and its checks to this JSON file")
    _model_options(tell)
    _consent_option(tell)
    tell.set_defaults(run=_advise)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    args.argv = argv
    try:
        status = int(args.run(args))
        sys.stdout.flush()  # so a closed pipe is reported here, not at interpreter exit
        return status
    except BrokenPipeError:
        # The reader went away (for example `| head`): stop quietly, as other tools do.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (
        daily.DataError,
        rules_module.RulesError,
        safety.SafetyError,
        llm.BackendError,
        consent.ConsentError,
        openwearables.OpenWearablesError,
        OSError,
    ) as exc:
        print(f"bodybaseline: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
