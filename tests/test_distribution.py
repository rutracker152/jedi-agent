"""Проверки дистрибутива и личных данных на вымышленных примерах."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "jedi" / "scripts"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cli(script, *args, **options):
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(script), *map(str, args)],
        capture_output=True, encoding="utf-8", **options,
    )


class DistributionTests(unittest.TestCase):
    def test_clean_build_and_install(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            source = work / "исходники"
            public_files = load(ROOT / "build.py").FILES
            for name in public_files:
                dest = source / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, dest)
            # Производственная папка может содержать случайные локальные файлы.
            (source / ".env").write_bytes(b"test fixture")
            (source / "skills" / "jedi" / "private.sqlite").write_bytes(b"test fixture")
            first, second = work / "first", work / "second"
            for output in (first, second):
                cli(source / "build.py", output, check=True)
            self.assertEqual(
                (first / "jedi-agent.zip").read_bytes(), (second / "jedi-agent.zip").read_bytes()
            )
            self.assertEqual(
                (first / "JEDI.md").read_text(encoding="utf-8"),
                (ROOT / "JEDI.md").read_text(encoding="utf-8"),
            )
            with ZipFile(first / "jedi-agent.zip") as archive:
                names = archive.namelist()
                self.assertCountEqual(names, ["jedi-agent/" + f for f in (*public_files, "JEDI.md")])
                self.assertNotIn("jedi-agent/.env", names)
                self.assertNotIn("jedi-agent/skills/jedi/private.sqlite", names)
                self.assertEqual(archive.read("jedi-agent/JEDI.md"), (first / "JEDI.md").read_bytes())
                archive.extractall(work / "unzipped")
            package = work / "unzipped" / "jedi-agent"
            target = work / "личный профиль" / "skills" / "jedi"
            for _ in range(2):
                cli(package / "install.py", target, check=True)
            skill = package / "skills" / "jedi"
            for file in skill.rglob("*"):
                if file.is_file():
                    self.assertEqual((target / file.relative_to(skill)).read_bytes(), file.read_bytes())
            chosen = target / "SKILL.md"
            chosen.write_text("Моя правка", encoding="utf-8")
            self.assertNotEqual(cli(package / "install.py", target).returncode, 0)
            self.assertEqual(chosen.read_text(encoding="utf-8"), "Моя правка")

    def test_retry_keeps_one_updated_task(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "дела.sqlite"

            def task(*args):
                return json.loads(cli(SCRIPTS / "tasks.py", "--db", db, *args, check=True).stdout)

            task("init")
            capture = ("capture", "--op", "example-1", "--text", "Жду эскиз")
            item = task(*capture)
            revised = task("update", item["id"], "--rev", item["rev"], "--kind", "wait", "--check", "2027-01-11")
            self.assertEqual(task(*capture), revised)
            stale = cli(SCRIPTS / "tasks.py", "--db", db, "complete", item["id"], "--rev", item["rev"])
            self.assertNotEqual(stale.returncode, 0)
            self.assertEqual(task("list"), [revised])
            self.assertEqual(revised["check_on"], "2027-01-11")
            self.assertIsNone(revised["due"])
            self.assertIsNone(revised["desired"])

    def test_pause_and_parallel_reminders(self):
        gate = load(SCRIPTS / "checkins.py")
        at = datetime(2027, 1, 11, 9, 1, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            base = ["--db", str(Path(tmp) / "reminders.sqlite"), "--owner", "demo"]

            def check(*args):
                return gate.run(gate.parser().parse_args([*base, *args]), now=at)

            configured = check("configure", "morning", "--tz", "UTC", "--days", "mon", "--at", "09:00",
                               "--recipient", "test-private")
            version = configured["routines"][0]["version"]
            claim = ("claim", "morning", "--version", version, "--scheduled-date", "2027-01-11",
                     "--recipient", "test-private")
            check("pause", "morning", "--today")
            self.assertEqual(check(*claim)["reason"], "paused")
            check("resume", "morning")
            ready = Barrier(4)

            def attempt(_):
                ready.wait(timeout=10)
                return check(*claim)["status"]

            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertCountEqual(pool.map(attempt, range(4)), ["send", "silent", "silent", "silent"])


if __name__ == "__main__":
    unittest.main()
