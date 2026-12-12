import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from saveguardian import backup, paths as P  # noqa: E402


def make_tree(root, files):
    for rel, data in files.items():
        p = Path(root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.pc1 = self.t / "pc1"
        self.dest = self.t / "backups"
        make_tree(self.pc1 / "AppData" / "EldenRing", {"ER0000.sl2": b"save-slot-1" * 1000, "sub/ER0000.sl2.bak": b"bak"})
        make_tree(self.pc1 / "Docs" / "Rockstar" / "Profiles", {"SGTA50000": b"gta-save"})
        (self.pc1 / "Docs" / "Skyrim").mkdir(parents=True)
        self.env1 = {"APPDATA": [self.pc1 / "AppData"], "DOCUMENTS": [self.pc1 / "Docs"], "USERPROFILE": [self.pc1]}
        self.r1 = P.Resolver(self.env1)
        self.games = [
            {"id": "eldenring", "name": "Elden Ring", "entries": [{"path": "{APPDATA}/EldenRing", "abs": self.pc1 / "AppData" / "EldenRing"}]},
            {"id": "gtav", "name": "GTA V", "entries": [{"path": "{DOCUMENTS}/Rockstar/Profiles", "abs": self.pc1 / "Docs" / "Rockstar" / "Profiles"}]}]

    def tearDown(self):
        self.tmp.cleanup()


class TestBackupRestore(Base):
    def test_backup_manifest_and_verify(self):
        res = backup.create_backup(self.games, self.dest)
        z = Path(res["path"])
        self.assertTrue(z.exists() and z.name.startswith("SaveGuardian_"))
        self.assertEqual((res["games"], res["files"]), (2, 3))
        self.assertEqual(list(self.dest.glob("*.part")), [])
        with zipfile.ZipFile(z) as zf:
            names = zf.namelist()
        self.assertIn("data/eldenring/0/ER0000.sl2", names)
        self.assertIn("data/eldenring/0/sub/ER0000.sl2.bak", names)
        m = backup.read_manifest(z)
        self.assertEqual([g["id"] for g in m["games"]], ["eldenring", "gtav"])
        self.assertEqual(m["games"][0]["entries"][0]["path"], "{APPDATA}/EldenRing")   # token مش مسار مطلق
        self.assertNotIn(str(self.pc1), json.dumps(m))
        self.assertTrue(backup.verify(z)["ok"])
        self.assertEqual(len(backup.list_backups(self.dest)), 1)

    def test_restore_on_another_pc_with_different_paths(self):
        z = Path(backup.create_backup(self.games, self.dest)["path"])
        pc2 = self.t / "pc2_other_user"
        r2 = P.Resolver({"APPDATA": [pc2 / "Roaming"], "DOCUMENTS": [pc2 / "OneDrive" / "Documents"], "USERPROFILE": [pc2]})
        items = backup.plan_restore(backup.read_manifest(z), {"eldenring", "gtav"}, r2)
        self.assertTrue(all(not i["blocked"] and not i["exists"] for i in items))
        res = backup.restore(z, items, safety_dir=self.t / "safety")
        self.assertEqual((res["files"], res["errors"], res["snapshot"]), (3, [], None))   # مفيش موجود ← مفيش نسخة أمان
        self.assertEqual((pc2 / "Roaming" / "EldenRing" / "ER0000.sl2").read_bytes(), b"save-slot-1" * 1000)
        self.assertEqual((pc2 / "OneDrive" / "Documents" / "Rockstar" / "Profiles" / "SGTA50000").read_bytes(), b"gta-save")

    def test_restore_over_existing_makes_safety_snapshot(self):
        z = Path(backup.create_backup(self.games[:1], self.dest)["path"])
        (self.pc1 / "AppData" / "EldenRing" / "ER0000.sl2").write_bytes(b"CORRUPTED NEW")
        items = backup.plan_restore(backup.read_manifest(z), {"eldenring"}, self.r1)
        self.assertTrue(items[0]["exists"])
        res = backup.restore(z, items, safety_dir=self.t / "safety")
        self.assertEqual((self.pc1 / "AppData" / "EldenRing" / "ER0000.sl2").read_bytes(), b"save-slot-1" * 1000)
        snap = Path(res["snapshot"])
        self.assertTrue(snap.name.startswith("PreRestore_"))
        with zipfile.ZipFile(snap) as zf:   # النسخة الأمان فيها الملف "التالف" القديم، فتقدر ترجّعه
            self.assertEqual(zf.read("data/eldenring/0/ER0000.sl2"), b"CORRUPTED NEW")

    def test_mtime_preserved(self):
        f = self.pc1 / "AppData" / "EldenRing" / "ER0000.sl2"
        old = time.time() - 40 * 86400
        os.utime(f, (old, old))
        z = Path(backup.create_backup(self.games[:1], self.dest)["path"])
        pc2 = self.t / "p2"
        r2 = P.Resolver({"APPDATA": [pc2]})
        backup.restore(z, backup.plan_restore(backup.read_manifest(z), {"eldenring"}, r2), safety_dir=self.t / "s")
        self.assertAlmostEqual((pc2 / "EldenRing" / "ER0000.sl2").stat().st_mtime, old, delta=3)

    def test_single_file_entry(self):
        make_tree(self.pc1 / "Docs", {"GTA San Andreas User Files/GTASAsf1.b": b"sa"})
        f = self.pc1 / "Docs" / "GTA San Andreas User Files" / "GTASAsf1.b"
        z = Path(backup.create_backup([{"id": "sa", "name": "SA", "entries": [{"path": "{DOCUMENTS}/GTA San Andreas User Files/GTASAsf1.b", "abs": f}]}], self.dest)["path"])
        pc2 = self.t / "x"
        r2 = P.Resolver({"DOCUMENTS": [pc2]})
        backup.restore(z, backup.plan_restore(backup.read_manifest(z), {"sa"}, r2), safety_dir=self.t / "s")
        self.assertEqual((pc2 / "GTA San Andreas User Files" / "GTASAsf1.b").read_bytes(), b"sa")

    def test_empty_and_cancel(self):
        with self.assertRaises(backup.BackupError):
            backup.create_backup([{"id": "e", "name": "E", "entries": [{"path": "{DOCUMENTS}/Skyrim", "abs": self.pc1 / "Docs" / "Skyrim"}]}], self.dest)
        ev = threading.Event()
        ev.set()
        with self.assertRaises(backup.BackupError):
            backup.create_backup(self.games, self.dest, cancel=ev)
        self.assertEqual(list(self.dest.glob("*.part")) + list(self.dest.glob("*.zip")), [])   # مفيش بواقي

    def test_prune_only_touches_own_files(self):
        for i in range(5):
            res = backup.create_backup(self.games, self.dest, now=1_700_000_000 + i * 100)
            os.utime(res["path"], (1_700_000_000 + i * 100,) * 2)
        (self.dest / "my-holiday-photos.zip").write_bytes(b"not ours")
        removed = backup.prune(self.dest, 2)
        self.assertEqual(len(removed), 3)
        self.assertEqual(len(list(self.dest.glob("SaveGuardian_*.zip"))), 2)
        self.assertTrue((self.dest / "my-holiday-photos.zip").exists())


class TestMaliciousArchives(Base):
    def forge(self, manifest_games, members):
        p = self.t / "evil.zip"
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"app": "SaveGuardian", "format": 1, "created": 1, "games": manifest_games}))
            for name, data in members.items():
                zf.writestr(name, data)
        return p

    def test_zip_slip_blocked(self):
        g = [{"id": "g", "name": "G", "entries": [{"idx": 0, "path": "{APPDATA}/Game", "kind": "dir", "files": 3, "bytes": 9}]}]
        z = self.forge(g, {"data/g/0/ok.sav": b"ok", "data/g/0/../../evil.txt": b"x", "data/g/0/..\\..\\evil2.txt": b"x", "data/g/0/C:/evil3.txt": b"x"})
        r = P.Resolver({"APPDATA": [self.t / "Roaming"]})
        res = backup.restore(z, backup.plan_restore(backup.read_manifest(z), {"g"}, r), safety_dir=self.t / "s")
        self.assertTrue((self.t / "Roaming" / "Game" / "ok.sav").exists())
        self.assertFalse((self.t / "evil.txt").exists() or (self.t / "Roaming" / "evil.txt").exists())
        self.assertGreaterEqual(len(res["errors"]), 3)

    def test_bad_manifest_paths_blocked(self):
        entries = [{"idx": i, "path": p, "kind": "dir", "files": 1, "bytes": 1} for i, p in
                   enumerate(["{APPDATA}/../../Windows", "{NOPE}/x", "abs:relative/path", "{APPDATA}/C:/Windows"])]
        z = self.forge([{"id": "g", "name": "G", "entries": entries}], {})
        items = backup.plan_restore(backup.read_manifest(z), {"g"}, P.Resolver({"APPDATA": [self.t / "A"]}))
        self.assertTrue(all(i["blocked"] for i in items), [i["blocked"] for i in items])
        with self.assertRaises(backup.BackupError):
            backup.restore(z, items, safety_dir=self.t / "s")

    def test_system_and_startup_dirs_blocked(self):
        os.environ["SystemRoot"] = str(self.t / "Windows")
        try:
            self.assertIsNotNone(backup.blocked_target(self.t / "Windows" / "System32"))
        finally:
            del os.environ["SystemRoot"]
        self.assertIsNotNone(backup.blocked_target(Path("C:/Users/x/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup")))
        self.assertIsNone(backup.blocked_target(self.t / "Roaming" / "EldenRing"))

    def test_not_our_archive(self):
        p = self.t / "random.zip"
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("a.txt", "hi")
        with self.assertRaises(backup.BackupError):
            backup.read_manifest(p)
        (self.t / "garbage.zip").write_bytes(b"not a zip")
        with self.assertRaises(backup.BackupError):
            backup.read_manifest(self.t / "garbage.zip")

    def test_verify_detects_tampering(self):
        z = Path(backup.create_backup(self.games, self.dest)["path"])
        with zipfile.ZipFile(z) as zf:
            info = zf.getinfo("data/eldenring/0/ER0000.sl2")
        raw = bytearray(z.read_bytes())
        pos = info.header_offset + 30 + len(info.filename.encode()) + 5   # جوه بيانات الملف نفسه
        raw[pos] ^= 0xFF
        z.write_bytes(bytes(raw))
        self.assertFalse(backup.verify(z)["ok"])


if __name__ == "__main__":
    unittest.main()
