import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.e2 import run_60_slot_batch as batch


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root / "plan.csv"
        self.registry = self.root / "registry.json"
        self.register([])
        with batch.PLAN.open() as stream:
            self.rows = list(csv.DictReader(stream))

    def register(self, entries):
        self.registry.write_text(json.dumps(dict(schema="tag_ch2_run_identity_registry_v1",
                                                 reservations=entries)))

    def save(self):
        with self.plan.open("w") as stream:
            writer = csv.DictWriter(stream, batch.FIELDS)
            writer.writeheader()
            writer.writerows(self.rows)

    def populate(self):
        for row in self.rows:
            seed = int(row["block"]) + 20000
            start = batch.resolve_scene_start(batch.ROOT, row["scene"], row["alias"])
            row.update(seed=str(seed), run_id=str(900000 + int(row["slot"])),
                       evidence=str(self.root / ("run " + row["slot"])),
                       plan_key=batch.make_plan_key(start, row["algorithm_id"],
                                                    int(row["repetition"]), seed))

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "scripts.e2.run_60_slot_batch",
                               "--plan", str(self.plan), *args], cwd=batch.ROOT,
                              text=True, capture_output=True)

    def test_template(self):
        self.save()
        rows = batch.audit(self.plan, self.registry)
        self.assertEqual(len(rows), 60)
        self.assertEqual(sum(r["interface"] == "ENGINEERING_PILOT_ONLY" for r in rows), 40)
        self.assertTrue(all(not r["executable"] and r["identity"] == "UNSET" for r in rows))
        proc = self.cli("--dry-run", "--blocks", "2")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([json.loads(s)["slot"] for s in proc.stdout.splitlines()], list(range(6,11)))
        self.assertEqual(self.cli("--execute").returncode, 2)

    def test_filter_cannot_hide_bad_row(self):
        for key, value in dict(slot="1", interface="READY", method="J", status="COMPLETED",
                               start_delivery="UNKNOWN", run_id="1").items():
            with self.subTest(key=key):
                old = self.rows[-1][key]
                self.rows[-1][key] = value
                self.save()
                proc = self.cli("--dry-run", "--slots", "1")
                self.assertEqual(proc.returncode, 2)
                self.assertIn("60", proc.stderr.splitlines()[-1])
                self.assertFalse(proc.stdout)
                self.rows[-1][key] = old

    def test_identity(self):
        self.populate()
        self.save()
        before = self.registry.read_bytes(), self.plan.read_bytes()
        self.assertEqual(len(batch.audit(self.plan, self.registry)), 60)
        self.assertEqual(before, (self.registry.read_bytes(), self.plan.read_bytes()))
        self.assertEqual(len(list(self.root.iterdir())), 2)
        first, second = self.rows[:2]
        for field, reason in [("plan_key","PLAN_KEY"), ("run_id","RUN_ID"), ("evidence","EVIDENCE")]:
            self.register([{"run_id": 999999, "output" if field=="evidence" else field: first[field]}])
            with self.assertRaisesRegex(ValueError, reason + "_CONFLICT 1"):
                batch.audit(self.plan, self.registry)
        self.register([])
        for field, value, reason in [("seed","42","BLOCK_SEED"), ("run_id",first["run_id"],"RUN_ID"),
                                     ("plan_key","bad","PLAN_KEY"), ("evidence",first["evidence"],"EVIDENCE")]:
            old = second[field]
            second[field] = value
            self.save()
            with self.assertRaisesRegex(ValueError, reason + "_CONFLICT 2"):
                batch.audit(self.plan, self.registry)
            second[field] = old
