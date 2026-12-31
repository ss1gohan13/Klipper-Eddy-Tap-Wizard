"""Render thermal G-code with Klipper's Jinja delimiters. Never execute it."""
import configparser
import re
import unittest
from pathlib import Path

import jinja2

CONFIG = Path(__file__).resolve().parents[1] / "printer_data" / "config"


def fail(message):
    raise ValueError(message)


class ThermalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = jinja2.Environment(block_start_string="{%", block_end_string="%}",
                                 variable_start_string="{", variable_end_string="}",
                                 undefined=jinja2.StrictUndefined)
        cfg = configparser.RawConfigParser()
        for filename in ("eddy_macros.cfg", "eddy_setup_wizard.cfg",
                         "templates/eddy_clear_calibration.cfg.template"):
            lines = (CONFIG / filename).read_text(encoding="utf-8").splitlines()
            cfg.read_string("\n".join(line.partition("#")[0] for line in lines))
        cls.bodies = {key.split()[1]: cfg.get(key, "gcode")
                      for key in cfg.sections() if cfg.has_option(key, "gcode")}
        cls.templates = {name: env.from_string(body) for name, body in cls.bodies.items()}

    def setUp(self):
        config = {"probe_eddy_current eddy": dict(tap_threshold="100", calibrate="data",
                                                  reg_drive_current="12"),
                  "temperature_probe eddy": dict(calibration_temp="30")}
        self.pending = {}
        self.temp = dict(temperature=32, in_calibration=False)
        self.printer = {
            "configfile": dict(config=config, settings=config, save_config_pending_items=self.pending),
            "temperature_probe eddy": self.temp,
            "toolhead": dict(homed_axes="xyz"),
            "manual_probe": dict(is_active=False),
            "idle_timeout": dict(idle_timeout=600),
            "save_variables": dict(variables=dict(eddy_setup_probe="eddy", eddy_setup_target=70)),
            "gcode_macro _EDDY_SETUP_STATE": dict(step=4, thermal_watchdog_triggered=0,
                                                   original_idle_timeout=600),
        }

    def render(self, macro, **params):
        return self.templates[macro].render(printer=self.printer, params=params, action_raise_error=fail)

    def test_guided_and_standalone(self):
        self.assertEqual(self.render("EDDY_TAP_SETUP").strip(), "_EDDY_SETUP_ROUTE")
        self.assertIn("_EDDY_SETUP_TEMP_RUN TARGET=80", self.render("_EDDY_SETUP_ROUTE", STAGE="thermal"))
        self.assertIn("_EDDY_TEMP_CALIBRATE TARGET=80", self.render("_EDDY_SETUP_TEMP_RUN"))
        self.assertIn("_EDDY_SETUP_ROUTE TARGET=70", self.render("EDDY_TAP_SETUP", TARGET="70"))
        self.assertIn("_EDDY_SETUP_TEMP_RUN TARGET=70", self.render("_EDDY_SETUP_ROUTE", STAGE="thermal", TARGET="70"))
        self.assertIn("_EDDY_TEMP_CALIBRATE TARGET=70", self.render("_EDDY_SETUP_TEMP_RUN", TARGET="70"))
        self.assertIn("TARGET=80.0 MANUAL_METHOD=tap", self.render("_EDDY_TEMP_CALIBRATE"))
        for value in ("", "bad", "-1", "32", "nan", "inf"):
            with self.assertRaisesRegex(ValueError, "TARGET"):
                self.render("_EDDY_TEMP_CALIBRATE", TARGET=value)
        command = self.render("_EDDY_TEMP_CALIBRATE", TARGET="70")
        self.assertIn("TEMPERATURE_PROBE_CALIBRATE PROBE=eddy TARGET=70.0 MANUAL_METHOD=tap", command)
        self.assertNotIn(" METHOD=tap", command)
        self.assertIn("PROBE METHOD=tap", self.render("_SET_Z_FROM_PROBE", METHOD="tap"))

    def test_two_buttons_and_no_missing_references(self):
        self.assertEqual([name for name in self.templates if not name.startswith("_")],
                         ["EDDY_TAP_SETUP", "EDDY_CLEAR_CALIBRATION"])
        for name, body in self.bodies.items():
            for command in re.findall(r"\b(?:_?EDDY_[A-Z_]+|_?SET_Z_FROM_PROBE|_?SAVE_EDDY_TAP_OFFSET|"
                                      r"_RELOAD_Z_OFFSET_FROM_PROBE)\b", body):
                self.assertIn(command, self.templates, name)
        self.printer["save_variables"]["variables"]["eddy_setup_active"] = 1
        self.assertIn("_EDDY_SETUP_ROUTE STAGE=resume TARGET=70", self.render("_EDDY_SETUP_AUTO_RESUME"))
        self.assertIn("_EDDY_SETUP_CANCEL", self.render("_EDDY_SETUP_ROUTE"))
        self.assertIn("_EDDY_CLEAR_CALIBRATION_CONFIRM", self.render("EDDY_CLEAR_CALIBRATION"))

    def test_calibration_menu_and_repeat(self):
        config = self.printer["configfile"]["config"]
        config["temperature_probe eddy"]["drift_calibration"] = "data"
        menu = self.render("_EDDY_SETUP_ROUTE")
        self.assertIn("Choose Calibration", menu)
        self.assertTrue(all(line.strip().startswith("RESPOND ") for line in menu.splitlines() if line.strip()))
        for stage, helper in (("ldc", "_EDDY_LDC_CALIBRATE"), ("z", "_EDDY_CURRENT_CALIBRATE"),
                              ("offset", "_SAVE_EDDY_TAP_OFFSET")):
            self.assertIn("_EDDY_SETUP_ROUTE STAGE=" + stage + "|", menu)
            confirm = self.render("_EDDY_SETUP_ROUTE", STAGE=stage)
            self.assertIn("_EDDY_SETUP_RECALIBRATE STAGE=" + stage, confirm)
            self.assertNotIn(helper, confirm)
            self.assertIn(helper, self.render("_EDDY_SETUP_RECALIBRATE", STAGE=stage))
        self.assertIn("_EDDY_SETUP_TAP_PREFLIGHT", self.render("_EDDY_SETUP_ROUTE", STAGE="tap"))
        self.assertIn("_EDDY_SETUP_TAP_RUN", self.render("_EDDY_SETUP_TAP_PREFLIGHT"))
        self.assertIn("STAGE=thermal TARGET=80", menu)
        self.assertIn("_EDDY_SETUP_TEMP_RUN TARGET=80", self.render("_EDDY_SETUP_ROUTE", STAGE="thermal"))
        self.assertIn("STAGE=thermal TARGET=75", self.render("_EDDY_SETUP_TEMP_ADJUST", DELTA=5))
        for stage in ("review", "resume"):
            self.assertIn("_EDDY_SETUP_COMPLETE", self.render("_EDDY_SETUP_ROUTE", STAGE=stage))
        self.assertIn("Thermal Compensation: Calibrated", self.render("_EDDY_SETUP_COMPLETE"))

    def test_optional_thermal_and_initial_setup(self):
        config = self.printer["configfile"]["config"]
        self.assertIn("Choose Calibration", self.render("_EDDY_SETUP_ROUTE"))
        self.assertIn("_EDDY_SETUP_TEMP_RUN", self.render("_EDDY_SETUP_ROUTE", STAGE="resume"))
        del config["temperature_probe eddy"]
        self.assertNotIn("STAGE=thermal", self.render("_EDDY_SETUP_ROUTE"))
        self.assertIn("_EDDY_SETUP_COMPLETE", self.render("_EDDY_SETUP_ROUTE", STAGE="resume"))
        for field, command in (("tap_threshold", "TAP_PREFLIGHT"), ("calibrate", "CURRENT_PREP"),
                               ("reg_drive_current", "LDC_PREP")):
            del config["probe_eddy_current eddy"][field]
            prompt = self.render("_EDDY_SETUP_ROUTE")
            self.assertIn("_EDDY_SETUP_" + command, prompt)
            self.assertNotIn("Choose Calibration", prompt)

    def test_stale_prompts_and_pending_results(self):
        self.pending["probe_eddy_current eddy"] = dict(tap_z_offset="0.05")
        self.assertIn("Save & Continue", self.render("_EDDY_SETUP_ROUTE"))
        self.pending.clear()
        self.temp["in_calibration"] = True
        self.assertIn("Thermal Calibration Active", self.render("_EDDY_SETUP_ROUTE", STAGE="z"))
        self.temp["in_calibration"] = False
        for action in ("RECALIBRATE", "TEMP_RUN", "TAP_RUN", "LDC_PREP", "LDC_CONTINUE", "CURRENT_PREP"):
            self.assertTrue(self.bodies["_EDDY_SETUP_" + action].strip().startswith("_EDDY_SETUP_CHECK_IDLE"))
        for state in ("printing", "paused", "standby"):
            self.printer["print_stats"] = dict(state=state)
            self.printer["manual_probe"]["is_active"] = state == "standby"
            for macro in ("_EDDY_SETUP_ROUTE", "_EDDY_SETUP_CHECK_IDLE", "EDDY_CLEAR_CALIBRATION",
                          "_EDDY_CLEAR_CALIBRATION_CONFIRM"):
                with self.assertRaises(ValueError):
                    self.render(macro)

    def test_forced_and_final_samples(self):
        self.temp["in_calibration"] = True
        for name in ("_EDDY_SETUP_TEMP_FORCE_NEXT", "_EDDY_SETUP_TEMP_WATCHDOG"):
            self.assertIn("TEMPERATURE_PROBE_NEXT MANUAL_METHOD=tap", self.render(name))
        self.printer["manual_probe"]["is_active"] = True
        self.assertNotIn("TEMPERATURE_PROBE_NEXT", self.render("_EDDY_SETUP_TEMP_FORCE_NEXT"))

    def test_session_ended(self):
        stale = self.render("_EDDY_SETUP_TEMP_FORCE_NEXT")
        self.assertNotIn("TEMPERATURE_PROBE_NEXT", stale)
        self.assertIn("No active thermal session", stale)
        self.assertIn("_EDDY_SETUP_TEMP_CHECK_STOPPED", self.render("_EDDY_SETUP_WATCH"))
        cleanup = self.render("_EDDY_SETUP_TEMP_CHECK_STOPPED")
        self.assertIn("_EDDY_SETUP_TEMP_RESTORE_IDLE", cleanup)
        self.assertIn("_EDDY_SETUP_TEMP_WATCHDOG_RESULT DURATION=1", cleanup)
        self.assertIn("Thermal Calibration Incomplete", self.render("_EDDY_SETUP_TEMP_WATCHDOG_RESULT"))

    def test_startup_and_pending_result(self):
        self.temp["in_calibration"] = True
        self.assertIn("_EDDY_SETUP_WATCH DURATION=2", self.render("_EDDY_SETUP_TEMP_CHECK_STOPPED"))
        self.temp["in_calibration"] = False
        self.pending["temperature_probe eddy"] = dict(drift_calibration="data")
        self.assertIn("_EDDY_SETUP_WATCH DURATION=2", self.render("_EDDY_SETUP_TEMP_CHECK_STOPPED"))
        self.assertIn("Save & Continue", self.render("_EDDY_SETUP_WATCH"))


if __name__ == "__main__":
    unittest.main()
