"""Interactive hardware and geometry questions. Never move the printer or edit files."""
from __future__ import annotations

import math
import re

from eddy_config import Problem, sections, read, template_slots

PROBE = "probe_eddy_current eddy"


def number(raw):
    try:
        value = float(raw)
        if math.isfinite(value):
            return value
    except ValueError:
        pass
    raise Problem(f"Expected a number, got {raw!r}.")


def pair(raw):
    items = raw.split(",")
    if len(items) != 2:
        raise Problem(f"Expected X, Y, got {raw!r}.")
    return tuple(map(number, items))


def ask(label, default="", check=None):
    while True:
        value = input(label + (f" [{default}]" if default else "") + ": ").strip() or default
        if value.casefold() == "cancel":
            raise KeyboardInterrupt()
        if value and not any(c in value for c in "#;[]\r\n"):
            try:
                if check is None or check(value):
                    return value
            except Problem as exc:
                print(exc)
                continue
        print("Check the value and try again, or type cancel.")


def yes(label):
    return ask(label + " (y/n)", "n", lambda v: v.lower() in ("y", "n")).lower() == "y"


def numeric(label, default="", check=lambda x: True):
    return ask(label, default, lambda v: check(number(v)))


def xy(label, limits=None):
    while True:
        values = [numeric(f"{label} {a} (mm)") for a in "XY"]
        if limits is None or all(lo <= number(v) <= hi for v, (lo, hi) in zip(values, limits)):
            return ", ".join(values)
        print("Outside the displayed travel range. Re-enter this point.")


def limits_for(tree):
    printer = tree.one("printer")
    if not printer or printer.value("kinematics") not in ("cartesian", "corexy", "corexz"):
        return None
    limits = []
    for axis in "xy":
        stepper = tree.one("stepper_" + axis)
        if not stepper or not stepper.value("position_max"):
            return None
        bounds = number(stepper.value("position_min", "0")), number(stepper.value("position_max"))
        if bounds[0] >= bounds[1]:
            raise Problem(f"Invalid travel limits in {stepper.where}")
        limits.append(bounds)
    return limits


def travel_context(limits, offsets):
    print(f"Probe offsets (mm): X={offsets[0]:g}, Y={offsets[1]:g}")
    if not limits:
        print("No rectangular travel limits detected. Check reach and clearances manually.")
        return None
    ranges = []
    for axis, (lo, hi), offset in zip("XY", limits, offsets):
        print(f"Nozzle {axis}: {lo:g} to {hi:g} mm. Probe {axis}: {lo+offset:g} to {hi+offset:g} mm.")
        ranges.append((lo + offset, hi + offset))
    print("Mesh points use probe coordinates. Nozzle = probe minus offset.")
    print("Allow for bed edges and clips. Negative nozzle coordinates within travel are valid.")
    return ranges


def mesh_bounds(ranges):
    while True:
        low = xy("Mesh minimum", ranges)
        high = xy("Mesh maximum", ranges)
        if all(a < b for a, b in zip(pair(low), pair(high))):
            return low, high
        print("Each minimum must be below its maximum. Re-enter the mesh.")


def check_mesh(low, high, ranges, overshoot=None):
    (x, y), (xx, yy) = pair(low), pair(high)
    if x >= xx or y >= yy:
        raise Problem("Mesh minimum must be below maximum on both axes.")
    extra = 0 if overshoot is None else number(overshoot)
    if overshoot is not None and extra < 1:
        raise Problem("Omit scan_overshoot to disable it or use at least 1 mm.")
    if not ranges:
        return None
    (xmin, xmax), (ymin, ymax) = ranges
    clearance = min(x - xmin, xmax - xx)
    if clearance < -1e-8 or y < ymin - 1e-8 or yy > ymax + 1e-8:
        raise Problem("Mesh bounds exceed probe reach. Check offsets and active axis limits.")
    if extra > clearance + 1e-8:
        raise Problem(f"scan_overshoot exceeds the available X clearance of {clearance:g} mm.")
    return clearance


