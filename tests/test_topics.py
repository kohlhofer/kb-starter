import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TopicTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "bin").mkdir()
        self.lint = self.root / "bin/kb-lint"
        shutil.copy(ROOT / "bin/kb-lint", self.lint)
        self.kb = self.root / "demo_kb"
        for folder in ("Wiki", "RAW", "Outputs"):
            (self.kb / folder).mkdir(parents=True)
        (self.kb / "CLAUDE.md").write_text("# Demo")
        (self.kb / "RAW/evidence.md").write_text("Original source")
        self.state = self.kb / "kb.json"

    def run_lint(self, *args, code=0):
        result = subprocess.run([self.lint, *args], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout

    def fixture(self, count, total, **signals):
        self.state.write_text(json.dumps({"topics": {"Topic": signals, "Rest": {}}}))
        index = ["# Index", "## Topic", "### A temporary project"]
        for n in range(total):
            if n == count:
                index.append("## Rest")
            index.append(f"- [[item-{n}]]")
            (self.kb / f"Wiki/item-{n}.md").write_text("# Test\n**Sources:** [[evidence]]")
        (self.kb / "Wiki/INDEX.md").write_text("\n".join(index))

    def test_exactly_thirty_percent_is_below_threshold(self):
        self.fixture(3, 10, independence="Separate vocabulary")
        self.assertIn("keep section Topic (3/10, 30.0%): independence", self.run_lint("--topics"))

    def test_exactly_ten_is_below_count_threshold(self):
        self.fixture(10, 40, lifecycle="Separate audit")
        self.assertIn("keep section Topic (10/40, 25.0%): lifecycle", self.run_lint("--topics"))

    def test_more_than_ten_with_low_share(self):
        self.fixture(11, 40, activity="Three regular contributors")
        self.assertIn("volume, activity", self.run_lint("--topics", code=1))

    def test_both_volume_measures_are_one_signal(self):
        self.fixture(11, 12)
        self.assertIn("keep section Topic (11/12, 91.7%): volume", self.run_lint("--topics"))

    def test_small_topic_with_two_qualitative_signals(self):
        self.fixture(2, 10, retrieval="Query interference", lifecycle="Separate audit")
        self.assertIn("lifecycle, retrieval", self.run_lint("--topics", code=1))

    def test_split_prevents_recording_and_keeps_shared_evidence(self):
        self.fixture(8, 10, independence="Own contract")
        before = self.state.read_bytes()
        out = self.run_lint("--topics", "demo_kb", code=1)
        self.assertIn("split required for Topic (8/10, 80.0%)", out)
        self.assertIn("Shared RAW (retain original): evidence.md", out)
        self.assertIn("split required", self.run_lint("--nudge"))
        for event in ("compile", "health-check"):
            self.run_lint("--record", "demo_kb", event, code=1)
        self.assertEqual(before, self.state.read_bytes())
        self.assertEqual((self.kb / "RAW/evidence.md").read_text(), "Original source")

    def test_missing_assessment_and_unknown_signal(self):
        self.fixture(1, 2, volume="Cannot manually set volume")
        self.assertIn("nonempty evidence", self.run_lint("--topics", code=1))
        self.state.write_text("{}")
        self.assertIn("assess Topic", self.run_lint("--topics", code=1))

    def test_unassigned_article_is_detected(self):
        self.fixture(1, 2)
        (self.kb / "Wiki/extra.md").write_text("# Unassigned")
        self.assertIn("extra", self.run_lint("--topics", code=1))

    def test_empty_new_kb_can_be_initialized(self):
        self.state.write_text("{}")
        (self.kb / "Wiki/INDEX.md").write_text("# Index")
        self.run_lint("--topics")
        self.run_lint("--record", "demo_kb", "compile")
        self.assertIn("last_compile", json.loads(self.state.read_text())["state"])

    def test_legacy_index_still_records_until_topic_tracking_is_added(self):
        self.fixture(1, 2)
        self.state.write_text("{}")
        (self.kb / "Wiki/INDEX.md").write_text("# Index\n- [[item-0]]\n- [[item-1]]")
        self.run_lint("--record", "demo_kb", "compile")
        self.assertIn("assess topics", self.run_lint("--nudge"))
        self.assertIn("group article entries", self.run_lint("--topics", code=1))

    def test_duplicate_references_and_nested_headings(self):
        self.fixture(1, 2)
        p = self.kb / "Wiki/INDEX.md"
        p.write_text("# Index\n## Topic\n### Part\n- [[item-0|First]] see [[item-1]]\n"
                     "- [First](item-0.md)\n## Rest\n- `item-1.md`")
        self.assertIn("Topic (1/2", self.run_lint("--topics"))
        p.write_text(p.read_text() + "\n- [[item-0]]")
        self.assertIn("multiple topics", self.run_lint("--topics", code=1))

    def test_pre_commit_blocks_split_and_accepts_single_signal(self):
        self.fixture(1, 2, lifecycle="Monthly audit")
        for name in ("CHANGELOG.md", "STATE.md", "Wiki/QUESTIONS.md"):
            (self.kb / name).touch()
        (self.kb / "RAW/evidence.md").write_text(
            "---\ntitle: Test\nauthor: unknown\nsource_url: unknown\n"
            "date_added: 2026-01-01\ndate_published: unknown\ntype: Article\n---\n"
        )
        (self.kb / "RAW/_INGESTED.md").write_text("- `evidence.md`")
        for path in (self.kb / "Wiki").glob("item-*.md"):
            path.write_text(path.read_text() + "\n**Status:** emerging\n"
                            "**Last updated:** 2026-01-01\n**Provenance:** primary\n")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "--", "demo_kb"], cwd=self.root, check=True)
        self.assertIn("split required", self.run_lint("--staged", code=1))
        self.state.write_text(json.dumps({"topics": {"Topic": {}, "Rest": {}}}))
        subprocess.run(["git", "add", "--", "demo_kb/kb.json"], cwd=self.root, check=True)
        self.run_lint("--staged")
