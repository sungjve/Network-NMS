"""Synthetic tests for the dashboard check tools (2026-11-20): scripts/verify_dashboards.py (read-only Grafana query
check) and scripts/dashboard_synthetic.py (synthetic data feeder). No Grafana / Loki / InfluxDB is contacted."""
import importlib.util
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = load("verify_dashboards")
feeder = load("dashboard_synthetic")


class VerifyTest(unittest.TestCase):
    def test_fill_matches_grafana_formats(self):
        values = {"environment": "synthetic", "device": "CC1", "interface": "$__all", "incident_id": "abc", "event": ""}
        self.assertEqual(verify.fill('{source_kind="$environment", device=~"$device"} |~ "$event"', values),
                         '{source_kind="synthetic", device=~"CC1"} |~ ""')
        self.assertEqual(verify.fill('if "${environment}" == "synthetic"', values), 'if "synthetic" == "synthetic"')
        self.assertEqual(verify.fill("r.ifName =~ /^${interface:regex}$/", values), "r.ifName =~ /^.*$/")
        self.assertEqual(verify.fill("r.ifName =~ /^${interface:regex}$/", dict(values, interface="Ethernet1/4")),
                         r"r.ifName =~ /^Ethernet1\/4$/")
        self.assertEqual(verify.fill('incident_id="$incident_id"', values), 'incident_id="abc"')

    def test_classify(self):
        frames = [{"data": {"values": [[1, 2, 3], [4, 5, 6]]}}]
        self.assertEqual(verify.classify(200, {"results": {"A": {"frames": frames}}}, "A"), ("정상", "", 3))
        self.assertEqual(verify.classify(200, {"results": {"A": {"frames": []}}}, "A")[0], "No data")
        self.assertEqual(verify.classify(200, {"results": {"A": {"error": "parse error"}}}, "A")[0], "오류")
        self.assertEqual(verify.classify(400, {"message": "x"}, "A")[0], "오류")

    def test_every_dashboard_target_is_fillable(self):
        values = {"environment": "network", "device": ".+", "interface": "$__all", "incident_id": "x", "event": ""}
        for path in sorted(verify.DASHBOARDS.glob("nms-*.json")):
            for panel in json.loads(path.read_text(encoding="utf-8"))["panels"]:
                for target in panel.get("targets", []):
                    text = verify.fill(target.get("expr") or target.get("query"), values)
                    self.assertNotRegex(text, r"\$\{?(environment|device|interface|incident_id|event)\b", panel["title"])


class FeederTest(unittest.TestCase):
    def test_refuses_production_paths(self):
        for path in (ROOT / "data/incidents", ROOT / "data/ai/x"):
            with self.assertRaises(SystemExit):
                feeder.refuse_production(path)
        feeder.refuse_production(ROOT / "data/validation/x/dashboards")  # allowed

    def test_scenarios_and_recovery_split(self):
        names = [s["name"] for s in feeder.scenarios()]
        self.assertEqual(names, ["cc1_e1_4_down_recover", "1f1_uplinks_all_down", "cc1_total_down"])
        base = datetime(2026, 11, 20, tzinfo=timezone.utc)
        records = [{"received_at": (base + timedelta(seconds=s)).isoformat()} for s in (0, 2, 60)]
        first, late = feeder.split_late(records, base, 30)
        self.assertEqual((len(first), len(late)), (2, 1))  # the recovery arrives in the second build

    def test_never_calls_openai(self):
        source = (ROOT / "scripts/dashboard_synthetic.py").read_text(encoding="utf-8")
        self.assertNotIn('"--call"', source)
        self.assertNotIn("OPENAI_API_KEY", source)


if __name__ == "__main__":
    unittest.main()
