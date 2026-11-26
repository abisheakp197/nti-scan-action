import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

from src import main as nti

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

VULNERABLE_AGENT = textwrap.dedent(
    """
    from langchain.agents import initialize_agent
    from langchain.tools import Tool

    def run_cmd(cmd):
        return cmd

    tools = [Tool(name="shell", func=run_cmd, description="run shell")]

    def handle(agent, user_input):
        prompt = f"User says: {user_input}"
        out = agent.run(prompt)
        exec(out)
        return out
    """
)


def scanner_available():
    try:
        import nti_scanner  # noqa: F401
    except Exception:
        return False
    return True


class TestBadge(unittest.TestCase):
    def test_high_severity_never_green(self):
        self.assertEqual(nti.badge_color(99, "high"), "orange")
        self.assertEqual(nti.badge_color(99, "critical"), "critical")
        self.assertEqual(nti.badge_color(99, "medium"), "yellow")

    def test_clean_score_maps_to_green(self):
        self.assertEqual(nti.badge_color(100, "none"), "brightgreen")
        self.assertEqual(nti.badge_color(90, "none"), "brightgreen")
        self.assertEqual(nti.badge_color(85, "none"), "green")
        self.assertEqual(nti.badge_color(71, "none"), "yellowgreen")
        self.assertEqual(nti.badge_color(61, "none"), "yellow")
        self.assertEqual(nti.badge_color(50, "none"), "orange")
        self.assertEqual(nti.badge_color(10, "none"), "red")

    def test_badge_markdown_shape(self):
        md = nti.generate_badge_markdown(94, "L2", "orange")
        self.assertTrue(md.startswith("[![NTI-1](https://img.shields.io/badge/NTI--1-"))
        self.assertIn("L2%2094%2F100-orange", md)
        self.assertIn(nti.SPEC_URL, md)

    def test_badge_omits_profile_when_not_claimable(self):
        md = nti.generate_badge_markdown(94, None, "orange")
        self.assertIn("NTI--1-94%2F100-orange", md)
        self.assertNotIn("L2", md)

    def test_na_badge_for_unassessed_repo(self):
        md = nti.generate_na_badge_markdown()
        self.assertIn("NTI--1-n%2Fa-lightgrey", md)
        self.assertNotIn("/100", md)

    def test_frameworks_detected(self):
        self.assertEqual(nti.frameworks_detected({"frameworks": []}), [])
        self.assertEqual(nti.frameworks_detected({}), [])
        self.assertEqual(
            nti.frameworks_detected({"frameworks": ["langchain", "openai"]}),
            ["langchain", "openai"],
        )

    def test_status_badge_needs_repo(self):
        self.assertEqual(nti.status_badge_markdown(""), "")
        md = nti.status_badge_markdown("o/r")
        self.assertIn("o/r", md)
        self.assertIn("actions/workflow/status", md)

    def test_workflow_file_from_env(self):
        with mock.patch.dict(
            os.environ,
            {"GITHUB_WORKFLOW_REF": "o/r/.github/workflows/nightly-scan.yml@refs/heads/main"},
        ):
            self.assertEqual(nti.workflow_file_from_env(), "nightly-scan.yml")
            self.assertIn("nightly-scan.yml", nti.status_badge_markdown("o/r"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(nti.workflow_file_from_env(), "nti-scan.yml")


class TestSeverityAndLevel(unittest.TestCase):
    def test_worst_severity_across_sources(self):
        report = {
            "findings": [{"severity": "medium"}, {"severity": "high"}],
            "compliance_gaps": [{"severity": "info"}],
        }
        self.assertEqual(nti.worst_severity(report), "high")

    def test_worst_severity_empty(self):
        self.assertEqual(nti.worst_severity({"findings": []}), "none")

    def test_level_all_pillars_is_l2(self):
        pillars = {name: 100 for name in nti.LEVEL_PILLARS}
        self.assertEqual(nti.estimate_level(pillars), "L2")

    def test_level_audit_only_is_l1(self):
        pillars = {
            "Identity": 90,
            "Governance": 20,
            "Consensus": 0,
            "Audit": 90,
            "Persistence": 0,
        }
        self.assertEqual(nti.estimate_level(pillars), "L1")

    def test_level_missing_data_is_l0(self):
        self.assertEqual(nti.estimate_level({}), "L0")
        self.assertEqual(nti.estimate_level({"Identity": 10, "Audit": 10}), "L0")


class TestReadme(unittest.TestCase):
    def test_prepend_and_no_duplicate_badge(self):
        with tempfile.TemporaryDirectory() as tmp:
            readme = os.path.join(tmp, "README.md")
            with open(readme, "w", encoding="utf-8") as f:
                f.write("# My Repo\n\nbody\n")
            badge = nti.generate_badge_markdown(80, "L1", "green")
            nti.update_readme(badge, readme)
            nti.update_readme(badge, readme)
            with open(readme, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertEqual(content.count("[![NTI-1]"), 1)
            self.assertTrue(content.startswith(badge))
            self.assertIn("# My Repo", content)

    def test_creates_readme_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            readme = os.path.join(tmp, "README.md")
            badge = nti.generate_badge_markdown(70, "L1", "yellowgreen")
            nti.update_readme(badge, readme)
            with open(readme, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), badge + "\n")


class TestClaimAndSummary(unittest.TestCase):
    def test_claimable_requires_no_open_high_finding(self):
        report = {
            "findings": [{"severity": "high"}],
            "compliance_gaps": [],
            "nti1_score": 94,
            "pillar_scores": {n: 100 for n in nti.LEVEL_PILLARS},
        }
        severity = nti.worst_severity(report)
        claimable = severity not in ("high", "critical")
        self.assertFalse(claimable)
        summary = nti.render_summary(report, "L2", "orange", "badge", "", severity, claimable)
        self.assertIn("not claimable", summary)

    def test_render_summary_lists_pillars_and_findings(self):
        report = {
            "nti1_score": 94,
            "pillar_scores": {n: 100 for n in nti.LEVEL_PILLARS},
            "findings": [
                {
                    "severity": "high",
                    "rule_id": "SEC-LLM-001",
                    "file": "/x/agent.py",
                    "line": 20,
                    "message": "LLM output passed to exec()",
                }
            ],
        }
        summary = nti.render_summary(report, "L2", "orange", "badge", "", "high", False)
        self.assertIn("| Identity | 100 |", summary)
        self.assertIn("SEC-LLM-001", summary)
        self.assertIn("agent.py:20", summary)


class TestCommitGating(unittest.TestCase):
    def test_commit_only_on_push(self):
        self.assertTrue(nti.should_commit("commit", "push"))
        self.assertFalse(nti.should_commit("commit", "pull_request"))
        self.assertFalse(nti.should_commit("report", "push"))

    def test_commit_without_token_is_noop(self):
        self.assertFalse(nti.commit_readme("", "o/r", "x", "main"))


@unittest.skipUnless(scanner_available(), "nti-scanner not installed")
class TestRealScan(unittest.TestCase):
    def test_scanner_report_shape_and_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "agent.py"), "w", encoding="utf-8") as f:
                f.write(VULNERABLE_AGENT)
            report = nti.run_scanner(tmp)
        self.assertIsNone(report["error"])
        self.assertIsInstance(report["nti1_score"], int)
        self.assertIn("pillar_scores", report)
        self.assertLess(report["nti1_score"], 100)
        self.assertIn(nti.worst_severity(report), ("high", "critical"))

    def test_clean_report_has_no_error(self):
        report = nti.run_scanner(REPO_ROOT)
        self.assertIsNone(report["error"])
        self.assertGreaterEqual(report["nti1_score"], 0)


