"""CHECKLIST.md (one-page overview) is generated from INTEGRATION_CHECKLIST.md and GRAFANA_CHECKLIST.md (2026-11-20)."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("checklist_summary", ROOT / "scripts/checklist_summary.py")
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)


class ChecklistSummaryTest(unittest.TestCase):
    def test_overview_matches_detail_documents(self):
        self.assertEqual(cs.render(), (ROOT / "CHECKLIST.md").read_text(encoding="utf-8"),
                         "run python3 scripts/checklist_summary.py")

    def test_ids_unique_and_every_item_has_a_status(self):
        items = [i for name, _ in cs.SOURCES for s in cs.parse(ROOT / name) for i in s["items"]]
        ids = [i["id"] for i in items]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(i["status"] and i["item"] for i in items))
        self.assertEqual({i[0] for i in ids}, {"R", "F", "E", "T", "S", "N", "B", "G"})

    def test_checklists_live_at_the_top_and_links_resolve(self):
        for name in ("CHECKLIST.md", "INTEGRATION_CHECKLIST.md", "GRAFANA_CHECKLIST.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for target in __import__("re").findall(r"\]\(([^)#:]+)\)", text):
                self.assertTrue((ROOT / target).exists(), f"{name}: broken link {target}")
        self.assertFalse((ROOT / "docs/integration-checklist.md").exists())
        self.assertFalse((ROOT / "docs/grafana-checklist.md").exists())

    def test_bucket(self):
        self.assertEqual(cs.bucket("미확인(n9k-1은 확인)"), "미확인")
        self.assertEqual(cs.bucket("확인(합성 시험)"), "확인")
        self.assertEqual(cs.bucket("수정 완료"), "수정 완료")
        self.assertEqual(cs.bucket("운영 `--call` 전환(2026-11-19)"), "진행 중")


if __name__ == "__main__":
    unittest.main()
