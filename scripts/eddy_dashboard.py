"""Plan per-dashboard macro settings without changing other dashboard preferences."""
from copy import deepcopy
from uuid import uuid4

from eddy_config import Problem

SETUP = "EDDY_TAP_SETUP"
CLEAR = "EDDY_CLEAR_CALIBRATION"
BUTTONS = {SETUP: "eddy_setup", CLEAR: "_eddy_clear_calibration"}
BUTTON_NAMES = {name.lower() for name in BUTTONS} | set(BUTTONS.values())


def entries(value):
    if not isinstance(value, list) or not all(isinstance(v, dict) and
                                             isinstance(v.get("name"), str) for v in value):
        raise Problem("Unrecognized dashboard macro list. Leave it unchanged.")
    return value


def eddy_group(pairs):
    matches = [(key, item) for key, item in pairs if item["name"].strip().lower() == "eddy"]
    if len(matches) > 1:
        raise Problem("Multiple Eddy groups. Select a group in the dashboard settings.")
    if matches:
        key, item = matches[0]
        if not isinstance(key, str) or not key or key == "0":
            raise Problem("Invalid Eddy group ID.")
        return key, item
    return str(uuid4()), None


def fluidd(macros):
    categories = entries(macros.setdefault("categories", []))
    stored = entries(macros.setdefault("stored", []))
    key, category = eddy_group((c.get("id"), c) for c in categories)
    if category is None:
        categories.append({"id": key, "name": "Eddy"})
    for name, legacy in BUTTONS.items():
        button = next((m for m in stored if m["name"].lower() == name.lower()), None)
        if button is None:
            button = next((m for m in stored if m["name"].lower() == legacy), None)
        if button is None:
            button = {"disabledWhilePrinting": True}
            stored.append(button)
        button.update(name=name, visible=True, categoryId=key)
        stored[:] = [m for m in stored if m is button or m["name"].lower() not in (name.lower(), legacy)]


def mainsail(macros):
    groups = macros.setdefault("macrogroups", {})
    if not isinstance(groups, dict):
        raise Problem("Unrecognized Mainsail macro groups.")
    entries(list(groups.values()))
    key, group = eddy_group(groups.items())
    visibility = dict(showInStandby=True, showInPrinting=False, showInPause=False)
    if group is None:
        group = dict(id=key, name="Eddy", color="primary", macros=[], **visibility)
        groups[key] = group
    hidden = macros.get("hiddenMacros", [])
    if not isinstance(hidden, list) or not all(isinstance(name, str) for name in hidden):
        raise Problem("Unrecognized Mainsail visibility settings.")
    hidden[:] = [name for name in hidden if name.lower() not in BUTTON_NAMES]
    group["showInStandby"] = True
    existing = {}
    for bucket in groups.values():
        items = entries(bucket.get("macros", []))
        kept = []
        for item in items:
            name = item["name"].upper()
            if name.lower() not in BUTTON_NAMES:
                kept.append(item)
            elif bucket is group and name in BUTTONS and name not in existing:
                item.update(name=name, **visibility)
                existing[name] = item
                kept.append(item)
        items[:] = kept
    items = group.setdefault("macros", [])
    for name in BUTTONS:
        if name not in existing:
            pos = max((int(m.get("pos", 0)) for m in items), default=0) + 1
            color = "error" if name == CLEAR else "group"
            items.append(dict(name=name, pos=pos, color=color, **visibility))


def dashboard_changes(ui, previous):
    macros = deepcopy(previous)
    if not isinstance(macros, dict):
        raise Problem("Unrecognized dashboard settings.")
    if ui == "fluidd":
        fluidd(macros)
    elif ui == "mainsail":
        mainsail(macros)
    else:
        raise Problem("Unknown dashboard.")
    return macros
