"""Run the shell steps of the render job against a throwaway remote, with a stand-in for the GitHub CLI.

The stand-in logs every call and answers the ones the steps depend on. It filters a pull request listing by base, state and
limit.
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
from typing import Callable

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "activity.yml"
STAND_IN = """#!/usr/bin/env bash
echo "$*" >> "${GH_LOG}"
case "$*" in
    *git/ref/heads/metrics*) git -C "${REMOTE}" rev-parse metrics ;;
    *git/ref/heads/main*) git -C "${REMOTE}" rev-parse main ;;
    *git/refs\\ -f*) git -C "${REMOTE}" update-ref "${4#ref=}" "${6#sha=}" ;;
    *graphql*) cp "$4" "${GH_PAYLOAD}" ;;
    pr\\ list*)
        declare -A flag=()
        for ((i = 3; i < $#; i += 2)); do j=$((i + 1)); flag[${!i}]=${!j}; done
        jq --arg base "${flag[--base]:-}" --arg state "${flag[--state]:-open}" --argjson limit "${flag[--limit]:-30}" '
            map(select(($base == "" or .baseRefName == $base) and ($state == "all" or .state == ($state | ascii_upcase))))
            | .[:$limit]' "${PR_LIST}" | jq -c "${flag[--jq]}" ;;
    pr\\ create*) echo "https://github.com/owner/repository/pull/9" ;;
    pr\\ view*) echo "${DECLINED_HEAD}" ;;
    pr\\ checks*--json*) echo "check" ;;
    pr\\ checks*)
        [[ -z "${LATE_HEAD}" ]] || git -C "${REMOTE}" update-ref refs/heads/metrics "${LATE_HEAD}"
        exit "${CHECKS_STATUS}" ;;
