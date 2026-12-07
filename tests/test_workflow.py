"""Run the shell steps of the render job against a throwaway remote, with a stand-in for the GitHub CLI.

The stand-in logs every call and answers the ones the steps depend on.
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
    pr\\ list*) jq -c "${@: -1}" "${PR_LIST}" ;;
    pr\\ create*) echo "https://github.com/owner/repository/pull/9" ;;
    pr\\ view*) echo "${PR_HEAD}" ;;
    pr\\ checks*--json*) echo "check" ;;
    pr\\ checks*) [[ -z "${LATE_HEAD}" ]] || git -C "${REMOTE}" update-ref refs/heads/metrics "${LATE_HEAD}" ;;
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
            "GITHUB_OUTPUT": str(self.base / "output"),
            "PR_LIST": str(self.base / "pull-requests.json"),
            "LATE_HEAD": "",
            "PR_NUMBER": "7",
            "PR_HEAD": "0123abc",
        }

        seed = self.base / "seed"
        (seed / "assets").mkdir(parents=True)
        (seed / "assets" / "activity-same.svg").write_text("<svg>same</svg>")
        (seed / "assets" / "activity-changed.svg").write_text("<svg>old</svg>")
        (seed / "README.md").write_text("Profile\n")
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
        return self.commit_on_working_branch({f"assets/{name}": content})

    def commit_on_working_branch(self, files: dict[str, str], *moves: tuple[str, str]) -> str:
        """Replace the working branch by one commit on main with these files and renames and return its head."""
        ahead = Path(tempfile.mkdtemp(dir=self.base))
        self.git(self.base, "clone", "--quiet", "remote.git", str(ahead))
        self.git(ahead, "switch", "--quiet", "--create", "metrics")
        for source, target in moves:
            self.git(ahead, "mv", source, target)
        for name, content in files.items():
            (ahead / name).parent.mkdir(parents=True, exist_ok=True)
            (ahead / name).write_text(content)
        self.git(ahead, "add", "--all")
        self.git(ahead, "commit", "--quiet", "--message=Published")
        self.git(self.base / "remote.git", "fetch", "--quiet", str(ahead), "+metrics:metrics")

        return self.git(self.base / "remote.git", "rev-parse", "metrics")

    def outputs(self) -> str:
        return (self.base / "output").read_text()

    def pull_requests(self, *items: tuple[int, str, bool]) -> None:
        listed = [{"number": number, "state": state, "isCrossRepository": fork} for number, state, fork in items]
        (self.base / "pull-requests.json").write_text(json.dumps(listed))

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

    def test_a_render_without_a_chart_stops_the_run(self) -> None:
        self.git(self.base / "remote.git", "branch", "metrics", "main")

        result = self.run_step("Commit the charts")

        self.assertNotEqual(0, result.returncode)
        self.assertEqual("", self.calls())

    def test_a_pull_request_of_a_fork_is_never_taken_for_the_own_one(self) -> None:
        self.pull_requests((7, "OPEN", False), (8, "OPEN", True))

        result = self.run_step("Open pull request")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("number=7\n", self.outputs())

    def test_an_own_pull_request_is_opened_when_only_a_fork_has_one(self) -> None:
        self.pull_requests((8, "OPEN", True))

        result = self.run_step("Open pull request")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("number=9\n", self.outputs())

    def test_a_pull_request_of_charts_alone_is_merged_at_the_head_that_was_checked(self) -> None:
        head = self.commit_on_working_branch(
            {"assets/activity-heatmap-dark.svg": "<svg>a</svg>", "assets/activity-changed.svg": "<svg>b</svg>"}
        )

        result = self.run_step("Wait for required checks and merge")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(f"pr merge 7 --repo owner/repository --squash --match-head-commit {head}\n", self.calls())

    def test_a_chart_pull_request_is_merged_although_main_has_moved_on(self) -> None:
        self.publish_on_working_branch("activity-changed.svg", "<svg>b</svg>")
        other = self.base / "other"
        self.git(self.base, "clone", "--quiet", "remote.git", str(other))
        (other / "README.md").write_text("Moved on\n")
        self.git(other, "commit", "--quiet", "--all", "--message=Other")
        self.git(self.base / "remote.git", "fetch", "--quiet", str(other), "main:main")

        result = self.run_step("Wait for required checks and merge")

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("pr merge", self.calls())

    def test_a_branch_that_moves_while_the_checks_run_is_merged_only_at_the_checked_head(self) -> None:
        late = self.commit_on_working_branch({"README.md": "Taken over\n"})
        head = self.publish_on_working_branch("activity-changed.svg", "<svg>b</svg>")
        self.environment["LATE_HEAD"] = late

        result = self.run_step("Wait for required checks and merge")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(f"--match-head-commit {head}\n", self.calls())

    def test_a_pull_request_with_another_file_is_not_merged(self) -> None:
        changes = {
            "another file": ({"scripts/activity.py": "print()\n"}, ()),
            "a workflow": ({".github/workflows/activity.yml": "name: x\n"}, ()),
            "another asset": ({"assets/banner-dark.svg": "<svg/>"}, ()),
            "a chart name with a suffix": ({"assets/activity-x.svg.sh": "x\n"}, ()),
            "a chart name below another folder": ({"scripts/assets/activity-a.svg": "<svg/>"}, ()),
            "a folder named like a chart": ({"assets/activity-a/run.svg": "<svg/>"}, ()),
            "a file renamed to a chart name": ({}, (("README.md", "assets/activity-readme.svg"),)),
        }
        for name, (files, moves) in changes.items():
            with self.subTest(change=name):
                self.commit_on_working_branch(files, *moves)

                result = self.run_step("Wait for required checks and merge")

                self.assertNotEqual(0, result.returncode)
                self.assertIn("changes more than the charts", result.stdout)
                self.assertNotIn("pr merge", self.calls())

    def test_the_renderer_comes_from_the_default_branch_and_writes_outside_the_checkout(self) -> None:
        job = render_job()

        self.assertEqual(["main"], re.findall(r"^\s+ref: (.+)$", job, flags=re.MULTILINE))
        self.assertIn('run: python3 scripts/activity.py --out "${RUNNER_TEMP}/activity"', job)
        # The merge step needs the common history of both branches, which a shallow clone does not hold.
        self.assertIn("fetch-depth: 0", job)
        self.assertNotIn("--depth", job)


if __name__ == "__main__":
    unittest.main()
