"""Plan, preview and apply one reversible Eddy installation."""
from __future__ import annotations

import argparse
import difflib
import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from eddy_config import (INCLUDE, LEGACY_KEYS, WIZARD, Problem, Tree, add_to_canonical, migrate_calls,
                         choose_sections, comment_sources, read, render_template,
                         sections, verify)
from eddy_setup import ask, collect, number, yes
from eddy_dashboard import dashboard_changes

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "printer_data" / "config"
TEMPLATES = CONFIG / "templates"


def plan_variables(tree, probe, guided, disabled, messages):
    """Select one existing store. Only the section can move, never the data."""
    saves = tree.by_name.get("save_variables", [])
    if not saves:
        filename = str(tree.printer.parent / "saved_variables.cfg")
        messages.append(f"Add [save_variables] to printer.cfg using {filename}")
        return f"[save_variables]\nfilename: {filename}\n\n", filename

    def in_eddy(sec):
        return probe is not None and sec.path == probe.path and sec.path != tree.printer

    def priority(sec):
        if sec.path == tree.printer:
            return 0
        return 2 if in_eddy(sec) else 1

    choices = {}
    for sec in sorted(saves, key=priority):
        filename = sec.value("filename")
        if not filename:
            raise Problem(f"Missing filename in {sec.where}")
        choices.setdefault(os.path.expanduser(filename), sec)
    options = list(choices.values())
    selected = options[0]
    if len(options) > 1:
        print("Different [save_variables] files found. Only one will be used. Data files stay separate.")
        for i, sec in enumerate(options, 1):
            print(f"  {i}) {sec.value('filename')} in {sec.where}")
        if not guided:
            raise Problem("Choose a [save_variables] filename in interactive Install / Repair.")
        valid = {str(i) for i in range(1, len(options)+1)}
        choice = ask("Which variables file should Klipper use?", check=valid.__contains__)
        selected = options[int(choice)-1]

    filename = selected.value("filename")
    move = in_eddy(selected)
    destination = tree.printer if move else selected.path
    disabled.extend((sec, str(destination)) for sec in saves if move or sec is not selected)
    if not move:
        messages.append(f"Keep {selected.where} using {filename}")
        return "", filename
    messages.append(f"Move [save_variables] to printer.cfg using {filename}")
    return selected.text.rstrip("\r\n") + "\n\n", filename


def macro_body(section):
    return [line.rstrip() for line in section.text.splitlines()[1:]
            if line.strip() and not line.lstrip().startswith(("#", ";"))]


def file_mode(path):
    if path.is_symlink() or not path.is_file():
        return None
    return stat.S_IMODE(path.stat().st_mode)


def snapshot(path):
    if path.is_symlink():
        return Path(os.readlink(path))
    if path.exists():
        return path.read_bytes()
    return None


def replace(path, value, mode=None):
    """Replace one file atomically, keeping the original mode on config edits."""
    if value is None:
        path.unlink()
        return
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".eddy-") as staging:
        tmp = Path(staging) / "new"
        if isinstance(value, Path):
            tmp.symlink_to(value)
        else:
            tmp.write_bytes(value)
            if mode is None:
                mode = file_mode(path)
            if mode is None:
                mode = 0o644
            tmp.chmod(mode)
        os.replace(tmp, path)


