"""Read and plan edits to Klipper configuration without running any G-code."""
from __future__ import annotations

import configparser
import glob
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

HEADER = re.compile(r"^\s*\[([^\]]+)\]\s*(?:[#;].*)?$")
OPTION = re.compile(r"^(\s*)([\w.-]+)\s*[:=]\s*(.*)$")
SAVE = re.compile(r"(?m)^#\*#.*SAVE_CONFIG.*$")
WIZARD = ("eddy_setup_wizard.cfg", "eddy_macros.cfg", "eddy_clear_calibration.cfg")
PORTABLE = ("bed_mesh", "safe_z_home", "homing_override", "z_tilt",
            "quad_gantry_level", "bed_screws", "screws_tilt_adjust")
SLOTS = ("mcu eddy", "temperature_sensor eddy", "probe_eddy_current eddy",
         "temperature_probe eddy") + PORTABLE
INCLUDE = "[include eddy/eddy.cfg]"
MARKER = "Migrated by Eddy Tap Wizard"
RENAMED = {name: "_" + name for name in (
    "SET_Z_FROM_PROBE", "SAVE_EDDY_TAP_OFFSET", "EDDY_LDC_PREP", "EDDY_LDC_CALIBRATE",
    "EDDY_CURRENT_PREP", "EDDY_CURRENT_CALIBRATE", "EDDY_TAP_CALIBRATE",
    "EDDY_TEMP_CALIBRATE", "EDDY_SETUP_CANCEL", "EDDY_SETUP_LDC_CONTINUE")}
RENAMED["_EDDY_CLEAR_CALIBRATION"] = "EDDY_CLEAR_CALIBRATION"
RENAMED["EDDY_SETUP"] = "EDDY_TAP_SETUP"
LEGACY_KEYS = {"gcode_macro " + new.lower(): "gcode_macro " + old.lower()
               for old, new in RENAMED.items()}
OLD_COMMAND = re.compile(r"\b(" + "|".join(RENAMED) + r")\b", re.I)
CALL_PREFIX = re.compile(r"(?:\bgcode_macro\s+|\bMACRO\s*=\s*|"
                         r"\baction:prompt_(?:footer_)?button\s+[^|]*\|\s*)$", re.I)


class Problem(ValueError):
    """The config cannot be changed unambiguously."""


def read(path):
    return path.read_bytes().decode("utf-8")


def parse_options(lines):
    """Keep the literal option blocks, including multiline lists and comments."""
    blocks = {}
    current, indent = "", None
    for line in lines:
        if line.strip() and not line.lstrip().startswith(("#", ";")):
            match = OPTION.match(line)
            if indent is None or len(line) - len(line.lstrip()) <= indent:
                if not match:
                    raise Problem("Unrecognized option: " + line.strip())
                indent = len(match[1])
                current = match[2].lower()
                if current in blocks:
                    raise Problem("Duplicate setting: " + current)
        blocks[current] = blocks.get(current, "") + line
    return blocks


@dataclass
class Section:
    path: Path
    start: int
    end: int
    name: str
    lines: list

    @property
    def key(self):
        return self.name.lower()

    @property
    def text(self):
        return "".join(self.lines[self.start:self.end])

    @property
    def blocks(self):
        return parse_options(self.lines[self.start+1:self.end])

    def value(self, key, default=""):
        block = self.blocks.get(key)
        if block is None:
            return default
        first = OPTION.match(block.splitlines()[0])[3]
        return re.split(r"#|\s*;", first, maxsplit=1)[0].strip()

    @property
    def where(self):
        return f"{self.path}:{self.start+1} [{self.name}]"


def sections(path, data):
    """Stop *before* Klipper's autosave material, even for the last section."""
    lines = data.splitlines(True)
    headers = []
    for i, line in enumerate(lines):
        if SAVE.match(line):
            end = i
            break
        header = HEADER.match(line)
        if header:
            headers.append((i, header[1].strip()))
    else:
        end = len(lines)
    result = []
    for i, (start, name) in enumerate(headers):
        stop = headers[i+1][0] if i+1 < len(headers) else end
        if name.lower().startswith("include "):
            stop = start + 1
        # A trailing block of comments often introduces the next section or
        # contains disabled examples. Leave it in the source file. Inline
        # comments and notes between active options travel with the section.
        while stop > start + 1 and (not lines[stop-1].strip() or
                                    lines[stop-1].lstrip().startswith(("#", ";"))):
            stop -= 1
        result.append(Section(path, start, stop, name, lines))
    return result


def norm(path):
    return Path(os.path.abspath(path))