esac
"""
# The charts the run of a test has rendered, and which a chart pull request may therefore bring.
RENDERED = {"activity-same.svg": "<svg>same</svg>", "activity-changed.svg": "<svg>new</svg>", "activity-added.svg": "<svg>added</svg>", "activity-heatmap-dark.svg": "<svg>dark</svg>"}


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
            "GITHUB_REPOSITORY_OWNER": "owner",
            "GITHUB_OUTPUT": str(self.base / "output"),
            "PR_LIST": str(self.base / "pull-requests.json"),
            "PR_NUMBER": "7",
            "DECLINED_HEAD": "",
            "LATE_HEAD": "",
            "CHECKS_STATUS": "0",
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

    def head(self, branch: str) -> str:
        return self.git(self.base / "remote.git", "rev-parse", f"refs/heads/{branch}")

    def commit(self, change: Callable[[Path], None], branch: str = "metrics") -> str:
        """Replace the branch by one commit on main that the change describes and return its head."""
        clone = Path(tempfile.mkdtemp(dir=self.base))
        self.git(self.base, "clone", "--quiet", "remote.git", str(clone))
        self.git(clone, "switch", "--quiet", "--force-create", branch)
        change(clone)
        self.git(clone, "add", "--all")
        self.git(clone, "commit", "--quiet", "--message=Published")
        self.git(self.base / "remote.git", "fetch", "--quiet", str(clone), f"+{branch}:{branch}")

        return self.head(branch)

    def files(self, **contents: str) -> Callable[[Path], None]:
        def change(clone: Path) -> None:
            for name, content in contents.items():
                path = clone / name.replace("__", "/")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)

        return change

    def publish(self, content: str = "<svg>new</svg>") -> str:
        return self.commit(self.files(**{"assets__activity-changed.svg": content}))

    def render(self, charts: dict[str, str] = RENDERED) -> None:
        for name, content in charts.items():
            (self.charts / name).write_text(content)

    def outputs(self) -> str:
        return (self.base / "output").read_text()

    def pull_requests(self, *items: tuple) -> None:
        """List pull requests given as number, one of open, closed or merged, the owner of the head and the base."""
        listed = [
            {
                "number": number,
                "state": state.upper(),
                "isCrossRepository": owner != "owner",
                "baseRefName": base[0] if base else "main",
            }
            for number, state, owner, *base in items
        ]
        (self.base / "pull-requests.json").write_text(json.dumps(listed))

    def test_an_absent_working_branch_is_created_from_main(self) -> None:
        # A branch whose name only ends in the same word is another branch.
        self.git(self.base / "remote.git", "branch", "other/metrics", "main")

        result = self.run_step("Ensure working branch exists")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(self.head("main"), self.head("metrics"))

    def test_a_present_working_branch_is_left_alone(self) -> None:
        head = self.publish()

        result = self.run_step("Ensure working branch exists")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", self.calls())
        self.assertEqual(head, self.head("metrics"))

    def test_a_failed_lookup_stops_the_run_instead_of_creating_the_branch(self) -> None:
        self.git(self.base / "work", "remote", "set-url", "origin", str(self.base / "missing.git"))

        result = self.run_step("Ensure working branch exists")

        self.assertNotEqual(0, result.returncode)
        self.assertNotIn("git/refs", self.calls())
        self.assertIn("Could not look up the branch metrics", result.stdout)

    def test_only_charts_that_differ_from_the_working_branch_are_committed_onto_it(self) -> None:
        head = self.publish("<svg>published</svg>")
        self.render()

        result = self.run_step("Commit the charts")

        self.assertEqual(0, result.returncode, result.stderr)
        payload = json.loads((self.base / "payload.json").read_text())["variables"]["input"]
        additions = {item["path"]: b64decode(item["contents"]).decode() for item in payload["fileChanges"]["additions"]}
        expected = {f"assets/{name}": content for name, content in RENDERED.items() if name != "activity-same.svg"}
        self.assertEqual(expected, additions)
        self.assertEqual({"repositoryNameWithOwner": "owner/repository", "branchName": "metrics"}, payload["branch"])
        self.assertEqual(head, payload["expectedHeadOid"])

    def test_charts_equal_to_the_working_branch_make_no_commit(self) -> None:
        self.publish()
        self.render({"activity-changed.svg": "<svg>new</svg>"})

        result = self.run_step("Commit the charts")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", self.calls())

    def test_a_render_without_a_chart_stops_the_run(self) -> None:
        self.publish()

        result = self.run_step("Commit the charts")

        self.assertNotEqual(0, result.returncode)
        self.assertIn("No chart was rendered", result.stdout)
        self.assertEqual("", self.calls())

    def test_the_latest_own_pull_request_decides_what_happens(self) -> None:
        head = self.publish()
        cases = {
            "an open one is used": ([(7, "open", "owner")], "", "number=7\n"),
            "a newer one of a fork is ignored": ([(7, "open", "owner"), (8, "open", "other")], "", "number=7\n"),
            "with one of a fork alone an own one is opened": ([(8, "open", "other")], "", "number=9\n"),
            "after a merged one a new one is opened": ([(7, "merged", "owner")], head, "number=9\n"),
            "the latest one counts": ([(6, "merged", "owner"), (7, "open", "owner")], "", "number=7\n"),
            "a merged one after a declined one counts": ([(6, "closed", "owner"), (7, "merged", "owner")], head, "number=9\n"),
            "one into another branch is not listed": ([(7, "open", "owner"), (8, "open", "owner", "other")], "", "number=7\n"),
            "a declined one stays declined": ([(7, "closed", "owner")], head, "number=\n"),
            "new content after a declined one is proposed": ([(7, "closed", "owner")], "0" * 40, "number=9\n"),
        }
        for name, (listed, declined, expected) in cases.items():
            with self.subTest(case=name):
                (self.base / "output").write_text("")
                self.pull_requests(*listed)
                self.environment["DECLINED_HEAD"] = declined

                result = self.run_step("Open pull request")

                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertEqual(expected, self.outputs())

    def test_a_pull_request_of_rendered_charts_is_merged_at_the_head_that_was_checked(self) -> None:
        names = ("activity-changed.svg", "activity-added.svg", "activity-heatmap-dark.svg")
        head = self.commit(self.files(**{f"assets__{name}": RENDERED[name] for name in names}))
        self.render()

        result = self.run_step("Wait for required checks and merge")

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn(f"pr merge 7 --repo owner/repository --squash --match-head-commit {head}\n", self.calls())

    def test_a_chart_pull_request_is_merged_although_main_has_moved_on(self) -> None:
        self.publish()
        self.commit(self.files(**{"README.md": "Moved on\n"}), branch="main")
        self.render()

        result = self.run_step("Wait for required checks and merge")

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("pr merge", self.calls())

    def test_a_branch_that_moves_while_the_checks_run_is_merged_only_at_the_checked_head(self) -> None:
        late = self.commit(self.files(**{"README.md": "Taken over\n"}))
        head = self.publish()
        self.render()
        self.environment["LATE_HEAD"] = late

        result = self.run_step("Wait for required checks and merge")

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn(f"--match-head-commit {head}\n", self.calls())

    def test_a_failed_required_check_stops_the_run_before_the_merge(self) -> None:
        self.publish()
        self.render()
        self.environment["CHECKS_STATUS"] = "1"

        result = self.run_step("Wait for required checks and merge")

        self.assertNotEqual(0, result.returncode)
        self.assertNotIn("pr merge", self.calls())

    def test_a_pull_request_with_anything_but_the_rendered_charts_is_not_merged(self) -> None:
        def link(clone: Path) -> None:
            (clone / "assets" / "activity-added.svg").symlink_to("../README.md")

        def executable(clone: Path) -> None:
            (clone / "assets" / "activity-same.svg").chmod(0o755)

        def deleted(clone: Path) -> None:
            (clone / "assets" / "activity-same.svg").unlink()

        def renamed(clone: Path) -> None:
            self.git(clone, "mv", "README.md", "assets/activity-added.svg")

        def moved(clone: Path) -> None:
            self.git(clone, "mv", "assets/activity-same.svg", "assets/activity-copy.svg")

        def removed(clone: Path) -> None:
            (clone / "README.md").unlink()

        changes = {
            "another file": self.files(**{"scripts__activity.py": "print()\n"}),
            "a deleted file that is no chart": removed,
            "another file listed before a rendered chart": self.files(
                **{".github__workflows__other.yml": "name: x\n", "assets__activity-changed.svg": "<svg>new</svg>"}
            ),
            "a workflow": self.files(**{".github__workflows__activity.yml": "name: x\n"}),
            "another asset": self.files(**{"assets__banner-dark.svg": "<svg/>"}),
            "a chart name with a suffix": self.files(**{"assets__activity-added.svg.sh": "x\n"}),
            "a chart name below another folder": self.files(**{"scripts__assets__activity-added.svg": "<svg>added</svg>"}),
            "a rendered chart outside the folder": self.files(**{"activity-added.svg": "<svg>added</svg>"}),
            "a chart this run did not render": self.files(**{"assets__activity-other.svg": "<svg/>"}),
            "another content than the rendered one": self.files(**{"assets__activity-added.svg": "<svg>foreign</svg>"}),
            "a link under a chart name": link,
            "an executable chart": executable,
            "a deleted chart": deleted,
            "a file renamed to a chart name": renamed,
            "a chart moved to another rendered name": moved,
        }
        # The second name has the content of the first, so only the removal tells the move apart from a new chart.
        self.render({**RENDERED, "activity-copy.svg": "<svg>same</svg>"})
        for name, change in changes.items():
            with self.subTest(change=name):
                (self.base / "gh.log").unlink(missing_ok=True)
                self.commit(change)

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