class Plan:
    def __init__(self, root):
        self.root = root
        self.original = {}
        self.changes = {}
        self.messages = []
        self.original_modes = {}
        self.modes = {}
        self.differing_macros = False
        self.dashboards = {}

    def put(self, path, value, mode=None):
        old = self.original.setdefault(path, snapshot(path))
        self.original_modes[path] = file_mode(path)
        if mode is not None:
            self.modes[path] = mode
        if value != old or (mode is not None and self.original_modes[path] != mode):
            self.changes[path] = value

    def support(self, state, extras, tree, disabled):
        folder = self.root / "eddy"
        reset = read(TEMPLATES / (WIZARD[2] + ".template"))
        script = shlex.quote(str(ROOT / "scripts" / "clear_eddy_calibration.py"))
        # The reset helper must target the same printer as this installation.
        reset = reset.replace("__EDDY_CLEAR_SCRIPT__", script)
        reset = reset.replace("command: /usr/bin/python3 " + script,
                              "command: /usr/bin/python3 " + script + " --config "
                              + shlex.quote(str(self.root / "printer.cfg")))
        extension = "gcode_shell_command.py"
        sources = {folder / name: (CONFIG / name).read_bytes() for name in WIZARD[:2]}
        sources[folder / WIZARD[2]] = reset.encode()
        sources[extras / extension] = (ROOT / "klipper/klippy/extras" / extension).read_bytes()
        for path, data in sources.items():
            record = state / (path.stem + ".installed.sha256")
            current = snapshot(path)
            previous = read(record).strip() if record.is_file() else ""
            managed = isinstance(current, bytes) and hashlib.sha256(current).hexdigest() == previous
            support = path.name in WIZARD
            legacy_link = (path.name in WIZARD[:2] and isinstance(current, Path)
                           and path.resolve() == (CONFIG / path.name).resolve())
            if current is not None and current != data and not managed and not legacy_link:
                if support:
                    raise Problem(f"Custom Wizard file at {path}. Review and move it before installation.")
                if not path.is_file():
                    raise Problem(f"Broken support link: {path}")
                self.messages.append(f"Keep existing custom support file {path}")
                if record.is_file():
                    self.put(record, None)
                continue
            if support:
                self.resolve_macros(tree, path, data, disabled)
            self.put(path, data, mode=0o444 if support else None)
            self.put(record, (hashlib.sha256(data).hexdigest() + "\n").encode())

    def resolve_macros(self, tree, path, data, disabled):
        """Only disable exact names provided by this release of the Wizard."""
        for sec in sections(path, data.decode()):
            if not sec.key.startswith(("gcode_macro ", "delayed_gcode ")):
                continue
            # A legacy support include is disabled as a unit. Compare its
            # macros as well, without writing through links to the checkout.
            keys = [sec.key]
            if sec.key in LEGACY_KEYS:
                keys.append(LEGACY_KEYS[sec.key])
            active = [entry for key in keys for entry in tree.by_name.get(key, ())]
            legacy = [entry for key in keys for entry in tree.legacy_support.get(key, ())]
            for existing in active + legacy:
                if macro_body(existing) != macro_body(sec):
                    self.differing_macros = True
                    self.messages.append(f"Replace differing {existing.where} with the Wizard version")
                    if sec.key == "gcode_macro _set_z_from_probe":
                        self.messages.append("_SET_Z_FROM_PROBE defaults to automatic. Use METHOD=tap to request tap.")
            disabled.extend((existing, str(path)) for existing in active)

    def show(self, diff=False):
        print("\nInstallation plan")
        for message in self.messages:
            print("  " + message.replace(str(self.root) + os.sep, ""))
        for path, value in self.changes.items():
            old = self.original[path]
            action = "Clear ownership record " if value is None else "Create " if old is None else "Update "
            if not diff and path.name.endswith(".installed.sha256"):
                continue
            display = path.relative_to(self.root) if self.root in path.parents else path
            label = " (read-only)" if path in self.modes else ""
            print("  " + action + str(display) + label)
            if diff and path.suffix == ".cfg" and isinstance(value, bytes):
                before = read(path).splitlines() if path.is_file() else []
                print("\n".join(difflib.unified_diff(before, value.decode().splitlines(),
                                                     str(path), str(path), lineterm="")))
        if not self.changes and not self.dashboards:
            print("Already installed. No changes required.")

    def apply(self, check):
        if not self.changes and not self.dashboards:
            return
        folder = self.root / "eddy_wizard_backups"
        if folder.is_symlink():
            raise Problem(f"Backup folder must be local: {folder}")
        backup = folder / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup.mkdir(mode=0o700, parents=True)
        for ui, (before, _) in self.dashboards.items():
            (backup / (ui + "-macros.before.json")).write_text(json.dumps(before, indent=2), encoding="utf-8")
        manifest = {"actions": self.messages, "files": []}
        for i, path in enumerate(self.changes):
            old = self.original[path]
            if snapshot(path) != old or file_mode(path) != self.original_modes[path]:
                raise Problem(f"{path} changed during review. Re-run discovery.")
            entry = {"path": str(path), "backup": None}
            if old is not None:
                name = f"{i:03d}-{path.name}.before"
                shutil.copy2(path, backup / name, follow_symlinks=False)
                entry["backup"] = name
                if isinstance(old, Path):
                    entry["link"] = str(old)
            manifest["files"].append(entry)
        (backup / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"Originals and migration manifest: {backup}")
        applied = []
        try:
            for path, value in self.changes.items():
                if snapshot(path) != self.original[path] or file_mode(path) != self.original_modes[path]:
                    raise Problem(f"{path} changed during review. Re-run discovery.")
                replace(path, value, self.modes.get(path))
                applied.append(path)
            check()
            for path, mode in self.modes.items():
                if file_mode(path) != mode or snapshot(path) != self.changes.get(path, self.original[path]):
                    raise Problem(f"Could not verify read-only Wizard file {path}.")
        except BaseException:
            failed = []
            for path in reversed(applied):
                try:
                    replace(path, self.original[path], self.original_modes[path])
                except OSError:
                    failed.append(str(path))
            if failed:
                raise Problem(f"Restore these files from {backup}: {failed}")
            print("Rolled back all installer file changes.")
            raise
        # A disconnected dashboard must not roll back a verified installation.
        for ui, (before, after) in self.dashboards.items():
            try:
                check_printer(self.root / "printer.cfg")
                if read_dashboard(ui) != before:
                    raise Problem("Dashboard changed during review. Run Install / Repair again.")
                moonraker("/server/database/item", "POST",
                          {"namespace": ui, "key": "macros", "value": after})
                if read_dashboard(ui) != after:
                    raise Problem("Could not verify saved group.")
                print(f"Updated {ui} Eddy group. Refresh the dashboard after Klipper restarts.")
            except DASHBOARD_ERRORS as exc:
                print(f"[WARN] {ui} group not verified. {exc} Review the dashboard or retry Install / Repair.")


