"""Tools/AutoUpdate/update.sh in a sandbox: a made-up repository whose build and tests are stand-ins.

The updater installs main into the user's Applications folder by itself, so it must never install
a build whose tests fail, must keep the copy it replaces, and must be able to put it back. These
tests run the real script against a throwaway origin, home folder and process list. They never
touch the real app, the real process list or the network.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UPDATE = ROOT / "Tools" / "AutoUpdate" / "update.sh"

BUILD = """#!/bin/bash
# Stand-in for scripts/build-app.sh: an "app" that names the commit it was built from.
set -e
[ ! -f BUILD_FAILS ] || exit 1
mkdir -p "$1/Contents/MacOS"
git rev-parse HEAD >"$1/Contents/commit"
"""

TESTS = """#!/bin/bash
# Stand-in for scripts/test-all.sh.
if [ -f TESTS_FAIL ]; then echo "1 test failed"; exit 1; fi
echo "all passed"
"""


@unittest.skipUnless(shutil.which("bash") and shutil.which("git"), "needs bash and git")
class AutoUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wm-update-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.updater = self.home / "Library" / "Application Support" / "WizardModeMac" / "updater"
        self.app = self.tmp / "Applications" / "WizardModeMac.app"
        self.processes = self.tmp / "processes"
        self.processes.write_text("")
        self.work = self.tmp / "work"
        self.git("init", "-q", "--bare", "-b", "main", str(self.tmp / "origin.git"), cwd=self.tmp)
        self.git("init", "-q", "-b", "main", str(self.work), cwd=self.tmp)
        (self.work / "scripts").mkdir()
        (self.work / "Tools" / "AutoUpdate").mkdir(parents=True)
        for name, text in (("scripts/build-app.sh", BUILD), ("scripts/test-all.sh", TESTS)):
            path = self.work / name
            path.write_text(text)
            path.chmod(0o755)
        shutil.copy(UPDATE, self.work / "Tools" / "AutoUpdate" / "update.sh")
        self.git("remote", "add", "origin", str(self.tmp / "origin.git"))
        self.first = self.commit("first")
        self.updater.mkdir(parents=True)
        self.git("clone", "-q", str(self.tmp / "origin.git"), str(self.updater / "repo"), cwd=self.tmp)

    def git(self, *args, cwd=None):
        env = dict(os.environ, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        return subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=cwd or self.work, env=env,
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message, *, tests_fail=False, marker=None):
        failing = self.work / "TESTS_FAIL"
        if tests_fail:
            failing.write_text("")
        elif failing.exists():
            failing.unlink()
        (self.work / "change.txt").write_text(marker or message)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        self.git("push", "-q", "origin", "main")
        return self.git("rev-parse", "HEAD")

    def update(self, *args):
        env = dict(os.environ, HOME=str(self.home), WIZARDMODE_INSTALLED_APP=str(self.app),
                   WIZARDMODE_UPDATER_PROCESSES=str(self.processes), GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["/bin/bash", str(UPDATE), *args], env=env, capture_output=True, text=True, timeout=60)

    def installed(self):
        path = self.app / "Contents" / "commit"
        return path.read_text().strip() if path.exists() else None

    def state(self):
        return json.loads((self.updater / "state.json").read_text())

    def test_installs_a_commit_whose_tests_pass(self):
        self.update()
        self.assertEqual(self.installed(), self.first)
        self.assertEqual(self.state()["state"], "installed")
        self.assertEqual((self.updater / "installed-commit").read_text().strip(), self.first)
        self.update()
        self.assertEqual(self.state()["state"], "upToDate")

    def test_never_installs_a_commit_whose_tests_fail(self):
        self.update()
        broken = self.commit("broken", tests_fail=True)
        self.update()
        self.assertEqual(self.installed(), self.first, "the installed app is unchanged")
        self.assertEqual(self.state()["state"], "testsFailed")
        self.assertIn(broken[:7], self.state()["message"])
        log = (self.updater / "update.log").read_text()
        self.assertIn("tests failed", log)
        builds = log.count("building")
        self.update()
        self.assertEqual((self.updater / "update.log").read_text().count("building"), builds,
                         "the same commit is not built again until main moves")
        fixed = self.commit("fixed")
        self.update()
        self.assertEqual(self.installed(), fixed)

    def test_waits_for_the_app_then_installs_on_request(self):
        self.update()
        self.processes.write_text("/x/WizardModeMac.app/Contents/MacOS/WizardModeMac\n")
        second = self.commit("second")
        self.update()
        self.assertEqual(self.installed(), self.first, "never swapped under a running app")
        self.assertEqual(self.state()["state"], "ready")
        self.assertEqual(self.state()["ready"], second)
        done = self.update("--install")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.installed(), second)
        self.assertEqual(self.state()["previous"], self.first)
        self.assertTrue(self.state()["hasPrevious"])

    def test_nothing_is_built_while_the_engine_or_the_game_runs(self):
        self.update()
        self.commit("second")
        builds = (self.updater / "update.log").read_text().count("building")
        for process in ("Z:\\runtime\\pyrun.exe Engine\\engine.py", "WizardGraphicalClient.exe"):
            self.processes.write_text(process + "\n")
            self.update()
            self.assertEqual(self.state()["state"], "waiting")
            self.assertEqual((self.updater / "update.log").read_text().count("building"), builds, "no build while " + process)
            self.assertEqual(self.installed(), self.first)
            refused = self.update("--install")
            self.assertNotEqual(refused.returncode, 0)
        self.processes.write_text("")
        self.update()
        self.assertEqual(self.state()["state"], "installed")

    def test_going_back_restores_the_previous_copy_and_skips_the_version_left(self):
        self.update()
        second = self.commit("second")
        self.update()
        self.assertEqual(self.installed(), second)
        back = self.update("--rollback")
        self.assertEqual(back.returncode, 0, back.stdout + back.stderr)
        self.assertEqual(self.installed(), self.first)
        self.assertEqual(self.state()["state"], "rolledBack")
        self.update()
        self.assertEqual(self.installed(), self.first, "the version gone back from is not installed again")
        self.assertEqual(self.state()["state"], "held")
        third = self.commit("third")
        self.update()
        self.assertEqual(self.installed(), third, "the next change on main installs as usual")

    def test_going_back_without_a_previous_copy_says_so(self):
        result = self.update("--rollback")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no previous version", result.stdout)

    def test_the_updater_refreshes_itself_from_the_commit_it_installs(self):
        newer = UPDATE.read_text().replace("# (install.sh).", "# (install.sh). Newer copy.", 1)
        (self.work / "Tools" / "AutoUpdate" / "update.sh").write_text(newer)
        self.commit("newer updater")
        self.update()
        self.assertIn("Newer copy.", (self.updater / "update.sh").read_text())


if __name__ == "__main__":
    unittest.main()
