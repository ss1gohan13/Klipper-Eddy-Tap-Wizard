"""In-memory Moonraker dashboard tests. No live printer required."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from eddy_config import Problem
from eddy_dashboard import dashboard_changes, SETUP, CLEAR
from install_eddy import Plan, plan_dashboards


class DashboardTest(unittest.TestCase):
    def test_fluidd_reuses_existing_eddy_category(self):
        original = {"categories": [{"id": "old", "name": "eddy"}],
                    "stored": [{"name": "PAUSE", "visible": False},
                               {"name": "eddy_setup", "color": "blue", "visible": False}],
                    "expanded": [3]}
        after = dashboard_changes("fluidd", original)
        self.assertEqual(after["categories"], original["categories"])
        self.assertEqual(after["stored"][0], original["stored"][0])
        self.assertEqual(after["stored"][1], dict(name=SETUP, color="blue", visible=True, categoryId="old"))
        self.assertEqual(after["stored"][2], dict(name=CLEAR, visible=True, categoryId="old",
                                                  disabledWhilePrinting=True))
        self.assertEqual(after["expanded"], [3])
        self.assertEqual(dashboard_changes("fluidd", after), after)

    def test_mainsail_simple_and_expert(self):
        for mode in ("simple", "expert"):
            original = dict(mode=mode, hiddenMacros=["HOME", "EDDY_SETUP", CLEAR, "_eddy_clear_calibration"],
                            macrogroups={"first": dict(name="Mine", macros=[{"name": "OTHER"},
                                                                             {"name": "EDDY_SETUP"}])})
            after = dashboard_changes("mainsail", original)
            self.assertEqual(after["mode"], mode)
            self.assertEqual(after["hiddenMacros"], ["HOME"])
            self.assertEqual(after["macrogroups"]["first"]["macros"], [{"name": "OTHER"}])
            eddy = next(g for g in after["macrogroups"].values() if g["name"] == "Eddy")
            self.assertEqual([m["name"] for m in eddy["macros"]], [SETUP, CLEAR])
            self.assertTrue(eddy["showInStandby"])
            self.assertFalse(eddy["showInPrinting"])
            self.assertEqual(dashboard_changes("mainsail", after), after)

    def test_unrecognized_settings_preserved(self):
        for ui, settings in (("fluidd", {"categories": "old"}), ("mainsail", {"macrogroups": []})):
            with self.assertRaises(Problem):
                dashboard_changes(ui, settings)

    def test_plan_backups_apply_and_repeat(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = {"fluidd": {}, "mainsail": {"macros": {"mode": "simple"}}}
            writes = []

            def api(endpoint, method="GET", payload=None):
                if endpoint == "info":
                    return {"config_file": str(root / "printer.cfg")}
                if endpoint.endswith("/list"):
                    return {"namespaces": ["fluidd", "mainsail", "other"]}
                if method == "POST":
                    self.assertEqual(endpoint, "/server/database/item")
                    self.assertEqual(payload["key"], "macros")
                    writes.append(payload["namespace"])
                    db[payload["namespace"]]["macros"] = payload["value"]
                    return payload
                # Each Moonraker read returns a new JSON snapshot.
                return json.loads(json.dumps({"value": db[endpoint.split("=")[1]]}))

            with patch("install_eddy.moonraker", side_effect=api):
                plan = Plan(root)
                plan_dashboards(plan)
                self.assertFalse(writes)
                self.assertEqual(len(plan.dashboards), 2)
                self.assertTrue(any("Expert" in m for m in plan.messages))
                plan.apply(lambda: None)
                self.assertEqual(writes, ["fluidd", "mainsail"])
                saved = next(root.glob("eddy_wizard_backups/*/mainsail-macros.before.json"))
                self.assertEqual(json.loads(saved.read_text()), {"mode": "simple"})
                repeat = Plan(root)
                plan_dashboards(repeat)
                self.assertFalse(repeat.dashboards)
                db["fluidd"]["macros"] = {}
                plan_dashboards(repeat)
                db["fluidd"]["macros"]["expanded"] = [1]
                repeat.apply(lambda: None)
                self.assertEqual(writes, ["fluidd", "mainsail"])

    def test_no_dashboard_changes_for_wrong_printer_or_unavailable_server(self):
        for response in [OSError(), {"config_file": "/other/printer.cfg"}]:
            with patch("install_eddy.moonraker", side_effect=[response]) as api:
                plan = Plan(Path("/example"))
                plan_dashboards(plan)
                self.assertFalse(plan.dashboards)
                self.assertEqual(api.call_count, 1)


if __name__ == "__main__":
    unittest.main()
