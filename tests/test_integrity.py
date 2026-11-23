import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location(
    "integrity", Path(__file__).resolve().parent.parent / "scripts" / "integrity.py"
)
ig = importlib.util.module_from_spec(_spec)
sys.modules["integrity"] = ig
_spec.loader.exec_module(ig)


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.repo = self.root / "proj"
        self.repo.mkdir()
        self.sh("init", "-q", "-b", "main")
        self.write("a.txt", "alpha\n")
        self.write("pkg/b.py", "print('b')\n")
        self.write("my notes.txt", "spaces in name\n")
        self.write(".gitignore", "secret/\n")
        self.sh("add", "-A")
        self.sh("commit", "-qm", "init")

    def sh(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.email=t@t.t", "-c", "user.name=t", *args],
                              cwd=cwd or self.repo, capture_output=True, check=True)

    def write(self, name, text, base=None):
        p = (base or self.repo) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def run_main(self, *args, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            if stdin is not None:
                with mock.patch("sys.stdin", io.StringIO(stdin)):
                    code = ig.main([str(a) for a in args])
            else:
                code = ig.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def archive(self, name="snap.tar") -> Path:
        tar = self.root / name
        self.sh("archive", "--format=tar", "-o", str(tar), "HEAD")
        return tar


class TestSources(Base):
    def test_all_sources_agree_for_a_clean_repo(self):
        d_work = ig.from_dir(self.repo).digest
        d_head = ig.from_head(self.repo).digest
        d_tar = ig.from_tar(self.archive()).digest
        extracted = self.root / "extracted"
        extracted.mkdir()
        subprocess.run(["tar", "xf", str(self.archive()), "-C", str(extracted)], check=True)
        (extracted / "__pycache__").mkdir()
        (extracted / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"junk")
        (extracted / ".DS_Store").write_bytes(b"junk")
        d_dir = ig.from_dir(extracted).digest  # non-git directory walk
        self.assertEqual(len({d_work, d_head, d_tar, d_dir}), 1)

    def test_untracked_and_ignored_handling(self):
        base = ig.from_dir(self.repo).digest
        self.write("scratch.txt", "untracked\n")
        self.write("secret/x.txt", "ignored\n")
        self.assertEqual(ig.from_dir(self.repo).digest, base)  # default: tracked only
        with_untracked = ig.from_dir(self.repo, untracked=True)
        self.assertIn("scratch.txt", with_untracked.files)
        self.assertNotIn("secret/x.txt", with_untracked.files)  # ignored stays out
        self.assertIn("1 untracked", ig.from_dir(self.repo).meta["state"])

    def test_uncommitted_edit_is_drift_in_worktree_but_not_in_head(self):
        clean = ig.from_dir(self.repo).digest
        self.write("a.txt", "edited\n")
        self.assertNotEqual(ig.from_dir(self.repo).digest, clean)
        self.assertEqual(ig.from_head(self.repo).digest, clean)
        self.assertIn("1 modified", ig.from_dir(self.repo).meta["state"])

    def test_executable_bit_matters(self):
        before = ig.from_dir(self.repo)
        os.chmod(self.repo / "a.txt", 0o755)
        after = ig.from_dir(self.repo)
        self.assertNotEqual(before.digest, after.digest)
        self.assertEqual(ig.diff(before, after)["mode"], ["a.txt"])

    def test_deleted_tracked_file_is_reported_missing(self):
        (self.repo / "a.txt").unlink()
        d = ig.diff(ig.from_head(self.repo), ig.from_dir(self.repo))
        self.assertEqual(d["only_a"], ["a.txt"])

    def test_symlink_recorded_with_l_mode(self):
        plain = self.root / "plain"
        plain.mkdir()
        (plain / "real.txt").write_text("x")
        os.symlink("real.txt", plain / "link")
        m = ig.from_dir(plain)
        self.assertEqual(m.files["link"][1], "l")
        self.assertEqual(m.files["real.txt"][1], "-")

    def test_tree_hash_only_when_clean(self):
        self.assertIn("tree", ig.from_dir(self.repo).meta)
        self.write("a.txt", "edited\n")
        self.assertNotIn("tree", ig.from_dir(self.repo).meta)


class TestManifestText(Base):
    def test_roundtrip_including_spaces_in_paths(self):
        m = ig.from_dir(self.repo)
        m2 = ig.Manifest.from_text(m.to_text())
        self.assertEqual(m.files, m2.files)
        self.assertEqual(m.digest, m2.digest)
        self.assertIn("my notes.txt", m2.files)

    def test_truncated_paste_is_detected(self):
        lines = ig.from_dir(self.repo).to_text().splitlines()
        with self.assertRaises(ig.IntegrityError) as cm:
            ig.Manifest.from_text("\n".join(lines[:-1]))
        self.assertIn("digest mismatch", str(cm.exception))

    def test_edited_line_is_detected(self):
        text = ig.from_dir(self.repo).to_text().splitlines()
        i = next(i for i, l in enumerate(text) if l.endswith(" a.txt"))
        text[i] = "0" * 12 + text[i][12:]
        with self.assertRaises(ig.IntegrityError):
            ig.Manifest.from_text("\n".join(text))

    def test_garbage_rejected(self):
        with self.assertRaises(ig.IntegrityError):
            ig.Manifest.from_text("this is not a manifest\n")
        with self.assertRaises(ig.IntegrityError):
            ig.Manifest.from_text("# integrity v1\n")


class TestCommands(Base):
    def test_manifest_command_prints_and_writes_file(self):
        code, out, _ = self.run_main("manifest", self.repo)
        self.assertEqual(code, 0)
        self.assertIn("# digest:", out)
        dest = self.root / "m.txt"
        self.assertEqual(self.run_main("manifest", self.repo, "-o", dest)[0], 0)
        self.assertEqual(dest.read_text(), out)

    def test_verify_ok_prefix_uppercase_and_drift(self):
        digest = ig.from_dir(self.repo).digest
        self.assertEqual(self.run_main("verify", digest, self.repo)[0], 0)
        self.assertEqual(self.run_main("verify", digest[:8].upper(), self.repo)[0], 0)
        self.write("a.txt", "drifted\n")
        code, out, _ = self.run_main("verify", digest, self.repo)
        self.assertEqual(code, 1)
        self.assertIn("DRIFT", out)
        self.assertIn("1 modified", out)

    def test_verify_new_file_must_be_git_added_first(self):
        # Scenario: Claude's tree has a new (tracked) file; yours has it from the patch but untracked.
        self.write("new.py", "x=1\n")
        expected = ig.from_dir(self.repo, untracked=True).digest   # what Claude's tree (all tracked) hashes to
        code, out, _ = self.run_main("verify", expected, self.repo)
        self.assertEqual(code, 1)
        self.assertIn("1 untracked", out)
        self.assertIn("git add -A", out)
        self.sh("add", "new.py")
        self.assertEqual(self.run_main("verify", expected, self.repo)[0], 0)

    def test_verify_rejects_bad_digest_format(self):
        code, _, err = self.run_main("verify", "xyz", self.repo)
        self.assertEqual(code, 2)
        self.assertIn("hex", err)

    def test_compare_identical(self):
        code, out, _ = self.run_main("compare", self.archive(), self.repo)
        self.assertEqual(code, 0)
        self.assertIn("NO DRIFT", out)

    def test_compare_reports_each_kind_of_difference(self):
        mine = self.root / "mine.txt"
        self.run_main("manifest", self.repo, "-o", mine)           # snapshot of "before"
        self.write("a.txt", "changed\n")                           # content differs
        (self.repo / "pkg/b.py").unlink()                          # only in A (manifest)
        self.write("extra.py", "x\n")
        self.sh("add", "extra.py")                                 # only in B
        os.chmod(self.repo / "my notes.txt", 0o755)                # mode differs
        code, out, _ = self.run_main("compare", mine, self.repo)
        self.assertEqual(code, 1)
        self.assertIn("content differs", out)
        self.assertRegex(out, r"only in A\s+pkg/b.py")
        self.assertRegex(out, r"only in B\s+extra.py")
        self.assertRegex(out, r"executable bit differs\s+my notes.txt")
        self.assertIn("4 difference(s)", out)

    def test_compare_from_stdin_paste(self):
        text = ig.from_dir(self.repo).to_text()
        code, out, _ = self.run_main("compare", "-", self.repo, stdin=text)
        self.assertEqual(code, 0, out)

    def test_compare_with_corrupt_paste_is_an_error(self):
        text = "\n".join(ig.from_dir(self.repo).to_text().splitlines()[:-2])
        code, _, err = self.run_main("compare", "-", self.repo, stdin=text)
        self.assertEqual(code, 2)
        self.assertIn("digest mismatch", err)

    def test_missing_source_is_an_error(self):
        code, _, err = self.run_main("compare", self.root / "nope", self.repo)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
