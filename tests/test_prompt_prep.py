import importlib.util
import io
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "prompt_prep", Path(__file__).resolve().parent.parent / "scripts" / "prompt-prep.py"
)
pp = importlib.util.module_from_spec(_spec)
sys.modules["prompt_prep"] = pp  # required for @dataclass in a file-path-loaded module
_spec.loader.exec_module(pp)

# Sensitive-looking test data is assembled at runtime so this file itself stays clean to scan.
FAKE_KEY_LINE = "-----BEGIN " + "RSA PRIVATE KEY-----"
LUHN_CARD = "4111" + "1111" + "1111" + "1111"   # standard test number, Luhn-valid
NON_LUHN_16 = "4111" + "1111" + "1111" + "1112"
ROADMAP = """# Roadmap
### Next up
- [ ] Real configs (blocked: need layouts)
- [ ] Build the importer
- [ ] Build the sheets reader
"""


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        root = Path(t.name)
        self.repo = root / "myrepo"
        self.repo.mkdir()
        self.out = root / "out"
        self.out.mkdir()
        self.sh("init", "-q", "-b", "main")
        self.write("README.md", "hi\n")
        self.write("ROADMAP.md", ROADMAP)
        self.write(".gitignore", "*.pdf\ndata/\n")
        self.commit("init")

    def sh(self, *args):
        return subprocess.run(["git", "-c", "user.email=t@t.t", "-c", "user.name=t", *args],
                              cwd=self.repo, capture_output=True, check=True)

    def write(self, name, text):
        p = self.repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def commit(self, msg):
        self.sh("add", "-A")
        self.sh("commit", "-qm", msg)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pp.main(["--repo", str(self.repo), "--out", str(self.out), *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def snaps(self):
        return sorted(p.name for p in self.out.iterdir())


class TestSnapshot(Base):
    def test_clean_repo_makes_named_snapshot_and_prompt(self):
        code, out, err = self.run_main()
        self.assertEqual(code, 0, err)
        sha = self.sh("rev-parse", "--short=7", "HEAD").stdout.decode().strip()
        self.assertEqual(self.snaps(), [f"snap-myrepo-{sha}.tar.gz"])
        with tarfile.open(self.out / self.snaps()[0]) as tf:
            self.assertIn("ROADMAP.md", {m.name.removeprefix("./") for m in tf.getmembers()})
        self.assertIn(sha, out)
        self.assertIn("Build the importer", out)          # first UNBLOCKED roadmap item
        self.assertNotIn("Real configs", out.split("Task:")[1].splitlines()[0])
        self.assertIn("apply_drop.py", out)

    def test_name_cannot_match_apply_drop_glob(self):
        self.run_main()
        self.assertFalse(self.snaps()[0].startswith("checksum"))
        self.assertTrue(self.snaps()[0].startswith("snap-"))

    def test_gitignored_data_never_in_snapshot(self):
        self.write("data/real_statement.txt", "secret stuff")
        (self.repo / "stmt.pdf").write_bytes(b"%PDF fake")
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        with tarfile.open(self.out / self.snaps()[0]) as tf:
            names = " ".join(m.name for m in tf.getmembers())
        self.assertNotIn("real_statement", names)
        self.assertNotIn("stmt.pdf", names)

    def test_detached_head_wording(self):
        self.sh("checkout", "-q", "--detach")
        _, out, _ = self.run_main()
        self.assertNotIn(" on HEAD", out)
        self.assertIn("snapshot of my repo at commit", out)

    def test_branch_name_in_prompt(self):
        _, out, _ = self.run_main()
        self.assertIn("on main", out)

    def test_custom_task(self):
        _, out, _ = self.run_main("--task", "Do the thing")
        self.assertIn("Task: Do the thing", out)

    def test_dry_run_creates_nothing(self):
        code, out, _ = self.run_main("-n")
        self.assertEqual(code, 0)
        self.assertEqual(self.snaps(), [])
        self.assertIn("Would create", out)


class TestSafetyChecks(Base):
    def test_committed_sensitive_filename_refused(self):
        (self.repo / "stmt.pdf").write_bytes(b"%PDF fake")
        self.sh("add", "-f", "stmt.pdf")
        self.commit("oops")
        code, _, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("stmt.pdf", err)
        self.assertEqual(self.snaps(), [])
        self.assertEqual(self.run_main("--allow-sensitive")[0], 0)

    def test_private_key_content_refused_without_echoing_it(self):
        self.write("notes.txt", f"line1\n{FAKE_KEY_LINE}\nMIIEvQIBADANBgkq\n")
        self.commit("add notes")
        code, _, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("notes.txt:2", err)
        self.assertIn("private key", err)
        self.assertNotIn("MIIEvQ", err)
        self.assertEqual(self.snaps(), [])

    def test_luhn_valid_card_flagged_but_not_lookalikes(self):
        self.write("ok.txt", f"order {NON_LUHN_16}\nrange 2026-01-01 2026-01-02 2026-01-03\nref 998877\n")
        self.commit("lookalikes")
        self.assertEqual(self.run_main()[0], 0)
        self.write("card.txt", f"cc: {LUHN_CARD[:4]} {LUHN_CARD[4:8]} {LUHN_CARD[8:12]} {LUHN_CARD[12:]}\n")
        self.commit("card")
        code, _, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("card.txt:1", err)
        self.assertNotIn(LUHN_CARD[:8], err)

    def test_luhn_function(self):
        self.assertTrue(pp.luhn_ok(LUHN_CARD))
        self.assertFalse(pp.luhn_ok(NON_LUHN_16))

    def test_dirty_tree_refused_then_allowed(self):
        self.write("README.md", "edited\n")
        code, _, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("README.md", err)
        self.assertEqual(self.run_main("--allow-dirty")[0], 0)

    def test_untracked_file_counts_as_dirty(self):
        self.write("newfile.py", "x=1\n")
        code, _, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("newfile.py", err)

    def test_wip_includes_tracked_diff_and_scans_it(self):
        self.write("README.md", "edited line\n")
        code, out, err = self.run_main("--wip")
        self.assertEqual(code, 0, err)
        wip = [n for n in self.snaps() if n.endswith(".wip.diff")]
        self.assertEqual(len(wip), 1)
        self.assertIn("edited line", (self.out / wip[0]).read_text())
        self.assertIn(wip[0], out)  # prompt mentions it
        for f in self.out.iterdir():
            f.unlink()
        self.write("README.md", f"{FAKE_KEY_LINE}\n")
        self.assertEqual(self.run_main("--wip")[0], 1)

    def test_not_a_repo_and_no_commits(self):
        with tempfile.TemporaryDirectory() as d:
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(pp.main(["--repo", d, "--out", str(self.out)]), 1)
                self.assertIn("not inside a git repository", err.getvalue())
                subprocess.run(["git", "init", "-q"], cwd=d, check=True)
                self.assertEqual(pp.main(["--repo", d, "--out", str(self.out)]), 1)
                self.assertIn("no commits", err.getvalue())


class TestIntegrityDigest(Base):
    def add_integrity_script(self):
        src = Path(__file__).resolve().parent.parent / "scripts" / "integrity.py"
        self.write("scripts/integrity.py", src.read_text())
        self.commit("add integrity")

    def test_no_digest_when_repo_lacks_integrity_script(self):
        _, out, _ = self.run_main()
        self.assertNotIn("integrity.py", out)

    def test_prompt_carries_digest_that_verifies_against_extracted_snapshot(self):
        self.add_integrity_script()
        code, out, err = self.run_main()
        self.assertEqual(code, 0, err)
        digest = re.search(r"integrity.py verify ([0-9a-f]{12}) \.", out).group(1)
        self.assertIn(f"Snapshot integrity digest: {digest}", out)
        self.assertIn("integrity.py manifest", out)     # end-of-session instruction
        extracted = self.out.parent / "extracted"
        extracted.mkdir()
        subprocess.run(["tar", "xzf", str(self.out / self.snaps()[0]), "-C", str(extracted)], check=True)
        integ = pp.load_integrity()
        self.assertEqual(integ.from_dir(extracted).digest, digest)      # what Claude's sandbox will compute
        self.assertEqual(integ.from_dir(self.repo).digest, digest)      # what your clean repo computes


class TestPrune(Base):
    def test_prune_removes_only_older_snapshots_of_this_repo(self):
        old = self.out / "snap-myrepo-aaaaaaa.tar.gz"
        other = self.out / "snap-otherrepo-bbbbbbb.tar.gz"
        keepme = self.out / "notes.txt"
        for f in (old, other, keepme):
            f.write_text("x")
        code, out, _ = self.run_main("--prune")
        self.assertEqual(code, 0)
        self.assertFalse(old.exists())
        self.assertTrue(other.exists() and keepme.exists())


class TestRoadmapParsing(Base):
    def test_no_roadmap_warns_and_still_works(self):
        self.sh("rm", "-q", "ROADMAP.md")
        self.commit("remove roadmap")
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("WARNING: no ROADMAP.md", out)
        self.assertIn("propose the best next step", out)


if __name__ == "__main__":
    unittest.main()
