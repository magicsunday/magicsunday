"""Run the shell steps of the render job against a throwaway remote, with a stand-in for the GitHub CLI.

The stand-in answers the calls of the steps from files and acts on the arguments it receives.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from base64 import b64decode
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "activity.yml"
STAND_IN = """#!/usr/bin/env bash
echo "$*" >> "${GH_LOG}"
case "$*" in
    *git/ref/heads/metrics*) exit 1 ;;
    *git/ref/heads/main*) git -C "${REMOTE}" rev-parse main ;;
    *git/refs\\ -f*) git -C "${REMOTE}" update-ref "${4#ref=}" "${6#sha=}" ;;
    *graphql*) cp "$4" "${GH_PAYLOAD}" ;;
esac
"""


def render_job() -> str:
    text = WORKFLOW.read_text()

    return text[text.index("\n    render:\n"):]


def step(name: str) -> str:
    """Return the script of the named step of the render job."""
    block = render_job().split(f"- name: {name}\n", 1)[1].split("\n            - name: ", 1)[0]

    return textwrap.dedent(block.split("run: |\n", 1)[1])


class RenderJobTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.charts = self.base / "temp" / "activity"
        self.charts.mkdir(parents=True)

        stand_in = self.base / "bin" / "gh"
        stand_in.parent.mkdir()
        stand_in.write_text(STAND_IN)
        stand_in.chmod(0o755)

        self.environment = {
            "PATH": f"{stand_in.parent}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.base),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
            "REMOTE": str(self.base / "remote.git"),
            "GH_LOG": str(self.base / "gh.log"),
            "GH_PAYLOAD": str(self.base / "payload.json"),
            "RUNNER_TEMP": str(self.base / "temp"),
            "METRICS_BRANCH": "metrics",
            "GITHUB_REPOSITORY": "owner/repository",
        }

        seed = self.base / "seed"
        (seed / "assets").mkdir(parents=True)
        (seed / "assets" / "activity-same.svg").write_text("<svg>same</svg>")
        (seed / "assets" / "activity-changed.svg").write_text("<svg>old</svg>")
        self.git(seed, "init", "--quiet", "--initial-branch=main")
        self.git(seed, "add", "--all")
        self.git(seed, "commit", "--quiet", "--message=Seed")
        self.git(self.base, "clone", "--quiet", "--bare", str(seed), "remote.git")
        self.git(self.base, "clone", "--quiet", "remote.git", "work")

    def git(self, directory: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=directory, env=self.environment, check=True, capture_output=True, text=True
        ).stdout.strip()

    def run_step(self, name: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-c", step(name)], cwd=self.base / "work", env=self.environment, capture_output=True, text=True
        )

    def calls(self) -> str:
        log = self.base / "gh.log"

        return log.read_text() if log.exists() else ""

    def branches(self) -> list[str]:
        return self.git(self.base / "remote.git", "branch", "--format=%(refname:short)").split()

    def publish_on_working_branch(self, name: str, content: str) -> str:
        """Put the working branch one commit ahead of main and return its head."""
        ahead = self.base / "ahead"
        self.git(self.base, "clone", "--quiet", "remote.git", "ahead")
        self.git(ahead, "switch", "--quiet", "--create", "metrics")
        (ahead / "assets" / name).write_text(content)
        self.git(ahead, "add", "--all")
        self.git(ahead, "commit", "--quiet", "--message=Published")
        self.git(self.base / "remote.git", "fetch", "--quiet", str(ahead), "metrics:metrics")

        return self.git(self.base / "remote.git", "rev-parse", "metrics")

    def test_an_absent_working_branch_is_created_from_main(self) -> None:
        # A branch whose name only ends in the same word is another branch.
        self.git(self.base / "remote.git", "branch", "other/metrics", "main")

        result = self.run_step("Ensure working branch exists")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(
            self.git(self.base / "remote.git", "rev-parse", "main"), self.git(self.base / "remote.git", "rev-parse", "refs/heads/metrics")
        )

    def test_a_present_working_branch_is_left_alone(self) -> None:
        head = self.publish_on_working_branch("activity-changed.svg", "<svg>published</svg>")

        result = self.run_step("Ensure working branch exists")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", self.calls())
        self.assertEqual(head, self.git(self.base / "remote.git", "rev-parse", "metrics"))

    def test_a_failed_lookup_stops_the_run_instead_of_creating_the_branch(self) -> None:
        self.git(self.base / "work", "remote", "set-url", "origin", str(self.base / "missing.git"))

        result = self.run_step("Ensure working branch exists")

        self.assertNotEqual(0, result.returncode)
        self.assertNotIn("git/refs", self.calls())
        self.assertIn("Could not look up the branch metrics", result.stdout)

    def test_only_charts_that_differ_from_the_working_branch_are_committed_onto_it(self) -> None:
        head = self.publish_on_working_branch("activity-changed.svg", "<svg>published</svg>")
        (self.charts / "activity-same.svg").write_text("<svg>same</svg>")
        (self.charts / "activity-changed.svg").write_text("<svg>new</svg>")
        (self.charts / "activity-added.svg").write_text("<svg>added</svg>")

        result = self.run_step("Commit the charts")

        self.assertEqual(0, result.returncode, result.stderr)
        payload = json.loads((self.base / "payload.json").read_text())["variables"]["input"]
        additions = {item["path"]: b64decode(item["contents"]).decode() for item in payload["fileChanges"]["additions"]}
        self.assertEqual({"assets/activity-added.svg": "<svg>added</svg>", "assets/activity-changed.svg": "<svg>new</svg>"}, additions)
        self.assertEqual({"repositoryNameWithOwner": "owner/repository", "branchName": "metrics"}, payload["branch"])
        self.assertEqual(head, payload["expectedHeadOid"])

    def test_charts_equal_to_the_working_branch_make_no_commit(self) -> None:
        self.publish_on_working_branch("activity-changed.svg", "<svg>published</svg>")
        (self.charts / "activity-changed.svg").write_text("<svg>published</svg>")

        result = self.run_step("Commit the charts")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", self.calls())

    def test_the_renderer_comes_from_the_default_branch_and_writes_outside_the_checkout(self) -> None:
        job = render_job()

        self.assertEqual(["main"], re.findall(r"^\s+ref: (.+)$", job, flags=re.MULTILINE))
        self.assertIn('run: python3 scripts/activity.py --out "${RUNNER_TEMP}/activity"', job)


if __name__ == "__main__":
    unittest.main()