def build_plan(root, state, extras, inactive=(), guided=False, update=False, machine="unspecified"):
    printer = root / "printer.cfg"
    tree = Tree(printer, legacy=True)
    dest = tree.dest
    if dest.parent.is_symlink() or dest.is_symlink():
        raise Problem(f"Review the symlink at {dest} or its parent before migration.")
    if dest.exists() and dest not in tree.files:
        if tree.probe():
            raise Problem(f"Both an active probe and inactive {dest} exist. Resolve before migrating.")
        tree.visit(dest, set())
        if not tree.probe() or tree.probe().path != dest:
            raise Problem(f"Inactive {dest} does not define a native probe. Review it first.")
    probe = tree.probe()
    if dest in tree.files and (not probe or probe.path != dest):
        raise Problem(f"Existing {dest} is not the active probe source. Review before migrating.")
    chosen = choose_sections(tree, probe)
    saved = re.findall(r"(?im)^#\*#\s*\[(probe_eddy_current\s+[^\]]+)\]", tree.files[printer])
    if any(not probe or section.lower() != probe.key for section in saved):
        raise Problem("Saved Eddy calibration has no matching active probe. Review the hardware and includes before setup.")
    outside = {slot: s for slot, s in chosen.items() if s.path != dest}
    if update and (outside or not probe or probe.path != dest or not tree.one("bed_mesh")):
        raise Problem("Update would require migration. Run Install / Repair to review it.")
    plan = Plan(root)
    disabled = []
    variables, filename = plan_variables(tree, probe, guided, disabled, plan.messages)
    plan.support(state, extras, tree, disabled)
    template = (TEMPLATES / "eddy.cfg.template").read_text(encoding="utf-8")
    for slot in ("safe_z_home", "homing_override", "z_tilt", "quad_gantry_level",
                 "bed_screws", "screws_tilt_adjust"):
        if slot in chosen:
            print("Found", chosen[slot].where)
    if probe:
        print("Found", probe.where)
        if "mcu eddy" not in chosen:
            plan.messages.append("Keep existing MCU in place: " + probe.value("i2c_mcu", "mcu"))
    additions, fresh = collect(tree, template, chosen, inactive, guided, machine)
    for slot, fields in additions.items():
        for key, value in fields.items():
            plan.messages.append(f"Add {key} = {value} to [{chosen[slot].name}]")
    for slot in fresh:
        plan.messages.append(f"Create [{slot}]")
    edits, reasons = comment_sources(tree, outside.values(), disabled)
    plan.messages.extend(reasons)
    if dest in tree.files:
        data = edits.get(dest, tree.files[dest])
        # Fill missing options directly after active headers. Keep everything
        # else (including custom comments and formatting) exactly as supplied.
        for slot, fields in additions.items():
            if slot not in outside:
                header = chosen[slot].lines[chosen[slot].start]
                pos = next(s.start for s in sections(dest, data) if s.key == chosen[slot].key)
                lines = data.splitlines(True)
                lines[pos] = header.rstrip("\r\n") + "\n" + "".join(
                    f"{key}: {value}\n" for key, value in fields.items())
                data = "".join(lines)
        for name in WIZARD:
            if not any(sec.path == dest and target == dest.parent / name for sec, target, _ in tree.edges):
                data = f"[include {name}]\n" + data
        data = add_to_canonical(data, template, outside, additions, fresh)
    else:
        data = render_template(template, chosen, additions, fresh)
    edits[dest] = data
    main = edits.get(printer, tree.files[printer])
    prefix = ""
    if not any(target == dest for _, target, _ in tree.edges):
        prefix += "# >>> Klipper Eddy Tap Wizard >>>\n" + INCLUDE + "\n# <<< Klipper Eddy Tap Wizard <<<\n\n"
        plan.messages.append("Activate [include eddy/eddy.cfg] in printer.cfg")
    edits[printer] = prefix + variables + main
    for path, content in {**tree.files, **edits}.items():
        updated = migrate_calls(path, content, plan.messages)
        if updated != content:
            edits[path] = updated
    for path in [dest] + [p for p in edits if p not in (dest, printer)] + [printer]:
        if edits[path] == tree.files.get(path):
            continue
        if path.resolve() != path or root not in path.parents or path in plan.changes:
            raise Problem(f"Cannot safely edit linked, external or managed file {path}.")
        plan.original[path] = tree.files[path].encode() if path in tree.files else None
        plan.put(path, edits[path].encode())
    if update and any(p in plan.changes for p in edits):
        raise Problem("Update needs to migrate user settings or macro calls. Run Install / Repair for review.")
    stores = {Path(os.path.expanduser(s.value("filename"))).resolve()
              for s in tree.by_name.get("save_variables", [])}
    stores.add(Path(os.path.expanduser(filename)).resolve())
    if any(p.resolve() in stores for p in plan.changes):
        raise Problem("A [save_variables] filename overlaps an installation target. Review before setup.")
    expected = [s.name for s in chosen.values()] + list(fresh)
    simulated = {p: v.decode() for p, v in plan.changes.items() if p.suffix == ".cfg"}
    verify(Tree(printer, simulated), expected, filename)
    z = tree.one("stepper_z")
    if not z or number(z.value("position_min", "0")) > -1:
        plan.messages.append("Review Z travel for Tap before calibration. Stepper limits will stay unchanged.")
    force = tree.one("force_move")
    if not tree.one("respond") or not force or force.value("enable_force_move").lower() != "true":
        plan.messages.append("Check [respond] and [force_move] enable_force_move before starting the Wizard.")
    return plan, lambda: verify(Tree(printer), expected, filename)


