"""Plan, preview and apply one reversible Eddy installation."""
from __future__ import annotations

import argparse
import difflib
import hashlib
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

from eddy_config import (INCLUDE, WIZARD, Problem, Tree, add_to_canonical,
                         choose_sections, comment_sources, read, render_template,
                         sections, verify)
from eddy_setup import collect, number, yes

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "printer_data" / "config"
TEMPLATES = CONFIG / "templates"


def snapshot(path):
    if path.is_symlink():
        return Path(os.readlink(path))
    if path.exists():
        return path.read_bytes()
    return None


def replace(path, value):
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
            mode = stat.S_IMODE(path.stat().st_mode) if path.is_file() and not path.is_symlink() else 0o644
            tmp.chmod(mode)
        os.replace(tmp, path)


class Plan:
    def __init__(self, root):
        self.root = root
        self.original = {}
        self.changes = {}
        self.messages = []

    def put(self, path, value):
        old = self.original.setdefault(path, snapshot(path))
        if value != old:
            self.changes[path] = value

    def support(self, state, extras):
        folder = self.root / "eddy"
        for name in WIZARD[:2]:
            path = folder / name
            src = CONFIG / name
            if path.exists() and path.resolve() != src.resolve() and snapshot(path) != src.read_bytes():
                raise Problem(f"Custom Wizard file at {path}. Review and move it before installation.")
            self.put(path, src)
        reset = read(TEMPLATES / (WIZARD[2] + ".template"))
        script = shlex.quote(str(ROOT / "scripts" / "clear_eddy_calibration.py"))
        # The reset helper must target the same printer as this installation.
        reset = reset.replace("__EDDY_CLEAR_SCRIPT__", script)
        reset = reset.replace("command: /usr/bin/python3 " + script,
                              "command: /usr/bin/python3 " + script + " --config "
                              + shlex.quote(str(self.root / "printer.cfg")))
        for path, data, record in (
                (folder / WIZARD[2], reset.encode(), state / "eddy_clear_calibration.installed.sha256"),
                (extras / "gcode_shell_command.py",
                 (ROOT / "klipper/klippy/extras/gcode_shell_command.py").read_bytes(),
                 state / "gcode_shell_command.installed.sha256")):
            current = snapshot(path)
            previous = read(record).strip() if record.is_file() else ""
            if isinstance(current, Path) or (current is not None and current != data and
                                            hashlib.sha256(current).hexdigest() != previous):
                if not path.is_file():
                    raise Problem(f"Broken support link: {path}")
                self.messages.append(f"Keep existing custom support file {path}")
                if record.is_file():
                    self.put(record, None)
                continue
            self.put(path, data)
            self.put(record, (hashlib.sha256(data).hexdigest() + "\n").encode())

    def show(self, diff=False):
        print("\nInstallation plan")
        for message in self.messages:
            print("  " + message)
        for path, value in self.changes.items():
            old = self.original[path]
            action = "Clear ownership record " if value is None else "Create " if old is None else "Update "
            print("  " + action + str(path))
            if diff and path.suffix == ".cfg" and isinstance(value, bytes):
                before = old.decode().splitlines() if isinstance(old, bytes) else []
                print("\n".join(difflib.unified_diff(before, value.decode().splitlines(),
                                                     str(path), str(path), lineterm="")))
        if not self.changes:
            print("Already installed. No changes required.")

    def apply(self, check):
        if not self.changes:
            return
        folder = self.root / "eddy_wizard_backups"
        if folder.is_symlink():
            raise Problem(f"Backup folder must be local: {folder}")
        backup = folder / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup.mkdir(mode=0o700, parents=True)
        manifest = {"actions": self.messages, "files": []}
        for i, path in enumerate(self.changes):
            old = self.original[path]
            if snapshot(path) != old:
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
                if snapshot(path) != self.original[path]:
                    raise Problem(f"{path} changed during review. Re-run discovery.")
                replace(path, value)
                applied.append(path)
            check()
        except BaseException:
            failed = []
            for path in reversed(applied):
                try:
                    replace(path, self.original[path])
                except OSError:
                    failed.append(str(path))
            if failed:
                raise Problem(f"Restore these files from {backup}: {failed}")
            print("Rolled back all installer file changes.")
            raise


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
    plan.support(state, extras)
    template = (TEMPLATES / "eddy.cfg.template").read_text(encoding="utf-8")
    save = tree.one("save_variables")
    for slot in ("safe_z_home", "homing_override", "z_tilt", "quad_gantry_level",
                 "bed_screws", "screws_tilt_adjust"):
        if slot in chosen:
            print("Found", chosen[slot].where)
    if probe:
        print("Found", probe.where)
        if "mcu eddy" not in chosen:
            plan.messages.append("Keep existing MCU in place: " + probe.value("i2c_mcu", "mcu"))
    if save and not save.value("filename"):
        raise Problem(f"Missing filename in {save.where}")
    additions, fresh = collect(tree, template, chosen, inactive, guided, machine)
    for slot, fields in additions.items():
        plan.messages.append(f"Add {fields} to [{chosen[slot].name}]")
    for slot in fresh:
        plan.messages.append(f"Create [{slot}]")
    edits, reasons = comment_sources(tree, outside.values())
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
    if not save:
        prefix += f"[save_variables]\nfilename: {root / 'saved_variables.cfg'}\n\n"
        plan.messages.append("Add [save_variables] before printer settings")
    edits[printer] = prefix + main
    for path in [dest] + [p for p in edits if p not in (dest, printer)] + [printer]:
        if edits[path] == tree.files.get(path):
            continue
        if path.resolve() != path or root not in path.parents or path in plan.changes:
            raise Problem(f"Cannot safely edit linked, external or managed file {path}.")
        plan.original[path] = tree.files[path].encode() if path in tree.files else None
        plan.put(path, edits[path].encode())
    if update and any(p in plan.changes for p in edits):
        raise Problem("Update would change user configuration. Review via Install / Repair.")
    expected = [s.name for s in chosen.values()] + list(fresh)
    simulated = {p: (read(v) if isinstance(v, Path) else v.decode())
                 for p, v in plan.changes.items() if p.suffix == ".cfg"}
    verify(Tree(printer, simulated), expected)
    z = tree.one("stepper_z")
    if not z or number(z.value("position_min", "0")) > -1:
        plan.messages.append("Review Z travel for Tap before calibration. Stepper limits will stay unchanged.")
    force = tree.one("force_move")
    if not tree.one("respond") or not force or force.value("enable_force_move").lower() != "true":
        plan.messages.append("Check [respond] and [force_move] enable_force_move before starting the Wizard.")
    return plan, lambda: verify(Tree(printer), expected)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("state", type=Path)
    parser.add_argument("extras", type=Path)
    parser.add_argument("--machine", default="unspecified")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("inactive", nargs="*", type=Path)
    args = parser.parse_intermixed_args()
    guided = sys.stdin.isatty() and not (args.update or args.yes)
    try:
        plan, check = build_plan(args.root.resolve(), args.state.resolve(), args.extras.resolve(),
                                 args.inactive, guided, args.update, args.machine)
        plan.show(args.preview)
        if args.preview:
            print("Preview only. No files changed.")
            return 0
        if not plan.changes:
            return 0
        if not args.yes and (not sys.stdin.isatty() or not yes("Back up and apply this plan?")):
            print("Cancelled. No files changed.")
            return 0
        plan.apply(check)
        print("Verified active sections and includes. Review the configuration and restart Klipper manually.")
        return 0
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.")
        return 1
    except (Problem, OSError, UnicodeError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
