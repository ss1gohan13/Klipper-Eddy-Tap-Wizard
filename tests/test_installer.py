"""Offline integration tests. All file edits stay in a temporary directory."""
import contextlib
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from eddy_config import Problem, Tree, WIZARD, read
from install_eddy import build_plan, main, offer_restart

BASE = """[printer]
kinematics: corexy
[mcu]
serial: /dev/example
[mcu EBBCan]
canbus_uuid: abcdabcdabcd
[stepper_x]
position_min: -31
position_max: 391
[stepper_y]
position_min: -19
position_max: 386
[stepper_z]
position_min: -1
[stepper_z1]
[stepper_z2]
[respond]
[force_move]
enable_force_move: True
"""
SAVED = """#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [probe_eddy_current coil]
#*# reg_drive_current = 13
#*# tap_threshold = 900
"""
PROBE = """[probe_eddy_current coil]
sensor_type: ldc1612
descend_z: 0.5
i2c_mcu: EBBCan
i2c_software_scl_pin: EBBCan:PB3
i2c_software_sda_pin: EBBCan:PB4
x_offset: 0
y_offset: 24.1
"""
MESH = """[bed_mesh]
mesh_min: 15,25
mesh_max: 355,350
speed: 150 # custom
probe_count: 13,13
zero_reference_position: 188.5,185
scan_overshoot: 8
faulty_region_1_min: 21,26
faulty_region_1_max: 30,40
"""
HOME = """[homing_override]
axes: xyz
gcode:
    # leave this intact
    {% if 'X' in params %}
        G28 X
    {% endif %}
"""
TILT = """[z_tilt]
points:
    20, 20
    180, 320
    330, 20
z_positions:
    -10, 0
    180, 400
    420, 0
"""
VARIABLES = """[save_variables]
filename = ~/printer_data/config/saved_variables.cfg
"""
RELOAD = """[gcode_macro _RELOAD_Z_OFFSET_FROM_PROBE]
gcode:
  {% set Z = printer.toolhead.position.z %}
  SET_KINEMATIC_POSITION Z={Z - printer.probe.last_probe_position.z}
"""
CUSTOM_TAP = """[gcode_macro SET_Z_FROM_PROBE]
gcode:
  PROBE METHOD=tap
  _RELOAD_Z_OFFSET_FROM_PROBE
  G0 Z5
"""