def activate(example, values=None, omit=()):
    result = []
    for line in example.splitlines():
        line = line[1:] if line.startswith("#") else line
        if line.partition(":")[0] in omit:
            line = "#" + line
        for key, value in (values or {}).items():
            line = line.replace("{{" + key + "}}", value)
        result.append(line)
    return "\n".join(result) + "\n"


def coil(tree, inactive):
    names = [("mcu" if key == "mcu" else group[0].name.split(None, 1)[1])
             for key, group in tree.by_name.items() if key == "mcu" or key.startswith("mcu ")]
    if not names:
        raise Problem("Eddy Coil needs an existing active MCU.")
    candidates = []
    for path in inactive:
        for sec in sections(path, read(path)):
            if not sec.key.startswith("probe_eddy_current "):
                continue
            mcu = sec.value("i2c_mcu")
            bus = sec.value("i2c_bus")
            scl, sda = sec.value("i2c_software_scl_pin"), sec.value("i2c_software_sda_pin")
            if mcu in names and ((bus and not scl and not sda) or (not bus and scl and sda)):
                candidates.append(sec)
    if len(candidates) == 1:
        sec = candidates[0]
        keys = ("i2c_mcu", "i2c_bus", "i2c_software_scl_pin", "i2c_software_sda_pin", "i2c_speed")
        settings = "".join(f"{k}: {sec.value(k)}\n" for k in keys if sec.value(k))
        print(f"Previous I2C settings in {sec.where}\n{settings}")
        if yes("Reuse these I2C settings?"):
            return settings, sec
    print("Active MCUs: " + ", ".join(names))
    mcu = ask("Existing I2C MCU name", check=lambda v: v in names)
    data = f"i2c_mcu: {mcu}\n"
    if ask("1) Hardware I2C bus  2) Software I2C pins", "1", lambda v: v in ("1", "2")) == "1":
        return data + "i2c_bus: " + ask("I2C bus") + "\n", None
    return (data + "i2c_software_scl_pin: " + ask("SCL pin") +
            "\ni2c_software_sda_pin: " + ask("SDA pin") + "\n"), None


def hardware(tree, examples, inactive, fresh):
    mode = ask("Eddy connection: 1) USB  2) CAN  3) Coil on existing MCU",
               "1", lambda v: v in ("1", "2", "3"))
    if mode == "3":
        settings, previous = coil(tree, inactive)
        return settings, previous
    if tree.one("mcu eddy") or tree.one("temperature_sensor eddy"):
        raise Problem("Existing Eddy MCU or temperature sensor detected. Review before adding a board.")
    mcu = examples["mcu eddy"]
    if mode == "1":
        mcu = mcu.replace("{{EDDY_SERIAL}}", ask("USB serial path"))
    else:
        uuid = ask("Eddy CAN UUID", check=lambda v: re.fullmatch(r"[0-9a-fA-F]{12,32}", v))
        mcu = mcu.replace("\nserial:", "\n#serial:").replace("\nrestart_method:", "\n#restart_method:")
        mcu = mcu.replace("#canbus_uuid: {{EDDY_CANBUS_UUID}}", "canbus_uuid: " + uuid)
    fresh["mcu eddy"] = mcu
    fresh["temperature_sensor eddy"] = examples["temperature_sensor eddy"]
    return "", None