class Tree:
    """Follow active includes and retain each include site for selective edits."""

    def __init__(self, printer, overlay=None, legacy=False):
        self.printer = printer
        self.dest = printer.parent / "eddy" / "eddy.cfg"
        self.overlay = overlay or {}
        self.files = {}
        self.by_name = defaultdict(list)
        self.legacy_support = defaultdict(list)
        self.edges = []
        self.legacy = legacy
        self.visit(printer, set())

    def visit(self, path, stack):
        if path.resolve() in stack:
            raise Problem(f"Circular include at {path}")
        if path in self.files:
            raise Problem(f"Overlapping includes load {path} twice. Keep one active path.")
        data = self.overlay[path] if path in self.overlay else read(path)
        self.files[path] = data
        stack = stack | {path.resolve()}
        for sec in sections(path, data):
            if not sec.key.startswith("include "):
                self.by_name[sec.key].append(sec)
                continue
            spec = sec.name.split(None, 1)[1].strip()
            target = norm(path.parent / spec)
            wild = glob.has_magic(spec)
            if self.legacy and not wild and target.name in WIZARD:
                # Replaced by the template's relative includes. Never edit the
                # contents of a linked repository file.
                if target.exists() and target.parent != self.dest.parent:
                    for item in check_support(target):
                        self.legacy_support[item.key].append(item)
                self.edges.append((sec, target, False))
                continue
            if wild:
                matches = {norm(p) for p in glob.glob(str(target))}
                for candidate in self.overlay:
                    try:
                        if candidate.match(str(target)):
                            matches.add(candidate)
                    except ValueError as exc:
                        raise Problem(f"Unsupported wildcard in {sec.where}") from exc
            else:
                matches = {target}
            for child in sorted(matches):
                if child not in self.overlay and not child.is_file():
                    raise Problem(f"Missing include at {sec.where}. Restore the file or fix the include.")
                self.edges.append((sec, child, wild))
                self.visit(child, stack)

    def one(self, name):
        matches = self.by_name.get(name.lower(), [])
        if len(matches) > 1:
            raise Problem("Multiple active sections:\n  " + "\n  ".join(s.where for s in matches))
        return matches[0] if matches else None

    def probe(self):
        candidates = [s for name, group in self.by_name.items()
                      if name.startswith(("probe_eddy_current ", "probe_eddy_ng "))
                      for s in group]
        if len(candidates) > 1 or (candidates and candidates[0].key.startswith("probe_eddy_ng ")):
            raise Problem("Expected one native Eddy. Review:\n  " +
                          "\n  ".join(s.where for s in candidates))
        return candidates[0] if candidates else None


def check_support(path):
    # A file named like a Wizard component can also contain unrelated macros.
    allowed = support_names(path.name)
    found = sections(path, read(path))
    allowed.update(LEGACY_KEYS[k] for k in list(allowed) if k in LEGACY_KEYS)
    if not found or any(s.key not in allowed for s in found):
        raise Problem(f"Review custom content in {path} before replacing its include.")
    return found


def migrate_calls(path, data, messages):
    """Update literal G-code calls only. Preserve comments, headers and saved settings."""
    lines = data.splitlines(True)
    for sec in sections(path, data):
        indent = None
        for i in range(sec.start + 1, sec.end):
            line = lines[i]
            if not line.strip() or line.lstrip().startswith(("#", ";")):
                continue
            start = 0
            if indent is None or len(line) - len(line.lstrip()) <= indent:
                option = OPTION.match(line)
                indent = None
                if not option or not re.fullmatch(r"(?:\w+_)?gcode", option[2], re.I):
                    continue
                indent = len(option[1])
                start = option.start(3)
            code = re.split(r"[#;]", line[start:], maxsplit=1)[0]
            if not OLD_COMMAND.search(code):
                continue

            def rewrite(match):
                prefix = code[:match.start()]
                old = match[0].upper()
                if not prefix.strip() or CALL_PREFIX.search(prefix):
                    messages.append(f"Update {path}:{i+1} {old} to {RENAMED[old]}")
                    return RENAMED[old]
                messages.append(f"Review possible reference to {old} at {path}:{i+1}")
                return match[0]

            lines[i] = line[:start] + OLD_COMMAND.sub(rewrite, code) + line[start+len(code):]
    return "".join(lines)


def support_names(name):
    folder = Path(__file__).resolve().parents[1] / "printer_data" / "config"
    path = folder / name
    if name == WIZARD[2]:
        path = folder / "templates" / (name + ".template")
    return {s.key for s in sections(path, read(path))}


