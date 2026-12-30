"""Render thermal G-code with Klipper's Jinja delimiters. Never execute it."""
import configparser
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
        for filename in ("eddy_macros.cfg", "eddy_setup_wizard.cfg"):
            lines = (CONFIG / filename).read_text(encoding="utf-8").splitlines()
            cfg.read_string("\n".join(line.partition("#")[0] for line in lines))
        cls.templates = {key.split()[1]: env.from_string(cfg.get(key, "gcode"))
                         for key in cfg.sections()}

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
        self.assertIn("_EDDY_SETUP_TEMP_RUN TARGET=70", self.render("EDDY_SETUP", TARGET="70"))
        self.assertIn("EDDY_TEMP_CALIBRATE TARGET=70", self.render("_EDDY_SETUP_TEMP_RUN", TARGET="70"))
        with self.assertRaisesRegex(ValueError, "TARGET"):
            self.render("EDDY_TEMP_CALIBRATE")
        command = self.render("EDDY_TEMP_CALIBRATE", TARGET="70")
        self.assertIn("TEMPERATURE_PROBE_CALIBRATE PROBE=eddy TARGET=70.0 MANUAL_METHOD=tap", command)
        self.assertNotIn(" METHOD=tap", command)
        self.assertIn("PROBE METHOD=tap", self.render("SET_Z_FROM_PROBE", METHOD="tap"))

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