def optional_sections(tree, chosen, fresh, examples, limits, machine):
    if "homing_override" not in chosen and "safe_z_home" not in chosen:
        method = ask("Homing: 1) Keep current behavior  2) Safe Z home  3) Template override",
                     "1", lambda v: v in ("1", "2", "3"))
        if method != "1":
            slot = "safe_z_home" if method == "2" else "homing_override"
            if method == "3":
                print("Review this override carefully. It sets a temporary Z position before homing.")
            location = xy("Homing nozzle location", limits).split(", ")
            fresh[slot] = activate(examples[slot], dict(zip(("BED_CENTER_X", "BED_CENTER_Y"), location)))
            print(fresh[slot])
    motors = [s for s in tree.by_name if re.fullmatch(r"stepper_z\d*", s)]
    if len(motors) >= 2 and not ({"z_tilt", "quad_gantry_level"} & chosen.keys()):
        print(f"Detected {len(motors)} Z stepper sections. Confirm the motors have independent drivers.")
        choices = ["Skip", "Z tilt"]
        if len(motors) == 4 and machine != "bed_slinger":
            choices.append("Quad gantry (four independent motors on a moving gantry only)")
        choice = ask("  ".join(f"{i}) {label}" for i, label in enumerate(choices)), "0",
                     lambda v: v in map(str, range(len(choices))))
        if choice != "0" and yes("Confirm independent Z drivers and the selected leveling method?"):
            qgl = choice == "2"
            slot = "quad_gantry_level" if qgl else "z_tilt"
            print("Enter positions in Z, Z1, Z2, Z3 order as applicable.")
            geometry = "gantry_corners" if qgl else "z_positions"
            data = f"[{slot}]\n{geometry}:\n"
            for i in range(2 if qgl else len(motors)):
                label = ("Gantry corner Z" + ("2" if i else "")) if qgl else f"Z motor {i+1} pivot"
                data += "    " + xy(label) + "\n"
            data += "points:\n"
            for i in range(len(motors)):
                data += "    " + xy(f"Nozzle point {i+1} with probe above bed", limits) + "\n"
            fresh[slot] = data + activate(examples[slot][examples[slot].index("#speed:"):])
    for slot in ("bed_screws", "screws_tilt_adjust"):
        if slot in chosen or not yes(f"Configure [{slot}]?"):
            continue
        count = int(ask("Number of screws", "4", lambda v: v.isdigit() and 3 <= int(v) <= 32))
        data = f"[{slot}]\n"
        for i in range(1, count + 1):
            if slot == "bed_screws":
                point = xy(f"Nozzle above screw {i}", limits)
            else:
                point = xy(f"Nozzle position with probe above screw {i}", limits)
            data += f"screw{i}: {point}\n"
        data += "#speed: 200\n#horizontal_move_z: 5\n"
        if slot == "screws_tilt_adjust":
            thread = ask("Screw thread, e.g. CW-M4", check=lambda v: re.fullmatch(r"CC?W-M[345]", v))
            data += "screw_thread: " + thread + "\n"
        fresh[slot] = data