def marked(text, destination="eddy/eddy.cfg"):
    # Prefix every line, including previously commented options. Restoring
    # exactly one prefix will never activate a previously disabled setting.
    body = "".join("# " + line if line.strip() else "#\n"
                   for line in text.splitlines(True))
    return (f"# >>> {MARKER} to {destination} >>>\n" + body.rstrip("\r\n") +
            f"\n# <<< {MARKER} <<<\n")


def comment_sources(tree, migrated, disabled=()):
    edits = defaultdict(dict)
    reasons = []
    for sec in migrated:
        edits[sec.path][sec.start] = (sec.end, marked(sec.text))
        reasons.append(f"Centralize {sec.where}")
    for sec, destination in disabled:
        edits[sec.path][sec.start] = (sec.end, marked(sec.text, destination))
        reasons.append(f"Comment out {sec.where} (using {destination})")
    for sec, target, wild in tree.edges:
        if not wild and target.name in WIZARD and sec.path != tree.dest:
            edits[sec.path][sec.start] = (sec.end, marked(sec.text))
            reasons.append(f"Replace old Wizard include at {sec.where}")

    def render(path):
        lines = tree.files[path].splitlines(True)
        for start, (end, replacement) in sorted(edits[path].items(), reverse=True):
            lines[start:end] = [replacement]
        return "".join(lines)

    # Edges are in preorder. Walk backwards so an include-only wrapper may
    # also be disabled after its last active child has been migrated.
    for sec, target, wild in reversed(tree.edges):
        if wild or not edits.get(target) or target == tree.dest:
            continue
        remaining = render(target)
        if all(not line.strip() or line.lstrip().startswith(("#", ";"))
               for line in remaining.splitlines()):
            edits[sec.path][sec.start] = (sec.end, marked(sec.text))
            reasons.append(f"Disable fully migrated include at {sec.where}")
    return {path: render(path) for path in edits}, reasons


def template_slots(template):
    """Split only at the bundled headings, never at user comments or G-code."""
    chunks = re.split(r"(?m)(?=^#{20,}\s*$\n^# [^\n]+\n^#{20,}\s*$)", template)
    found = set()
    for chunk in chunks:
        header = re.search(r"(?m)^#?\[([^\]]+)\][ \t]*$", chunk)
        if not header or header[1] not in SLOTS:
            yield None, chunk, ""
            continue
        slot = header[1]
        found.add(slot)
        yield slot, chunk[:header.start()], chunk[header.start():]
    if found != set(SLOTS):
        raise Problem("Unknown template layout. Missing: " + ", ".join(sorted(set(SLOTS)-found)))


def field_order(example):
    return [m[1].lower() for m in re.finditer(r"(?m)^#?([\w.-]+)\s*[:=]", example)]


def render_section(example, sec, additions):
    # G-code and its whitespace are opaque to the installer.
    if sec.key == "homing_override":
        return sec.text
    blocks = sec.blocks
    for key, value in additions.items():
        if key in blocks:
            raise Problem(f"Empty {key} in {sec.where}. Fill it in or comment it out.")
        blocks[key] = f"{key}: {value}\n"
    out = [sec.lines[sec.start].rstrip("\r\n") + "\n", blocks.pop("", "")]
    for key in field_order(example):
        if key in blocks:
            out.append(blocks.pop(key).rstrip("\r\n") + "\n")
        else:
            match = re.search(r"(?m)^#?" + re.escape(key) + r"\s*[:=][^\n]*", example)
            out.append("#" + match[0].lstrip("#") + "\n")
    out.extend(block.rstrip("\r\n") + "\n" for block in blocks.values())
    result = "".join(out)
    # Check interpreted settings as well as the line-oriented edit. In
    # particular, indentation can turn a reordered option into a continuation.
    original = settings(sec.text, sec.where)
    original.update(additions)
    if settings(result, sec.where) != original:
        raise Problem(f"Could not preserve all values in {sec.where}. Review indentation and comments.")
    return result


def settings(data, source):
    parser = configparser.RawConfigParser(inline_comment_prefixes=(";", "#"))
    try:
        parser.read_string("\n".join(line.partition("#")[0] for line in data.splitlines()), source)
    except configparser.Error as exc:
        raise Problem(f"Review syntax in {source}: {exc}") from exc
    if len(parser.sections()) != 1:
        raise Problem(f"Invalid section in {source}")
    return dict(parser.items(parser.sections()[0]))


