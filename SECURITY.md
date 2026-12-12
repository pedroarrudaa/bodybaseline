# Security

bodybaseline works on health data, so a security problem here can expose something sensitive about a person. Please report one privately, not in a public issue.

## How to report

Use GitHub's private vulnerability reporting: on the repository's **Security** tab, choose **Report a vulnerability**. Only the maintainer sees the report.

Please include:

- the version (`bodybaseline --version`) or the commit;
- the command or the code that shows the problem, and what happens;
- what you expected instead.

**Do not send real health data.** Show the problem with synthetic data, for example from `bodybaseline synth` or `bodybaseline demo`. If a problem only shows with a real file, describe its shape (columns, units, number of rows) instead of attaching it.

I will acknowledge a report within a week, keep you posted while it is fixed, and credit you in the changelog unless you would rather not be named.

## What counts

Anything that breaks a promise in [docs/privacy.md](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/privacy.md) or the safety rules, for example:

- a health value reaching an error message, a log record, the advice note, a recording or a receipt;
- a model being called without a consent in force, or for a person with a red flag;
- `erase` or `prune` reporting complete while something of the person, or an earlier day, is left;
- `listen` accepting a notification whose Svix signature does not match, or whose timestamp is too old;
- advice reaching a person with a sentence the checks should have removed;
- a crafted data, rules or recording file making bodybaseline read or write outside the paths it was given.

## What is known and documented

These are limits, not vulnerabilities. They are described in [the guide](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/guide.md) and in docs/privacy.md:

- the clinical thresholds in the shipped safety rules are placeholders until a health professional sets them;
- `listen` speaks plain HTTP and is meant to run behind a reverse proxy that serves HTTPS;
- `listen` and `update` do not lock a file against each other;
- what bodybaseline cannot reach: backups, copies elsewhere, a product's own stores, and what a model provider already received.

## Supported versions

Fixes go into the latest release and the `main` branch. Before 1.0, older releases are not patched.