def collect(tree, template, chosen, inactive, guided, machine):
    """Return missing settings by slot, plus complete new sections."""
    examples = {s: e for s, _, e in template_slots(template) if s}
    fresh, additions = {}, {}
    probe = chosen.get(PROBE)
    mesh = chosen.get("bed_mesh")
    limits = limits_for(tree)
    settings, previous = "", None
    if not probe:
        if not guided:
            raise Problem("Fresh hardware setup requires interactive Install / Repair.")
        if tree.one("temperature_probe eddy"):
            raise Problem("Review the existing [temperature_probe eddy] before creating a new probe.")
        settings, previous = hardware(tree, examples, inactive, fresh)
    offsets = []
    for axis in "xy":
        key = axis + "_offset"
        value = probe.value(key) if probe else ""
        if probe and key in probe.blocks and not value:
            raise Problem(f"Empty {key} in {probe.where}. Fill it in or comment it out.")
        if not value:
            if not guided:
                raise Problem(f"Run interactive Install / Repair to supply {key}.")
            value = numeric(f"Eddy {axis.upper()} offset from nozzle (mm)",
                            previous.value(key) if previous else "")
            if probe:
                additions.setdefault(PROBE, {})[key] = value
        offsets.append(value)
    if not probe:
        section = examples[PROBE].replace("{{X_OFFSET}}", offsets[0]).replace("{{Y_OFFSET}}", offsets[1])
        if settings:
            section = section.split("i2c_mcu:")[0] + settings
        fresh[PROBE] = section
    elif not probe.value("descend_z") and not probe.value("z_offset"):
        if not guided:
            raise Problem("Missing descend_z. Run interactive Install / Repair.")
        additions.setdefault(PROBE, {})["descend_z"] = numeric("Eddy descend_z", "0.5", lambda x: x > 0)
    offsets = tuple(map(number, offsets))
    ranges = travel_context(limits, offsets)
    if mesh and mesh.value("mesh_radius"):
        print("Keeping the round mesh. Verify radial reach and overshoot manually.")
    else:
        if mesh and any(k in mesh.blocks and not mesh.value(k)
                        for k in ("mesh_min", "mesh_max", "zero_reference_position")):
            raise Problem(f"Empty coordinates in {mesh.where}. Fill them in or comment them out.")
        low, high = (mesh.value(k) if mesh else "" for k in ("mesh_min", "mesh_max"))
        if not (low and high):
            if not guided:
                raise Problem("Mesh bounds are missing. Use interactive Install / Repair.")
            if not ranges:
                raise Problem("Cannot generate a rectangular mesh without known X/Y limits. Configure [bed_mesh] first.")
            if low or high:
                print(f"Partial mesh: min {low}, max {high}")
                if not low:
                    low = xy("Mesh minimum", ranges)
                    additions.setdefault("bed_mesh", {})["mesh_min"] = low
                if not high:
                    high = xy("Mesh maximum", ranges)
                    additions.setdefault("bed_mesh", {})["mesh_max"] = high
            else:
                low, high = mesh_bounds(ranges)
                if mesh:
                    additions.setdefault("bed_mesh", {}).update(mesh_min=low, mesh_max=high)
        extra = mesh.value("scan_overshoot", None) if mesh else None
        clearance = check_mesh(low, high, ranges, extra)
        print(f"Mesh (probe coordinates): {low} to {high}.")
        if clearance is not None:
            print(f"X travel remaining on the tighter side: {clearance:g} mm.")
        if not mesh and clearance >= 1 and yes("Enable overshoot for rapid scanning?"):
            extra = numeric("Overshoot in mm", check=lambda v: 1 <= v <= clearance)
    ref = mesh.value("zero_reference_position") if mesh else ""
    if not ref and not guided:
        raise Problem("Missing zero_reference_position. Run interactive Install / Repair.")
    if not ref:
        print("Enter the nozzle coordinates at the physical center of the bed.")
        print("Use these coordinates directly for zero_reference_position. Do not add probe offsets.")
    while True:
        location = ref or xy("Bed center, nozzle", limits)
        point = pair(location)
        if not limits or all(lo <= p <= hi and a <= p <= b
                             for p, (lo, hi), (a, b) in zip(point, limits, ranges)):
            break
        if ref:
            raise Problem(f"Existing zero_reference_position {ref} is outside nozzle or probe travel.")
        print("Both the nozzle and probe must be able to reach the reference.")
    print("Zero reference:", location)
    if mesh and not ref:
        additions.setdefault("bed_mesh", {})["zero_reference_position"] = location
    center = dict(zip(("BED_CENTER_X", "BED_CENTER_Y"), map(str.strip, location.split(","))))
    if not mesh:
        coords = dict(center)
        for key, value in (("MIN", low), ("MAX", high)):
            for axis, val in zip("XY", value.split(",")):
                coords[f"MESH_{key}_{axis}"] = val.strip()
        section = activate(examples["bed_mesh"], coords, () if extra else ("scan_overshoot",))
        if extra:
            section = re.sub(r"(?m)^scan_overshoot:.*$", "scan_overshoot: " + extra, section)
        fresh["bed_mesh"] = section
    if "mcu eddy" in fresh and yes("Configure the Eddy temperature probe on eddy:gpio26?"):
        temps = dict(center)
        for key, label, default in (("CALIBRATION_BED_TEMP", "Calibration bed temperature", "95"),
                                    ("CALIBRATION_EXTRUDER_TEMP", "Calibration extruder temperature", "150"),
                                    ("MAX_VALIDATION_TEMP", "Maximum validation temperature", "100")):
            temps[key] = numeric(label, default)
        fresh["temperature_probe eddy"] = activate(examples["temperature_probe eddy"], temps)
    if guided and (not probe or probe.path != tree.dest or not mesh):
        optional_sections(tree, chosen, fresh, examples, limits, machine)
    return additions, fresh