def render_template(template, chosen, additions, fresh):
    out = []
    for slot, heading, example in template_slots(template):
        out.append(heading)
        if not slot:
            continue
        if slot in chosen:
            section = render_section(example, chosen[slot], additions.get(slot, {}))
        elif slot in fresh:
            section = fresh[slot]
        else:
            section = "".join(line if line.startswith("#") or not line.strip() else "#" + line
                              for line in example.splitlines(True))
        out.append(section.rstrip("\r\n") + "\n\n")
    return "".join(out).rstrip() + "\n"


def add_to_canonical(data, template, chosen, additions, fresh):
    """Repair an installed user file in place. Do not reformat existing sections."""
    for slot, _, example in template_slots(template):
        if not slot:
            continue
        sec = chosen.get(slot)
        if sec:
            # Only import sections still outside the destination.
            new = render_section(example, sec, additions.get(slot, {}))
        elif slot in fresh:
            new = fresh[slot]
        else:
            continue
        if example.startswith("#[") and example.rstrip() in data:
            data = data.replace(example.rstrip(), new.rstrip("\r\n"), 1)
        else:
            if SAVE.search(data):
                raise Problem("Review unexpected SAVE_CONFIG inside eddy/eddy.cfg.")
            data = data.rstrip("\r\n") + "\n\n" + new.rstrip("\r\n") + "\n"
    return data


def choose_sections(tree, probe):
    chosen = {}
    for key in PORTABLE:
        sec = tree.one(key)
        if sec:
            chosen[key] = sec
    if "safe_z_home" in chosen and "homing_override" in chosen:
        raise Problem("Both safe_z_home and homing_override are active. Select one before migration.")
    if "z_tilt" in chosen and "quad_gantry_level" in chosen:
        raise Problem("Review conflicting Z tilt and quad gantry configurations before migration.")
    if not probe:
        return chosen
    chosen["probe_eddy_current eddy"] = probe
    name = probe.name.split(None, 1)[1]
    temp = tree.one("temperature_probe " + name)
    if temp:
        chosen["temperature_probe eddy"] = temp
    mcu = probe.value("i2c_mcu", "mcu")
    owner = tree.one("mcu" if mcu == "mcu" else "mcu " + mcu)
    if not owner:
        raise Problem(f"{probe.where} references missing MCU {mcu}. Check active includes.")
    # Never move the primary board or an ambiguously named toolboard.
    if not re.fullmatch(r"(?:btt_)?eddy(?:_mcu|_usb|_duo)?", mcu, re.I):
        return chosen
    sensors = [s for key, group in tree.by_name.items()
               if key.startswith("temperature_sensor ") for s in group
               if s.value("sensor_mcu").lower() == mcu.lower()
               and s.value("sensor_type") == "temperature_mcu"]
    if len(sensors) > 1:
        return chosen
    known = [owner, probe, temp] + sensors
    ref = re.compile(r"(?:\b" + re.escape(mcu) + r":|^\s*\w*mcu\s*[:=]\s*" +
                     re.escape(mcu) + r"\s*$)", re.I)
    for group in tree.by_name.values():
        for sec in group:
            if sec not in known and any(ref.search(line.split("#")[0])
                                        for line in sec.text.splitlines()[1:]):
                return chosen
    chosen["mcu eddy"] = owner
    if sensors:
        chosen["temperature_sensor eddy"] = sensors[0]
    return chosen


def verify(tree, expected, filename):
    for old in LEGACY_KEYS.values():
        if tree.by_name.get(old):
            raise Problem(f"Obsolete Wizard macro is still active: [{old}].")
    probe = tree.probe()
    if not probe or probe.path != tree.dest:
        raise Problem("Expected exactly one native probe in eddy/eddy.cfg.")
    for name in expected:
        sec = tree.one(name)
        if not sec or sec.path != tree.dest:
            raise Problem(f"Missing migrated [{name}] in eddy/eddy.cfg.")
        settings(sec.text, sec.where)
    save = tree.one("save_variables")
    if not save or save.value("filename") != filename:
        raise Problem("Could not verify the selected [save_variables] filename.")
    if not tree.one("bed_mesh").value("zero_reference_position"):
        raise Problem("Missing zero_reference_position.")
    for file in WIZARD:
        if tree.dest.parent / file not in tree.files:
            raise Problem(f"Missing Wizard support file {file}.")
        for name in support_names(file):
            sec = tree.one(name)
            if not sec or sec.path != tree.dest.parent / file:
                raise Problem(f"Missing Wizard section [{name}] in {file}.")
    for line in tree.files[tree.dest].splitlines():
        if re.search(r"\{\{[A-Z0-9_]+\}\}", line.split("#")[0]):
            raise Problem("Unresolved template value: " + line)
