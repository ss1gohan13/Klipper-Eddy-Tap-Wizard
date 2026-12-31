"""Plan per-dashboard macro settings without changing other dashboard preferences."""
from copy import deepcopy
from uuid import uuid4

from eddy_config import Problem

SETUP = "EDDY_TAP_SETUP"
SETUP_NAMES = ("eddy_setup", SETUP.lower())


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
    setup = next((m for m in stored if m["name"].lower() == SETUP.lower()), None)
    if setup is None:
        setup = next((m for m in stored if m["name"].lower() == "eddy_setup"), None)
    if setup is None:
        setup = {"disabledWhilePrinting": True}
        stored.append(setup)
    setup.update(name=SETUP, visible=True, categoryId=key)
    stored[:] = [m for m in stored if m is setup or m["name"].lower() not in SETUP_NAMES]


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
    hidden[:] = [name for name in hidden if name.lower() not in SETUP_NAMES]
    for bucket in groups.values():
        items = entries(bucket.get("macros", []))
        items[:] = [m for m in items if m["name"].lower() not in SETUP_NAMES or
                    (bucket is group and m["name"] == SETUP)]
    items = group.setdefault("macros", [])
    if not any(m["name"] == SETUP for m in items):
        pos = max((int(m.get("pos", 0)) for m in items), default=0) + 1
        items.append(dict(name=SETUP, pos=pos, color="group", **visibility))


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
