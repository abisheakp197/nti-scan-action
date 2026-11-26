# nti-scan-action

[![NTI-1 scan](https://img.shields.io/github/actions/workflow/status/abisheakp197/nti-scan-action/test-action.yml?label=NTI-1%20scan)](https://github.com/abisheakp197/nti-scan-action/actions/workflows/test-action.yml)

Scans an AI-agent repository with [`nti-scanner`](https://github.com/abisheakp197/nti-scanner) and reports how far it is from the [NTI-1](https://github.com/abisheakp197/nti-spec) audit and governance requirements.

It is **read-only by default**. It does not need write access to your repository, and it does not touch your `README.md` unless you explicitly ask it to.

## What it does, and what it does not

It performs static analysis: it looks for agent code that crosses a trust boundary without a recorded decision (LLM output reaching `exec()`, capability checks missing, audit chain absent) and scores each NTI-1 pillar.

It does not certify anything. `compliance-level` is an **estimate** from source patterns, not an audit, and not a statement that your system is safe at runtime. The scanner cannot see your deployed configuration, your key custody, or your actual traffic.

If no agent framework is detected, the score would be meaningless — a docs-only repository scores a perfect 100 simply because there is nothing to assess. In that case the action reports `n/a`, sets `assessed: false`, and emits no score badge. Set `allow-unassessed: true` only if the repository contains agent code written without a recognised framework.

Two more deliberate rules:

- **A high-severity finding can never produce a green badge.** A repository with a clean-looking score and a tainted `exec()` path renders orange or red, because a green badge on a dangerous codebase is worse than no badge at all. For the same reason the badge drops the compliance profile while a high or critical finding is open, and reports the score alone.
- **A score is only shown when there was something to score.** No detected agent framework means no badge, not a perfect one.

## Add it in 30 seconds

```yaml
name: NTI scan
on:
  push:
    branches: [ main ]
  pull_request:

permissions:
  contents: read

jobs:
  nti:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
      - uses: abisheakp197/nti-scan-action@main
```

That is the whole install. The score, the estimated profile and any findings appear in the job summary, and in the `score`, `compliance-level` and `worst-severity` outputs.

## Badges

There are two badges, and they are not the same thing.

**Status badge (recommended).** Live pass/fail of the scan workflow, backed by the GitHub status API. No writing, no hosting, always truthful:

```markdown
[![NTI-1 scan](https://img.shields.io/github/actions/workflow/status/OWNER/REPO/nti-scan.yml?label=NTI-1%20scan)](https://github.com/OWNER/REPO/actions/workflows/nti-scan.yml)
```

**Score badge.** A snapshot of one scan result, generated as `badge-markdown`:

```markdown
[![NTI-1](https://img.shields.io/badge/NTI--1-L2%2094%2F100-green)](https://github.com/abisheakp197/nti-spec/blob/main/NTI-1.md#4-compliance-levels)
```

A score badge is a claim about the commit it was generated on. It does not update itself unless you commit it again, so prefer the status badge if you want an honest, self-maintaining signal.

To have the action write the badge into `README.md` for you, opt in to `mode: commit` as shown below.

## Inputs

| Input | Default | Description |
| :--- | :--- | :--- |
| `mode` | `report` | `report` scans and exports outputs only. `commit` writes the badge into `README.md` through the contents API, and is only honoured on `push` events. |
| `path` | `.` | Path to scan. |
| `github-token` | `''` | Only needed for `mode: commit`. Requires `contents: write`. |
| `nti-scanner-version` | `0.2.2` | Pinned scanner version. Set to an empty string to track the latest release (not recommended in CI). |
| `min-score` | `0` | Fail the job when the score is below this value. `0` disables the gate. |
| `fail-on-severity` | `none` | Fail when any finding is at or above `info`, `low`, `medium`, `high` or `critical`. |
| `allow-unassessed` | `false` | Emit a score badge even when no agent framework is detected. Leave `false` so repositories with nothing to assess show `n/a`. |
| `fail-on-vulnerability` | `false` | Deprecated alias for `min-score: 80`. Prefer `min-score`. |

## Outputs

| Output | Description |
| :--- | :--- |
| `score` | NTI-1 score, 0–100. |
| `compliance-level` | Estimated profile: `L0`, `L1`, `L1+` or `L2`. An estimate, not a certification. |
| `claimable` | `true` when the score may be claimed: an agent framework was detected and no high or critical finding is open. |
| `assessed` | `true` when an agent framework was detected, i.e. when there was anything to assess. |
| `frameworks` | Comma-separated agent frameworks detected in the repository. |
| `worst-severity` | Highest severity across findings and compliance gaps. |
| `badge-color` | Severity-gated shields.io colour. |
| `badge-markdown` | Ready-to-paste score badge. |
| `status-badge-markdown` | Live workflow-status badge. |
| `report-path` | Path to the JSON report on the runner. |
| `report-sha256` | SHA-256 of the JSON report, for pinning a result to a commit. |

## Gate a pull request

```yaml
      - uses: abisheakp197/nti-scan-action@main
        with:
          min-score: '80'
          fail-on-severity: 'high'
```

The job fails on the first rule that trips, so a contribution that introduces an LLM-to-`exec()` path cannot be merged quietly.

## Write the badge into README.md

Only if you want it. This needs `contents: write`, which will cost you points on OpenSSF Token-Permissions and Dangerous-Workflow checks:

```yaml
permissions:
  contents: write

jobs:
  nti:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
      - uses: abisheakp197/nti-scan-action@main
        with:
          mode: commit
          github-token: ${{ secrets.GITHUB_TOKEN }}
```

In `commit` mode the token is sent to the contents API in an `Authorization` header. It is never interpolated into a git remote URL and never appears in a shell command, so it cannot leak into logs through a failing `git push`.

## Security notes

- `actions/setup-python` is pinned to a commit SHA, and `nti-scanner` is pinned to an exact version, so a compromised upstream release cannot execute with a repository write token.
- The default `mode: report` needs `contents: read` only.
- `commit` mode refuses to run on `pull_request` events, so a fork cannot cause a push.
- Only the report digest is exported, never repository contents.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