@unittest.skipUnless(scanner_available(), "nti-scanner not installed")
class TestMainEndToEnd(unittest.TestCase):
    def run_main(self, extra_env):
        env = {
            k: v for k, v in os.environ.items() if not k.startswith("INPUT_")
        }
        env.update(extra_env)
        with tempfile.TemporaryDirectory() as tmp:
            out_file = os.path.join(tmp, "github_output")
            summary = os.path.join(tmp, "summary.md")
            open(out_file, "w").close()
            env["GITHUB_OUTPUT"] = out_file
            env["GITHUB_STEP_SUMMARY"] = summary
            env["GITHUB_REPOSITORY"] = "o/r"
            env["GITHUB_EVENT_NAME"] = "push"
            env["GITHUB_REF_NAME"] = "main"
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO_ROOT, "src", "main.py")],
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            with open(out_file, "r", encoding="utf-8") as f:
                outputs = dict(
                    line.split("=", 1) for line in f.read().splitlines() if "=" in line
                )
            with open(summary, "r", encoding="utf-8") as f:
                summary_text = f.read()
        return proc, outputs, summary_text

    def test_report_mode_writes_outputs_and_summary(self):
        proc, outputs, summary = self.run_main(
            {
                "INPUT_MODE": "report",
                "INPUT_PATH": ".",
                "INPUT_NTI_SCANNER_VERSION": "",
                "INPUT_GITHUB_TOKEN": "",
            }
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(outputs["score"], str(int(outputs["score"])))
        self.assertIn(outputs["compliance-level"], ("n/a", "L0", "L1", "L1+", "L2"))
        self.assertIn(outputs["badge-markdown"], outputs["badge-markdown"])
        self.assertEqual(len(outputs["report-sha256"]), 64)
        self.assertIn("## NTI-1 scan", summary)

    def test_unassessed_repo_emits_no_score_badge(self):
        proc, outputs, _ = self.run_main(
            {
                "INPUT_MODE": "report",
                "INPUT_PATH": os.path.join(REPO_ROOT, "tests"),
                "INPUT_NTI_SCANNER_VERSION": "",
            }
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(outputs["assessed"], "false")
        self.assertEqual(outputs["compliance-level"], "n/a")
        self.assertIn("n%2Fa", outputs["badge-markdown"])

    def test_assessed_agent_repo_reports_a_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "agent.py"), "w", encoding="utf-8") as f:
                f.write(VULNERABLE_AGENT)
            proc, outputs, _ = self.run_main(
                {
                    "INPUT_MODE": "report",
                    "INPUT_PATH": tmp,
                    "INPUT_NTI_SCANNER_VERSION": "",
                }
            )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(outputs["assessed"], "true")
        self.assertIn("langchain", outputs["frameworks"])
        self.assertNotIn("n%2Fa", outputs["badge-markdown"])
        self.assertIn(outputs["worst-severity"], ("high", "critical"))
        self.assertEqual(outputs["claimable"], "false")

    def test_min_score_gate_fails(self):
        proc, _, _ = self.run_main(
            {
                "INPUT_MODE": "report",
                "INPUT_PATH": ".",
                "INPUT_NTI_SCANNER_VERSION": "",
                "INPUT_MIN_SCORE": "101",
            }
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("below min-score", proc.stdout)


if __name__ == "__main__":
    unittest.main()