class Installer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        self.root = home / "printer_data/config"
        self.root.mkdir(parents=True)
        self.extras = home / "klipper/klippy/extras"
        self.extras.mkdir(parents=True)
        (home / "klipper/.git").mkdir()
        self.state = home / ".config/klipper-eddy-tap-wizard"
        self.main = self.root / "printer.cfg"
        self.dest = self.root / "eddy/eddy.cfg"
        self.legacy = self.root / "eddy.cfg"
        self.output = io.StringIO()
        ctx = contextlib.redirect_stdout(self.output)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def plan(self, **kwargs):
        return build_plan(self.root, self.state, self.extras, **kwargs)

    def install(self, **kwargs):
        plan, check = self.plan(**kwargs)
        plan.apply(check)
        return read(self.dest)

    def legacy_layout(self):
        self.main.write_text(BASE + "[include eddy.cfg]\n\n" + SAVED)
        self.legacy.write_text("[include eddy_macros.cfg]\n[include eddy_setup_wizard.cfg]\n" +
                               PROBE + HOME + TILT + MESH)

    def test_coil_migration_and_repeat(self):
        self.legacy_layout()
        before = read(self.legacy)
        plan, check = self.plan()
        self.assertEqual(read(self.legacy), before)
        self.assertFalse(self.dest.exists())
        plan.apply(check)
        data = read(self.dest)
        tree = Tree(self.main)
        self.assertIn(HOME, data)
        self.assertIn("points:\n    20, 20\n    180, 320", data)
        self.assertIn("speed: 150 # custom", data)
        self.assertIn("#fade_start: 1", data)
        self.assertIn("faulty_region_1_max: 30,40", data)
        self.assertLess(data.index("speed: 150"), data.index("mesh_min: 15,25"))
        self.assertEqual(tree.one("mcu EBBCan").path, self.main)
        self.assertFalse(tree.one("mcu eddy"))
        self.assertEqual(tree.probe().value("i2c_software_scl_pin"), "EBBCan:PB3")
        self.assertIsNone(tree.probe().value("i2c_bus", None))
        self.assertTrue(read(self.main).endswith(SAVED))
        self.assertIn("# [include eddy.cfg]", read(self.main))
        self.assertIn("# [probe_eddy_current coil]", read(self.legacy))
        self.assertNotIn(self.legacy, tree.files)
        manifest = next(self.root.glob("eddy_wizard_backups/*/manifest.json"))
        entry = next(f for f in json.loads(read(manifest))["files"] if f["path"] == str(self.legacy))
        self.assertEqual(read(manifest.parent / entry["backup"]), before)
        self.assertFalse(self.plan()[0].changes)
        self.assertFalse(self.plan(update=True)[0].changes)

    def test_mixed_file_and_nested_wildcard(self):
        self.main.write_text(BASE + "[include options/*.cfg]\n" + SAVED)
        folder = self.root / "options"
        folder.mkdir()
        mixed = folder / "shared.cfg"
        mixed.write_text("[include probe/hardware.cfg]\n" + MESH + "[gcode_macro CUSTOM]\ngcode:\n    M400\n")
        (folder / "probe").mkdir()
        hw = folder / "probe/hardware.cfg"
        hw.write_text(PROBE)
        (folder / "home.cfg").write_text(HOME)
        self.install()
        tree = Tree(self.main)
        self.assertIn("[include options/*.cfg]", read(self.main))
        self.assertIn("# [include probe/hardware.cfg]", read(mixed))
        self.assertEqual(tree.one("gcode_macro CUSTOM").path, mixed)
        self.assertIn("# [bed_mesh]", read(mixed))
        self.assertIn("# [homing_override]", read(folder / "home.cfg"))
        self.assertFalse(self.plan()[0].changes)

    def test_move_variables_data_untouched_and_repeat(self):
        self.legacy_layout()
        store = self.root / "saved_variables.cfg"
        store.write_bytes(b"[Variables]\noffset = 0.125\n")
        with patch.dict(os.environ, HOME=str(self.root.parents[1])):
            self.legacy.write_text(read(self.legacy) + VARIABLES.rstrip())
            plan, check = self.plan()
            self.assertNotIn(store, plan.changes)
            self.assertIn(VARIABLES.rstrip(), read(self.legacy))
            plan.apply(check)
            self.assertEqual(Tree(self.main).one("save_variables").path, self.main)
            self.assertIn(VARIABLES, read(self.main))
            self.assertIn("# [save_variables]", read(self.legacy))
            self.assertIn("# [include eddy.cfg]", read(self.main))
            self.assertTrue(read(self.main).endswith(SAVED))
            self.assertEqual(store.read_bytes(), b"[Variables]\noffset = 0.125\n")
            self.assertFalse(self.plan()[0].changes)

    def test_variables_in_printer_or_shared_include_take_precedence(self):
        self.legacy_layout()
        shared = self.root / "shared.cfg"
        shared.write_text(VARIABLES)
        self.main.write_text("[include shared.cfg]\n" + read(self.main))
        self.legacy.write_text(read(self.legacy) + VARIABLES)
        self.install()
        self.assertEqual(Tree(self.main).one("save_variables").path, shared)
        self.assertEqual(read(shared), VARIABLES)
        self.main.write_text(VARIABLES + read(self.main))
        self.install()
        self.assertEqual(Tree(self.main).one("save_variables").path, self.main)
        self.assertIn("# [save_variables]", read(shared))
        self.assertFalse(self.plan()[0].changes)

    def test_conflicting_variable_paths_require_choice(self):
        self.legacy_layout()
        original = VARIABLES.replace("saved_variables", "other") + read(self.main)
        self.main.write_text(original)
        self.legacy.write_text(read(self.legacy) + VARIABLES)
        with self.assertRaisesRegex(Problem, "Choose a .*save_variables"):
            self.plan()
        with patch("builtins.input", side_effect=["", "cancel"]), self.assertRaises(KeyboardInterrupt):
            self.plan(guided=True)
        self.assertEqual(read(self.main), original)
        self.assertFalse(self.dest.exists())
        with patch("builtins.input", side_effect=["2", "n", "n"]):
            self.install(guided=True)
        self.assertIn(VARIABLES, read(self.main))
        self.assertIn("# filename = ~/printer_data/config/other.cfg", read(self.main))
        self.assertFalse(self.plan()[0].changes)

    def test_variables_in_installed_eddy_require_repair(self):
        self.main.write_text(BASE + "[include eddy/eddy.cfg]\n" + SAVED)
        self.dest.parent.mkdir()
        self.dest.write_text(PROBE + MESH + VARIABLES)
        with self.assertRaisesRegex(Problem, "Install / Repair"):
            self.plan(update=True)
        self.install()
        self.assertIn(VARIABLES, read(self.main))
        self.assertIn("# [save_variables]", read(self.dest))
        self.assertFalse(self.plan(update=True)[0].changes)

    def test_variables_cannot_be_overwritten_by_installer(self):
        self.legacy_layout()
        self.legacy.write_text(read(self.legacy) + f"[save_variables]\nfilename: {self.dest}\n")
        with self.assertRaisesRegex(Problem, "overlaps"):
            self.plan()
        self.assertFalse(self.dest.exists())

    def test_use_wizard_without_separate_macro_prompt(self):
        self.legacy_layout()
        original = (read(self.legacy).replace("zero_reference_position: 188.5,185\n", "")
                    + RELOAD + CUSTOM_TAP + VARIABLES)
        self.legacy.write_text(original)
        with patch("builtins.input", side_effect=["117.5", "117.5", "n", "n"]) as prompts:
            plan, check = self.plan(guided=True)
        self.assertIn("Bed center, nozzle X", prompts.call_args_list[0][0][0])
        self.assertTrue(plan.differing_macros)
        self.assertEqual(read(self.legacy), original)
        plan.show()
        self.assertIn("Replace differing", self.output.getvalue())
        self.assertIn("defaults to automatic", self.output.getvalue())
        plan.apply(check)
        tree = Tree(self.main)
        self.assertEqual(tree.one("bed_mesh").value("zero_reference_position"), "117.5, 117.5")
        self.assertNotIn(self.legacy, tree.files)
        self.assertIn("params.METHOD", tree.one("gcode_macro _SET_Z_FROM_PROBE").text)
        self.assertIn("# [gcode_macro _RELOAD_Z_OFFSET_FROM_PROBE]", read(self.legacy))
        self.assertIn("#   PROBE METHOD=tap", read(self.legacy))
        self.assertFalse(self.plan()[0].changes)

    def test_trailing_headings_stay_in_source(self):
        heading = ("#####################\n#---FANS AND TEMPS---#\n#####################\n"
                   "[controller_fan Stepper_XY]\npin: PA8\n")
        screws = "[bed_screws]\nscrew1: 10,10 # custom\n# keep this note\nscrew2: 110,10\nscrew3: 60,80\n"
        self.main.write_text(BASE + PROBE + MESH + screws + "\n" + heading + SAVED)
        data = self.install()
        self.assertIn(heading + SAVED, read(self.main))
        self.assertNotIn("FANS AND TEMPS", data)
        self.assertIn("screw1: 10,10 # custom\n# keep this note", data)
        self.assertFalse(self.plan()[0].changes)

    def test_managed_read_only_copies_and_repeat(self):
        self.legacy_layout()
        self.legacy.write_text(read(self.legacy) + RELOAD + CUSTOM_TAP + VARIABLES)
        bundled = ROOT / "printer_data/config/eddy_macros.cfg"
        before = bundled.read_bytes()
        self.install()
        tree = Tree(self.main)
        macros = self.dest.parent / "eddy_macros.cfg"
        for name in WIZARD:
            path = self.dest.parent / name
            self.assertFalse(path.is_symlink())
            self.assertEqual(path.stat().st_mode & 0o777, 0o444)
        self.assertTrue(self.dest.stat().st_mode & 0o200)
        self.assertEqual(tree.one("gcode_macro _SET_Z_FROM_PROBE").path, macros)
        self.assertEqual(tree.one("gcode_macro _RELOAD_Z_OFFSET_FROM_PROBE").path, macros)
        self.assertEqual(tree.one("save_variables").path, self.main)
        self.assertEqual(macros.read_bytes(), before)
        self.assertFalse(self.plan()[0].changes)
        self.assertFalse(self.plan(update=True)[0].changes)
        macros.chmod(0o644)
        self.install(update=True)
        self.assertEqual(macros.stat().st_mode & 0o777, 0o444)
        macros.chmod(0o644)
        macros.write_text(read(macros) + "# manual edit\n")
        with self.assertRaisesRegex(Problem, "Custom Wizard file"):
            self.plan(update=True)
        self.assertEqual(bundled.read_bytes(), before)

    def test_upgrade_symlink_mode_and_rollback(self):
        self.legacy_layout()
        self.install()
        macros = self.dest.parent / "eddy_macros.cfg"
        bundled = ROOT / "printer_data/config/eddy_macros.cfg"
        macros.unlink()
        macros.symlink_to(bundled)
        setup = self.dest.parent / "eddy_setup_wizard.cfg"
        setup.chmod(0o640)
        mode = bundled.stat().st_mode
        plan, _ = self.plan(update=True)
        with self.assertRaisesRegex(Problem, "injected"):
            plan.apply(self.fail_update)
        self.assertTrue(macros.is_symlink())
        self.assertEqual(setup.stat().st_mode & 0o777, 0o640)
        self.install(update=True)
        self.assertFalse(macros.is_symlink())
        self.assertEqual(macros.stat().st_mode & 0o777, 0o444)
        self.assertEqual(bundled.stat().st_mode, mode)

    @staticmethod
    def fail_update():
        raise Problem("injected failure")

    def test_duplicate_macros_in_multiple_files_keep_unrelated_macros(self):
        self.legacy_layout()
        self.legacy.write_text(read(self.legacy) + CUSTOM_TAP)
        unrelated = "[gcode_macro LOCAL_EDDY_TEST]\ngcode:\n    M400\n"
        self.main.write_text(CUSTOM_TAP + unrelated + read(self.main))
        self.install()
        tree = Tree(self.main)
        self.assertEqual(tree.one("gcode_macro _SET_Z_FROM_PROBE").path.name, "eddy_macros.cfg")
        self.assertIn(unrelated, read(self.main))
        self.assertFalse(self.plan()[0].changes)

    def test_final_approval_for_custom_macros(self):
        self.legacy_layout()
        original = read(self.legacy) + CUSTOM_TAP
        self.legacy.write_text(original)
        argv = ["install_eddy.py", str(self.root), str(self.state), str(self.extras)]
        with patch.object(sys, "argv", argv + ["--yes"]), contextlib.redirect_stderr(self.output):
            self.assertEqual(main(), 1)
            self.assertIn("requires final approval", self.output.getvalue())
        with patch.object(sys, "argv", argv), patch.object(sys.stdin, "isatty", return_value=True):
            with patch("builtins.input", side_effect=["n", "n", ""]) as prompts:
                self.assertEqual(main(), 0)
                self.assertIn("Back up and apply", prompts.call_args_list[-1][0][0])
            self.assertEqual(read(self.legacy), original)
            self.assertFalse(self.dest.exists())
            self.assertFalse((self.root / "eddy_wizard_backups").exists())
            with patch("builtins.input", side_effect=["n", "n", "y", ""]) as prompts:
                self.assertEqual(main(), 0)
                self.assertIn("FIRMWARE_RESTART", prompts.call_args_list[-1][0][0])
        self.assertIn("#   PROBE METHOD=tap", read(self.legacy))

    def test_firmware_restart_after_approval(self):
        info = {"state": "ready", "config_file": str(self.main)}
        status = {"status": {"print_stats": {"state": "standby"},
                             "idle_timeout": {"state": "Ready"},
                             "pause_resume": {"is_paused": False}}}
        with patch("install_eddy.http.client.HTTPConnection") as http, patch("builtins.input", return_value="y"):
            connection = http.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.read.side_effect = [json.dumps({"result": r}) for r in (info, status, "ok")]
            offer_restart(self.main, True)
            self.assertEqual(connection.request.call_count, 3)
            connection.request.assert_called_with("POST", "/printer/firmware_restart")
            self.assertIn("Moonraker accepted", self.output.getvalue())

    def test_restart_requires_idle_matching_printer(self):
        info = {"state": "ready", "config_file": str(self.main)}
        idle = {"print_stats": {"state": "standby"}, "idle_timeout": {"state": "Idle"},
                "pause_resume": {"is_paused": False}}
        for responses in ([dict(info, config_file="/other/printer.cfg")], [dict(info, state="error")],
                          [OSError("offline")], [info, {"status": {}}],
                          [info, {"status": dict(idle, print_stats={"state": "printing"})}],
                          [info, {"status": dict(idle, print_stats={"state": "paused"})}],
                          [info, {"status": dict(idle, pause_resume={"is_paused": True})}],
                          [info, {"status": dict(idle, idle_timeout={"state": "Printing"})}]):
            with patch("install_eddy.moonraker", side_effect=responses) as api, \
                    patch("builtins.input", return_value="y"):
                offer_restart(self.main, True)
                self.assertFalse(any("POST" in c[0] for c in api.call_args_list))
        with patch("install_eddy.moonraker", side_effect=[info, {"status": idle}, TimeoutError()]) as api, \
                patch("builtins.input", return_value="y"):
            offer_restart(self.main, True)
            self.assertEqual(api.call_count, 3)
            self.assertIn("may already be in progress", self.output.getvalue())

    def test_no_restart_on_unattended_or_declined_install(self):
        with patch("install_eddy.moonraker") as api, patch("builtins.input", side_effect=["", EOFError()]) as ask:
            offer_restart(self.main, False)
            ask.assert_not_called()
            offer_restart(self.main, True)
            offer_restart(self.main, True)
            api.assert_not_called()
            self.assertIn("Configuration installed", self.output.getvalue())

    def test_previous_filtered_install_requires_repair(self):
        self.legacy_layout()
        self.install()
        macros = self.dest.parent / "eddy_macros.cfg"
        full = macros.read_bytes()
        filtered = (full[:full.index(b"[gcode_macro _SET_Z_FROM_PROBE]")] +
                    b"# Eddy Wizard: keep external [gcode_macro set_z_from_probe]\n" +
                    full[full.index(b"[gcode_macro _SAVE_EDDY_TAP_OFFSET]"):])
        macros.chmod(0o644)
        macros.write_bytes(filtered)
        (self.state / "eddy_macros.installed.sha256").write_text(hashlib.sha256(filtered).hexdigest())
        self.legacy.write_text(read(self.legacy) + CUSTOM_TAP)
        self.main.write_text("[include eddy.cfg]\n" + read(self.main))
        with self.assertRaisesRegex(Problem, "Install / Repair"):
            self.plan(update=True)
        plan, check = self.plan()
        self.assertTrue(plan.differing_macros)
        self.assertEqual(macros.read_bytes(), filtered)
        plan.apply(check)
        self.assertEqual(macros.read_bytes(), full)
        self.assertEqual(macros.stat().st_mode & 0o777, 0o444)
        self.assertNotIn(self.legacy, Tree(self.main).files)
        self.assertFalse(self.plan(update=True)[0].changes)

    def test_existing_support_include_reports_custom_macro(self):
        self.legacy_layout()
        old = self.root / "eddy_macros.cfg"
        old.write_text(CUSTOM_TAP)
        plan, check = self.plan()
        self.assertTrue(plan.differing_macros)
        plan.apply(check)
        self.assertEqual(read(old), CUSTOM_TAP)
        self.assertNotIn(old, Tree(self.main).files)
        self.assertIn("# [include eddy_macros.cfg]", read(self.legacy))

    def test_rename_existing_calls_without_touching_comments_or_saved_values(self):
        self.legacy_layout()
        self.legacy.write_text(read(self.legacy) + CUSTOM_TAP)
        self.main.write_text("[include macros.cfg]\n" + read(self.main))
        macros = self.root / "macros.cfg"
        source = """[gcode_macro G29]
gcode:
    SET_Z_FROM_PROBE METHOD=tap  # SET_Z_FROM_PROBE stays in this comment
    # EDDY_SETUP
    M117 EDDY_SETUP
[gcode_macro START_PRINT]
gcode:
    set_z_from_probe METHOD=tap
    PROBE_EDDY_CURRENT_CALIBRATE CHIP=eddy
    SET_GCODE_VARIABLE MACRO=EDDY_LDC_PREP VARIABLE=prepared VALUE=0
    {% if printer["gcode_macro EDDY_CURRENT_PREP"].prepared %}
        EDDY_SETUP TARGET=70
    {% endif %}
    RESPOND TYPE=command MSG="action:prompt_button Begin|EDDY_TEMP_CALIBRATE|primary"
[delayed_gcode sample]
gcode: EDDY_SETUP
"""
        macros.write_text(source)
        plan, check = self.plan()
        self.assertEqual(read(macros), source)
        plan.apply(check)
        result = read(macros)
        self.assertEqual(result.count("_SET_Z_FROM_PROBE METHOD=tap"), 2)
        for line in ("# SET_Z_FROM_PROBE stays", "# EDDY_SETUP", "M117 EDDY_SETUP",
                     "PROBE_EDDY_CURRENT_CALIBRATE CHIP=eddy", "MACRO=_EDDY_LDC_PREP",
                     'printer["gcode_macro _EDDY_CURRENT_PREP"]', 'EDDY_TAP_SETUP TARGET=70',
                     "Begin|_EDDY_TEMP_CALIBRATE|", "gcode: EDDY_TAP_SETUP"):
            self.assertIn(line, result)
        tree = Tree(self.main)
        self.assertIsNone(tree.one("gcode_macro SET_Z_FROM_PROBE"))
        self.assertEqual(tree.one("gcode_macro _SET_Z_FROM_PROBE").path.name, "eddy_macros.cfg")
        self.assertFalse(self.plan(update=True)[0].changes)
        backup = next(self.root.glob("eddy_wizard_backups/*/*-macros.cfg.before"))
        self.assertEqual(read(backup), source)

    def test_update_refreshes_read_only_macros_and_preserves_settings(self):
        self.legacy_layout()
        self.install()
        settings = self.dest.read_bytes()
        macros = self.dest.parent / "eddy_macros.cfg"
        release = self.root.parents[1] / "release"
        shutil.copytree(ROOT / "printer_data/config", release)
        updated = macros.read_bytes() + b"\n# Updated release\n"
        (release / macros.name).write_bytes(updated)
        with patch("install_eddy.CONFIG", release):
            self.install(update=True)
            self.assertEqual(macros.read_bytes(), updated)
            self.assertEqual(macros.stat().st_mode & 0o777, 0o444)
            self.assertEqual(self.dest.read_bytes(), settings)
            self.assertFalse(self.plan(update=True)[0].changes)

    def test_four_z_corexy_uses_existing_gantry_and_custom_settings(self):
        self.main.write_text(BASE.replace("-31", "0").replace("391", "323").replace("386", "364")
                             + "[stepper_z3]\n[include options/probe/eddy.cfg]\n" + SAVED)
        nested = self.root / "options/probe/eddy.cfg"
        nested.parent.mkdir(parents=True)
        nested.write_text(PROBE + MESH.replace("355,350", "310,340") +
                          "[quad_gantry_level]\ngantry_corners:\n    -10,-10\n    340,370\n"
                          "points:\n    20,25\n    20,310\n    290,310\n    290,25\n"
                          "retries: 6\n[safe_z_home]\nhome_xy_position: 150,140\n")
        data = self.install()
        self.assertIn("# [include options/probe/eddy.cfg]", read(self.main))
        self.assertIn("retries: 6", data)
        self.assertIn("home_xy_position: 150,140", data)
        self.assertIn("#[z_tilt]", data)
        self.assertTrue(read(self.main).endswith(SAVED))

    def test_existing_canonical_custom_text_and_missing_mesh(self):
        self.main.write_text(BASE + "[include eddy/eddy.cfg]\n" + SAVED)
        self.dest.parent.mkdir()
        self.dest.write_text("# My own settings\n" + PROBE + HOME)
        with patch("builtins.input", side_effect=["15", "25", "355", "350", "y", "8", "150",
                                                  "160", "0", "n", "n"]):
            data = self.install(guided=True)
        self.assertIn("# My own settings\n" + PROBE + HOME, data)
        self.assertIn("\nscan_overshoot: 8\n", data)
        self.assertFalse(self.plan()[0].changes)

    def test_custom_reset_target_and_unrelated_includes(self):
        self.legacy_layout()
        self.install()
        reset = Tree(self.main).one("gcode_shell_command eddy_clear_calibration")
        cmd = shlex.split(reset.value("command"))
        self.assertEqual(cmd[-2:], ["--config", str(self.main)])
        self.assertEqual(Path(cmd[1]), ROOT / "scripts/clear_eddy_calibration.py")

    def test_conflict_with_other_destination_or_custom_macros(self):
        self.legacy_layout()
        self.dest.parent.mkdir()
        self.dest.write_text(PROBE)
        with self.assertRaisesRegex(Problem, "inactive"):
            self.plan()
        self.dest.unlink()
        (self.root / "eddy_macros.cfg").write_text("[gcode_macro USER_DEFINED]\ngcode:\n    G28\n")
        with self.assertRaisesRegex(Problem, "custom content"):
            self.plan()
        self.assertIn("[include eddy.cfg]", read(self.main))

    def test_preserve_unchanged_files_on_stale_plan(self):
        self.legacy_layout()
        plan, check = self.plan()
        edited = read(self.main) + "# user edit\n"
        self.main.write_text(edited)
        with self.assertRaisesRegex(Problem, "changed during review"):
            plan.apply(check)
        self.assertEqual(read(self.main), edited)
        self.assertFalse(self.dest.exists())

    def test_missing_offsets_zero_reference_and_inactive_canonical(self):
        self.main.write_text(BASE + SAVED)
        self.dest.parent.mkdir()
        self.dest.write_text(PROBE.replace("x_offset: 0\n", "") +
                             MESH.replace("zero_reference_position: 188.5,185\n", ""))
        with patch("builtins.input", side_effect=["5", "180", "175"]):
            self.install(guided=True)
        tree = Tree(self.main)
        self.assertEqual(tree.probe().value("x_offset"), "5")
        self.assertEqual(tree.one("bed_mesh").value("zero_reference_position"), "180, 175")
        self.assertFalse(self.plan()[0].changes)

    def test_no_implicit_calibration_reuse(self):
        self.main.write_text(BASE + SAVED)
        with self.assertRaisesRegex(Problem, "Saved Eddy calibration"):
            self.plan(guided=True)

    def test_canonical_with_external_mesh_and_screws(self):
        self.main.write_text(BASE + "[include eddy/eddy.cfg]\n" + SAVED)
        self.dest.parent.mkdir()
        self.dest.write_text("# Private notes\n" + PROBE + "[include ../mesh.cfg]\n")
        (self.root / "mesh.cfg").write_text(MESH + "[bed_screws]\nscrew1: 10,10\n"
                                            "screw2: 100,10\nscrew3: 50,100\n")
        data = self.install()
        self.assertIn("# [include ../mesh.cfg]", data)
        self.assertIn("# Private notes", data)
        self.assertIn("screw3: 50,100", data)
        self.assertFalse(self.plan()[0].changes)

    def test_shared_board_remains_in_original_file(self):
        self.main.write_text(BASE + "[include old.cfg]\n" + SAVED)
        old = self.root / "old.cfg"
        old.write_text("[mcu eddy]\nserial: /dev/example\n[fan]\npin: eddy:gpio20\n" +
                       PROBE.replace("EBBCan", "eddy") + MESH)
        self.install()
        self.assertIn("\n[include old.cfg]", read(self.main))
        self.assertEqual(Tree(self.main).one("mcu eddy").path, old)

    def test_fresh_qgl_and_screw_assists(self):
        self.main.write_text(BASE + "[stepper_z3]\n" + MESH)
        answers = ["1", "/dev/example", "0", "0", "n", "1", "2", "y",
                   "-10", "-10", "400", "400", "20", "30", "20", "320",
                   "320", "320", "320", "30", "y", "3", "20", "20", "50", "300",
                   "300", "20", "y", "3", "20", "20", "50", "300", "300", "20", "CW-M4"]
        with patch("builtins.input", side_effect=answers):
            data = self.install(guided=True, machine="corexy")
        self.assertIn("\n[quad_gantry_level]\n", data)
        self.assertIn("\n[bed_screws]\n", data)
        self.assertIn("\n[screws_tilt_adjust]\n", data)
        self.assertIn("screw_thread: CW-M4", data)
        self.assertFalse(self.plan()[0].changes)

    def test_dedicated_board_and_temperature(self):
        self.main.write_text(BASE + "[include eddy.cfg]\n" + SAVED)
        self.legacy.write_text("[mcu eddy]\nserial: /dev/custom\n[temperature_sensor my_board]\n"
                               "sensor_type: temperature_mcu\nsensor_mcu: eddy\n"
                               "[temperature_probe coil]\nsensor_pin: eddy:gpio26\nsensor_type: Generic 3950\n" +
                               PROBE.split("i2c_mcu")[0] + "i2c_mcu: eddy\ni2c_bus: custom\n"
                               "x_offset: 0\ny_offset: 0\n" + MESH)
        self.install()
        tree = Tree(self.main)
        for key in ("mcu eddy", "temperature_sensor my_board", "temperature_probe coil"):
            self.assertEqual(tree.one(key).path, self.dest)
        self.assertEqual(tree.probe().value("i2c_bus"), "custom")
        self.assertFalse(self.plan()[0].changes)

    def test_duplicate_and_broken_includes_never_write(self):
        for extra in (MESH, "[include missing.cfg]\n", PROBE, "[safe_z_home]\nhome_xy_position: 10,10\n"):
            self.legacy_layout()
            original = extra + read(self.main)
            self.main.write_text(original)
            with self.assertRaises(Problem):
                self.plan()
            self.assertEqual(read(self.main), original)
            self.assertFalse(self.dest.exists())

    def test_failure_rolls_back(self):
        self.legacy_layout()
        before = {p: p.read_bytes() for p in (self.main, self.legacy)}
        plan, _ = self.plan()
        def fail():
            raise Problem("injected failure")
        with self.assertRaises(Problem):
            plan.apply(fail)
        for p, data in before.items():
            self.assertEqual(p.read_bytes(), data)
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.extras / "gcode_shell_command.py").exists())

    def test_travel_and_overshoot(self):
        for mesh in (MESH.replace("355,350", "390,350"), MESH.replace("15,25", "15,0"),
                     MESH.replace("overshoot: 8", "overshoot: 0")):
            self.main.write_text(BASE + PROBE + mesh)
            with self.assertRaises(Problem):
                self.plan()

    def test_fresh_hardware(self):
        for mode, identity in (("1", "/dev/example"), ("2", "aaaabbbbcccc"), ("3", "EBBCan")):
            with self.subTest(mode=mode):
                self.main.write_text(BASE)
                answers = [mode, identity]
                if mode == "3":
                    answers += ["2", "PB3", "PB4"]
                answers += ["20", "0", "5", "10", "330", "300", "n", "180", "150"]
                if mode != "3":
                    answers += ["n"]
                answers += ["2", "160", "150", "0", "n", "n"]
                with patch("builtins.input", side_effect=answers):
                    plan, _ = self.plan(guided=True)
                data = plan.changes[self.dest].decode()
                self.assertIn(identity, data)
                self.assertIn("\n[safe_z_home]\nhome_xy_position: 160, 150", data)
                self.assertIn("#scan_overshoot:", data)
                self.assertNotIn("\n[temperature_probe", data)
                self.assertFalse(self.dest.exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Bash and POSIX links")
    def run_installer(self, *args):
        env = dict(os.environ, HOME=str(self.root.parents[1]), XDG_CONFIG_HOME=str(self.state.parent),
                   CONFIG_DIR=str(self.root), KLIPPER_DIR=str(self.extras.parents[1]),
                   KLIPPER_EXTRAS_DIR=str(self.extras))
        env.pop("SUDO_USER", None)
        # Wizard-only uninstall requests a service restart. Stub it in the fixture.
        for name in ("systemctl", "sudo"):
            stub = self.extras / name
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        env["PATH"] = str(self.extras) + os.pathsep + env["PATH"]
        result = subprocess.run(["bash", str(ROOT / "install.sh"), *args], env=env,
                                input="", text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_shell_wizard_uninstall_keeps_variables_and_commented_original(self):
        self.legacy_layout()
        self.legacy.write_text(read(self.legacy) + VARIABLES +
                               "[gcode_macro SET_Z_FROM_PROBE]\ngcode:\n    PROBE METHOD=tap\n")
        with patch("builtins.input", side_effect=["n", "n"]):
            self.install(guided=True)
        macros = self.dest.parent / "eddy_macros.cfg"
        self.assertTrue(macros.is_file())
        self.run_installer("--uninstall-wizard", "--yes")
        self.assertFalse(macros.exists())
        self.assertFalse((self.state / "eddy_macros.installed.sha256").exists())
        tree = Tree(self.main)
        self.assertEqual(tree.one("save_variables").path, self.main)
        self.assertIsNone(tree.one("gcode_macro _SET_Z_FROM_PROBE"))
        self.assertIn("# [gcode_macro SET_Z_FROM_PROBE]", read(self.legacy))
        self.assertTrue(read(self.main).endswith(SAVED))

    def test_shell_preview_install_and_uninstall(self):
        self.legacy_layout()
        self.legacy.write_text(read(self.legacy) + VARIABLES)
        summary = self.run_installer("--preview")
        self.assertIn("Preview only", summary)
        self.assertNotIn("@@ -", summary)
        self.assertIn("eddy_macros.cfg (read-only)", summary)
        self.assertIn("--preview --diff", summary)
        self.assertIn("@@ -", self.run_installer("--preview", "--diff"))
        self.assertFalse(self.dest.exists())
        self.assertIn("Verified active", self.run_installer("--yes"))
        self.assertIn("No changes required", self.run_installer("--yes"))
        self.assertIn("Full Eddy Uninstall complete", self.run_installer("--uninstall-all", "--yes"))
        self.assertIn(VARIABLES, read(self.main))
        self.assertTrue(read(self.main).endswith(SAVED))
        self.assertIn(HOME, read(self.main))


if __name__ == "__main__":
    unittest.main()