def moonraker(endpoint, method="GET", payload=None):
    """Use local Moonraker only. Never follow redirects or retry a restart."""
    connection = http.client.HTTPConnection("127.0.0.1", 7125, timeout=5)
    try:
        url = endpoint if endpoint.startswith("/") else "/printer/" + endpoint
        if payload is None:
            connection.request(method, url)
        else:
            connection.request(method, url, json.dumps(payload), {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise Problem(f"Moonraker returned HTTP {response.status}.")
        body = json.loads(response.read())
        if not isinstance(body, dict) or "result" not in body:
            raise Problem("Unexpected response from Moonraker.")
        return body["result"]
    finally:
        connection.close()


def check_printer(printer):
    info = moonraker("info")
    config = info.get("config_file") if isinstance(info, dict) else None
    if not isinstance(config, str) or not os.path.isabs(config) or Path(config).resolve() != printer:
        raise Problem("Moonraker could not confirm the same printer.cfg.")
    return info


DASHBOARD_ERRORS = (OSError, http.client.HTTPException, ValueError, RuntimeError, TypeError, KeyError)


def read_dashboard(ui):
    data = moonraker("/server/database/item?namespace=" + ui)["value"]
    if not isinstance(data, dict):
        raise Problem("Unrecognized Moonraker namespace.")
    return data.get("macros", {})


def plan_dashboards(plan):
    try:
        check_printer(plan.root / "printer.cfg")
        namespaces = moonraker("/server/database/list")["namespaces"]
        if not isinstance(namespaces, list):
            raise Problem("Missing Moonraker namespace list.")
    except DASHBOARD_ERRORS as exc:
        plan.messages.append(f"Dashboard grouping skipped. {exc} Retry Install / Repair with Moonraker available.")
        return
    if not {"fluidd", "mainsail"}.intersection(namespaces):
        plan.messages.append("No dashboard settings found. Open Fluidd or Mainsail and rerun Install / Repair.")
    for ui in ("fluidd", "mainsail"):
        if ui not in namespaces:
            continue
        try:
            before = read_dashboard(ui)
            after = dashboard_changes(ui, before)
            if before != after:
                plan.dashboards[ui] = (before, after)
                plan.messages.append(f"Group EDDY_TAP_SETUP and EDDY_CLEAR_CALIBRATION under Eddy in {ui}")
            if ui == "mainsail" and after.get("mode") != "expert":
                plan.messages.append("Mainsail Simple mode kept. To display Eddy, select Settings > Macros > Expert.")
        except DASHBOARD_ERRORS as exc:
            plan.messages.append(f"Skip {ui} grouping. {exc}")


def check_restart_target(printer):
    if check_printer(printer).get("state") != "ready":
        raise Problem("Klipper is not ready.")
    result = moonraker("objects/query?print_stats=state&idle_timeout=state&pause_resume=is_paused")
    status = result.get("status") if isinstance(result, dict) else None
    if not isinstance(status, dict):
        raise Problem("Missing printer status.")
    def field(obj, name):
        data = status.get(obj)
        return data.get(name) if isinstance(data, dict) else None
    if (field("print_stats", "state") not in ("standby", "complete", "cancelled")
            or field("idle_timeout", "state") not in ("Idle", "Ready")
            or field("pause_resume", "is_paused") is not False):
        raise Problem("Printer is busy, paused or its idle state could not be confirmed.")


def offer_restart(printer, interactive):
    """Run outside the file transaction. A restart failure must not undo the install."""
    requested = False
    try:
        if interactive and yes("Printer idle and safe to reset? Send FIRMWARE_RESTART now?"):
            check_restart_target(printer)
            requested = True
            if moonraker("firmware_restart", "POST") != "ok":
                raise Problem("Unexpected restart response.")
            print("Moonraker accepted FIRMWARE_RESTART. Wait for Klipper to report Ready before EDDY_TAP_SETUP.")
            return
    except (KeyboardInterrupt, EOFError):
        print()
    except (OSError, http.client.HTTPException, ValueError, RuntimeError) as exc:
        print(f"[WARN] Could not confirm firmware restart: {exc}")
    if requested:
        print("Check Klipper status before retrying. The restart may already be in progress.")
    print("Configuration installed. If a restart is still needed, run FIRMWARE_RESTART in the "
          "printer console when idle, before EDDY_TAP_SETUP.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("state", type=Path)
    parser.add_argument("extras", type=Path)
    parser.add_argument("--machine", default="unspecified")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--diff", action="store_true")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("inactive", nargs="*", type=Path)
    args = parser.parse_intermixed_args()
    if args.diff and not args.preview:
        parser.error("--diff requires --preview")
    guided = sys.stdin.isatty() and not (args.update or args.yes)
    try:
        plan, check = build_plan(args.root.resolve(), args.state.resolve(), args.extras.resolve(),
                                 args.inactive, guided, args.update, args.machine)
        plan_dashboards(plan)
        plan.show(args.diff)
        if args.preview:
            if not args.diff and plan.changes:
                print("For the full configuration diff, run bash install.sh --preview --diff")
            print("Preview only. No files changed.")
            return 0
        if not plan.changes and not plan.dashboards:
            return 0
        if args.yes and plan.differing_macros:
            raise Problem("Replacing customized macros requires final approval. Run Install / Repair without --yes.")
        if not args.yes and (not sys.stdin.isatty() or not yes("Back up and apply this plan?")):
            print("Cancelled. No files changed.")
            return 0
        plan.apply(check)
        print("Verified active sections and includes.")
        if any(path.suffix in (".cfg", ".py") for path in plan.changes):
            offer_restart(plan.root / "printer.cfg", sys.stdin.isatty() and not args.yes)
        return 0
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.")
        return 1
    except (Problem, OSError, UnicodeError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
