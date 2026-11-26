#!/usr/bin/env python3
"""Entrypoint for the NTI scan GitHub Action.

The action is read-only by default: it runs ``nti-scanner``, writes a job
summary, and exports badge markdown and structured outputs. Writing a badge
back into the repository is opt-in via ``mode: commit`` and goes through the
contents API, so the token never appears on a command line.
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

SPEC_URL = "https://github.com/abisheakp197/nti-spec/blob/main/NTI-1.md#4-compliance-levels"
DEFAULT_SCANNER_VERSION = "0.2.2"

SEVERITY_ORDER = ["info", "low", "medium", "high", "critical"]
LEVEL_PILLARS = ("Identity", "Governance", "Consensus", "Audit", "Persistence")


def run_cmd(cmd, check=False, capture=True):
    return subprocess.run(cmd, check=check, capture_output=capture, text=True)


def install_scanner(version=DEFAULT_SCANNER_VERSION):
    target = f"nti-scanner=={version}" if version else "nti-scanner"
    try:
        run_cmd(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-input",
                target,
            ]
        )
    except Exception as e:
        print(f"Warning: Failed to install {target}: {e}")


def run_scanner(path=".", scanner_version=DEFAULT_SCANNER_VERSION):
    """Run nti-scanner and return its JSON report.

    Returns a dict with at least ``nti1_score``, ``pillar_scores`` and
    ``findings``; on failure it returns a zeroed report plus ``error``.
    """
    empty = {
        "nti1_score": 0,
        "pillar_scores": {},
        "findings": [],
        "compliance_gaps": [],
        "vulnerability_counts": {},
        "error": None,
    }
    with tempfile.TemporaryDirectory() as tmp:
        report_path = os.path.join(tmp, "nti-report.json")
        module_form = [
            sys.executable,
            "-m",
            "nti_scanner.cli",
            "scan",
            path,
            "--format",
            "json",
            "--output",
            report_path,
        ]
        console_form = [
            "nti-scanner",
            "scan",
            path,
            "--format",
            "json",
            "--output",
            report_path,
        ]
        for cmd in (module_form, console_form):
            try:
                run_cmd(cmd)
            except Exception as e:
                print(f"Warning: {' '.join(cmd[:3])} raised: {e}")
                continue
            if os.path.exists(report_path):
                try:
                    with open(report_path, "r", encoding="utf-8") as f:
                        report = json.load(f)
                except Exception as e:
                    print(f"Warning: unreadable scanner report: {e}")
                    continue
                if not isinstance(report, dict):
                    print("Warning: scanner report was not a JSON object.")
                    continue
                report.setdefault("findings", [])
                report.setdefault("pillar_scores", {})
                report.setdefault("compliance_gaps", [])
                report.setdefault("frameworks", [])
                report["nti1_score"] = int(report.get("nti1_score", 0) or 0)
                report["error"] = None
                return report
        print("Warning: nti-scanner produced no JSON report. Reporting score 0.")
        return dict(empty, error="scanner produced no JSON report")


def worst_severity(report):
    """Highest severity across findings and compliance gaps, else 'none'."""
    worst = "none"
    items = list(report.get("findings") or []) + list(report.get("compliance_gaps") or [])
    for item in items:
        sev = str(item.get("severity", "info")).lower()
        if sev in SEVERITY_ORDER and (
            worst == "none" or SEVERITY_ORDER.index(sev) > SEVERITY_ORDER.index(worst)
        ):
            worst = sev
    return worst


def estimate_level(pillar_scores, threshold=60):
    """Estimate the NTI-1 compliance profile from pillar scores.

    Level 1 is the Audit-Only profile (Pillars 1 and 4). Level 2 needs all five
    pillars. This is a static-analysis estimate, not a certification.
    """
    if not pillar_scores:
        return "L0"
    scored = {name: pillar_scores.get(name, 0) for name in LEVEL_PILLARS}
    if all(v >= threshold for v in scored.values()):
        return "L2"
    if (
        scored["Identity"] >= threshold
        and scored["Audit"] >= threshold
        and scored["Governance"] < threshold
    ):
        return "L1"
    if scored["Identity"] >= threshold and scored["Audit"] >= threshold:
        return "L1+"
    return "L0"


def badge_color(score, severity="none"):
    """Severity gates the colour so a high finding can never render green."""
    if severity == "critical":
        return "critical"
    if severity == "high":
        return "orange"
    if severity == "medium":
        return "yellow"
    if score >= 90:
        return "brightgreen"
    if score >= 80:
        return "green"
    if score >= 70:
        return "yellowgreen"
    if score >= 60:
        return "yellow"
    if score >= 40:
        return "orange"
    return "red"


def generate_badge_markdown(score, level=None, color=None):
    """Badge markdown. The profile is only shown when it may be claimed."""
    color = color or badge_color(score)
    message = f"{level}%20{score}%2F100" if level else f"{score}%2F100"
    return f"[![NTI-1](https://img.shields.io/badge/NTI--1-{message}-{color})]({SPEC_URL})"


def generate_na_badge_markdown():
    """Badge for a repository where no agent framework was detected.

    A repository with nothing to assess must not advertise a score: a perfect
    score on a docs-only repo is a false signal.
    """
    return f"[![NTI-1](https://img.shields.io/badge/NTI--1-n%2Fa-lightgrey)]({SPEC_URL})"


def frameworks_detected(report):
    frameworks = report.get("frameworks") or []
    return [str(f) for f in frameworks]


def workflow_file_from_env(default="nti-scan.yml"):
    """Recover the caller's workflow filename from GITHUB_WORKFLOW_REF.

    The ref looks like ``owner/repo/.github/workflows/scan.yml@refs/heads/main``.
    """
    ref = os.environ.get("GITHUB_WORKFLOW_REF", "")
    marker = "/.github/workflows/"
    if marker in ref:
        name = ref.split(marker, 1)[1].split("@", 1)[0]
        if name:
            return name
    return default


def status_badge_markdown(repo=None, workflow=None):
    """Live pass/fail badge backed by the workflow status API.

    Needs no write permission and no hosting, which is why it is the
    recommended badge for repositories that keep `contents: read`.
    """
    if not repo:
        return ""
    workflow = workflow or workflow_file_from_env()
    return (
        f"[![NTI-1 scan](https://img.shields.io/github/actions/workflow/status/"
        f"{repo}/{workflow}?label=NTI-1%20scan)]"
        f"(https://github.com/{repo}/actions/workflows/{workflow})"
    )


def update_readme(badge_str, readme_path="README.md"):
    if os.path.exists(readme_path):
        with open(readme_path, "r", encoding="utf-8") as f:
            content = f.read()
        if content.lstrip().startswith("[![NTI-1]"):
            first_nl = content.find("\n")
            content = content[first_nl + 1 :].lstrip("\n")
        new_content = (
            badge_str + "\n\n" + content if content.strip() else badge_str + "\n"
        )
    else:
        new_content = badge_str + "\n"

    with open(readme_path, "w", encoding="utf-8") as f:
        f.write(new_content)
    return new_content


def commit_readme(token, repo, content, branch, path="README.md"):
    """Create or update a file through the contents API.

    The token travels in an Authorization header, never in a URL or argv.
    """
    if not token or not repo:
        print("Notice: no token or repository, skipping commit.")
        return False
    api = f"https://api.github.com/repos/{repo}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "nti-scan-action",
    }
    sha = None
    try:
        req = urllib.request.Request(f"{api}?ref={branch}", headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            sha = json.load(resp).get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            print(f"Warning: could not read {path}: HTTP {e.code}")
            return False
    except Exception as e:
        print(f"Warning: could not read {path}: {e}")
        return False

    payload = {
        "message": "chore: update NTI badge [skip ci]",
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha
    try:
        req = urllib.request.Request(
            api,
            data=json.dumps(payload).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="PUT",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            print(f"Updated {path} (HTTP {resp.status}).")
        return True
    except urllib.error.HTTPError as e:
        print(f"Warning: could not write {path}: HTTP {e.code}")
        return False
    except Exception as e:
        print(f"Warning: could not write {path}: {e}")
        return False


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def write_step_summary(markdown):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown + "\n")
    except Exception as e:
        print(f"Warning: could not write job summary: {e}")


def set_output(name, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        print(f"{name}={value}")
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")
    except Exception as e:
        print(f"Warning: could not set output {name}: {e}")


def env_input(name, default=""):
    """Read an input the way composite actions expose them (INPUT_<NAME>)."""
    value = os.environ.get(f"INPUT_{name.upper().replace('-', '_')}")
    if value is None or value == "":
        value = os.environ.get(f"INPUT_{name.upper()}")
    return default if value is None or value == "" else value


def truthy(value):
    return str(value).strip().lower() in ("true", "1", "yes")


def should_commit(mode, event_name):
    return mode == "commit" and event_name == "push"


def render_summary(
    report, level, color, badge, status_badge, severity, claimable=True, assessed=True
):
    score = report.get("nti1_score", 0)
    pillars = report.get("pillar_scores") or {}
    frameworks = frameworks_detected(report)
    if not assessed:
        profile = "**Profile:** not assessed — no agent framework detected"
    elif claimable:
        profile = f"**Estimated profile:** {level}"
    else:
        profile = f"**Profile:** not claimable — an open {severity}-severity finding caps it"
    pillar_rows = (
        "\n".join(f"| {name} | {pillars.get(name, 0)} |" for name in LEVEL_PILLARS)
        or "| _none_ | 0 |"
    )
    findings = report.get("findings") or []
    finding_rows = (
        "\n".join(
            f"| {str(f.get('severity', '?'))} | {f.get('rule_id', '?')} | "
            f"`{os.path.basename(str(f.get('file', '')))}:{f.get('line', '?')}` | "
            f"{str(f.get('message', ''))[:90]} |"
            for f in findings[:10]
        )
        or "| _none_ | — | — | — |"
    )
    lines = [
        "## NTI-1 scan",
        "",
        f"**Score:** {score}/100 · {profile} · "
        f"**Worst severity:** {severity} · **Badge colour:** `{color}`",
        "",
        f"**Agent frameworks detected:** {', '.join(frameworks) if frameworks else '_none_'}",
        "",
        badge,
        "",
        "| Pillar | Score |",
        "| :--- | ---: |",
        pillar_rows,
        "",
        "| Severity | Rule | Location | Finding |",
        "| :--- | :--- | :--- | :--- |",
        finding_rows,
        "",
        f"_Any profile is a static-analysis estimate against the "
        f"[NTI-1 compliance levels]({SPEC_URL}). It is not a certification._",
    ]
    if status_badge:
        lines += ["", f"Live status badge: {status_badge}"]
    return "\n".join(lines)


def main():
    mode = env_input("mode", "report").strip().lower()
    path = env_input("path", ".").strip() or "."
    scanner_version = env_input("nti-scanner-version", DEFAULT_SCANNER_VERSION).strip()
    min_score = int(env_input("min-score", "0").strip() or 0)
    fail_severity = env_input("fail-on-severity", "none").strip().lower() or "none"
    if truthy(env_input("fail-on-vulnerability", "false")) and min_score == 0:
        min_score = 80

    token = (
        env_input("github-token", "")
        or os.environ.get("INPUT_GITHUB-TOKEN", "")
        or os.environ.get("GITHUB_TOKEN", "")
    )
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    branch = os.environ.get("GITHUB_REF_NAME", "main")

    print(f"Step 1: Installing nti-scanner ({scanner_version or 'latest'})...")
    install_scanner(scanner_version)

    print(f"Step 2: Scanning {path} ...")
    report = run_scanner(path, scanner_version)
    score = report["nti1_score"]
    severity = worst_severity(report)
    pillars = report.get("pillar_scores") or {}
    frameworks = frameworks_detected(report)
    allow_unassessed = truthy(env_input("allow-unassessed", "false"))
    assessed = bool(frameworks) or allow_unassessed
    if assessed:
        level = estimate_level(pillars)
        claimable = severity not in ("high", "critical")
        color = badge_color(score, severity)
        badge = generate_badge_markdown(score, level if claimable else None, color)
    else:
        level = "n/a"
        claimable = False
        color = "lightgrey"
        badge = generate_na_badge_markdown()
        print(
            "Notice: no agent framework detected, so the NTI-1 score is not "
            "meaningful for this repository and no score badge is emitted. "
            "Set allow-unassessed: true if this repo contains agent code "
            "written without a recognised framework."
        )
    status_badge = status_badge_markdown(repo)

    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    ) as tmp:
        json.dump(report, tmp, indent=2, sort_keys=True)
        tmp_path = tmp.name
    with open(tmp_path, "rb") as f:
        digest = sha256_bytes(f.read())

    print(
        f"NTI-1 score: {score}/100  level: {level} (claimable: {claimable})  "
        f"severity: {severity}  colour: {color}"
    )

    set_output("score", score)
    set_output("compliance-level", level)
    set_output("claimable", "true" if claimable else "false")
    set_output("assessed", "true" if assessed else "false")
    set_output("frameworks", ",".join(frameworks))
    set_output("worst-severity", severity)
    set_output("badge-color", color)
    set_output("badge-markdown", badge)
    set_output("status-badge-markdown", status_badge)
    set_output("report-path", tmp_path)
    set_output("report-sha256", digest)

    write_step_summary(
        render_summary(
            report, level, color, badge, status_badge, severity, claimable, assessed
        )
    )

    if should_commit(mode, event_name):
        print("Step 3: Writing badge back to README.md via the contents API...")
        current = update_readme(badge, "README.md")
        commit_readme(token, repo, current, branch, "README.md")
    elif mode == "commit":
        print(
            "Notice: mode=commit is only honoured on push events "
            f"(event was '{event_name or 'unknown'}'). Nothing written."
        )

    failed = False
    if min_score and score < min_score:
        print(f"Error: score {score} is below min-score {min_score}.")
        failed = True
    if fail_severity in SEVERITY_ORDER and severity != "none":
        if SEVERITY_ORDER.index(severity) >= SEVERITY_ORDER.index(fail_severity):
            print(f"Error: worst severity {severity} meets or exceeds {fail_severity}.")
            failed = True

    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
