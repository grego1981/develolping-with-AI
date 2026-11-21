#!/usr/bin/env python3
"""
ha_fix_names.py - bulk-fix entity naming after the Home Assistant 2026.11 naming change.

Problem
-------
Before 2026.11 you could leave a device with its default name (e.g. "shellydimmer2-48E7297D3A60")
and just rename its entity ("Living Room Lights"). From 2026.11 HA shows device name + entity name,
so dashboards now say "shellydimmer2-48E7297D3A60 Living Room Lights".

What this script does (per device)
----------------------------------
If a device has exactly ONE user-renamed "primary" entity (light, switch, cover, climate, ...):
  1. Renames the DEVICE to that entity's name             (config/device_registry/update name_by_user)
  2. Turns that entity into the "Main entity of the device"
     (same as the UI toggle: entity name -> "" / null)     (config/entity_registry/update name)
  3. If the entity had its own area, moves it to the device
     (a main entity must use the device's area)            (area_id)
  4. Other renamed entities on that device whose name now starts with the new device
     name get the duplicated prefix stripped ("Living Room Lights Power" -> "Power").

Entity IDs are NOT touched, so automations/scripts/dashboards keep working.

Devices it cannot decide on (review file)
-----------------------------------------
Devices with several renamed entities (temperature + humidity sensors, power strips,
3-phase meters, ...) have no single entity to name the device after. They are written to
output/ha_names_review_<timestamp>.csv with a proposal per device. Edit that file, then:

    python3 ha_fix_names.py --review output/ha_names_review_<timestamp>.csv           # dry run
    python3 ha_fix_names.py --review output/ha_names_review_<timestamp>.csv --apply

Columns you edit:
  new_device_name   new name for the device (blank = leave the device name alone)
  new_entity_name   new name for the entity (blank = leave it alone)
                    <main>    = make it the main entity (shown as the device name only)
                    <default> = reset to the integration's own name
HA shows "<device name> <entity name>", so device "Kitchen" + entity "Temperature"
reads "Kitchen Temperature". Delete the rows of any device you do not want touched.

Safety
------
* Default is a DRY RUN: it only prints the plan (and writes a CSV).
* --apply makes the changes and first writes a JSON backup of every value it changes.
* --rollback BACKUP.json restores exactly those values.

Setup
-----
  pip install -r requirements.txt
  HA_URL and HA_TOKEN come from .env (see .env.example and ha_common.py).
  The token must belong to an admin user.

Examples
--------
  python3 ha_fix_names.py                     # dry run, all integrations
  python3 ha_fix_names.py --platform shelly   # dry run, only Shelly
  python3 ha_fix_names.py --platform shelly --apply
  python3 ha_fix_names.py --review output/ha_names_review_20261114-103000.csv --apply
  python3 ha_fix_names.py --rollback output/ha_names_backup_20261114-103000.json
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import time
from dataclasses import dataclass, field
from typing import Any

from ha_common import HA, Settings, add_connection_args, load_settings

# Domains that typically represent "what the device is" (the thing you'd name it after).
PRIMARY_DOMAINS = {
    "light", "switch", "cover", "climate", "fan", "lock", "valve", "media_player",
    "humidifier", "water_heater", "vacuum", "alarm_control_panel", "siren",
    "lawn_mower", "camera",
}


# ----------------------------------------------------------------------------- helpers
def strip_prefix(name: str | None, prefix: str | None) -> str | None:
    """Port of HA core's _async_strip_prefix_from_entity_name (2026.11).

    Returns the name without the prefix, "" if nothing is left, or None if the prefix
    does not meaningfully match (must be followed by a separator).
    """
    if not name or not prefix:
        return None
    prefix_lower = prefix.casefold()
    prefix_len = len(prefix_lower)
    candidate = name[:prefix_len]
    true_len = len(candidate)
    candidate = candidate.casefold()
    if not candidate.startswith(prefix_lower):
        return None
    diff = len(candidate) - prefix_len
    while diff > 0:
        true_len -= 1
        diff -= len(name[true_len].casefold())
    if diff < 0:
        return None
    new = name[true_len:].lstrip(" -:")
    if not new:
        return ""
    if len(new) == len(name) - true_len:  # no separator
        return None
    first = new.partition(" ")[0]
    return new if not first.islower() else new[0].upper() + new[1:]


def domain_of(entity_id: str) -> str:
    return entity_id.split(".", 1)[0]


@dataclass
class Action:
    device_id: str
    device_label: str
    platform: str
    new_device_name: str | None = None
    device_area: str | None = None  # set device area_id to this (if not None)
    entity_updates: list[dict[str, Any]] = field(default_factory=list)  # ws payloads
    main_entity_id: str | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class Skip:
    device_label: str
    platform: str
    reason: str
    dev: dict = field(default_factory=dict)
    named: list[dict] = field(default_factory=list)  # the device's user-renamed entities


def device_label(dev: dict) -> str:
    name = dev.get("name_by_user") or dev.get("name") or ""
    return f"{name} ({dev.get('manufacturer') or ''} {dev.get('model') or ''})".strip()


def make_main(act: Action, dev: dict, ent: dict, move_device_area: bool) -> str | None:
    """Add the update that turns `ent` into the device's main entity.

    Returns an error text if the entity's own area conflicts with the device's area.
    """
    upd: dict[str, Any] = {
        "entity_id": ent["entity_id"],
        # Same as the frontend toggle: "" if the integration provides a name, else null
        "name": "" if ent.get("original_name") else None,
    }
    # A main entity cannot have its own area
    if ent.get("area_id"):
        if dev.get("area_id") in (None, ent["area_id"]):
            if dev.get("area_id") is None:
                act.device_area = ent["area_id"]
        elif move_device_area:
            act.device_area = ent["area_id"]
            act.notes.append(
                f"device area {dev['area_id']} -> {ent['area_id']} (other entities follow the device)")
        else:
            return (f"entity area '{ent['area_id']}' differs from device area '{dev['area_id']}' "
                    "(use --move-device-area to move the device)")
        upd["area_id"] = None
    act.entity_updates.append(upd)
    act.main_entity_id = ent["entity_id"]
    return None


# ----------------------------------------------------------------------------- planning
def build_plan(
    devices: list[dict],
    entities: list[dict],
    *,
    platforms: set[str] | None,
    include_renamed_devices: bool,
    any_domain: bool,
    move_device_area: bool,
) -> tuple[list[Action], list[Skip]]:
    by_device: dict[str, list[dict]] = {}
    for e in entities:
        if e.get("device_id"):
            by_device.setdefault(e["device_id"], []).append(e)

    actions: list[Action] = []
    skips: list[Skip] = []

    for dev in devices:
        if dev.get("entry_type") == "service" or dev.get("disabled_by"):
            continue
        ents = [
            e for e in by_device.get(dev["id"], [])
            if not e.get("disabled_by") and e.get("entity_category") is None
        ]
        if not ents:
            continue
        platform = ents[0].get("platform", "?")
        if platforms and not ({e.get("platform") for e in ents} & platforms):
            continue

        cur_dev_name = dev.get("name_by_user") or dev.get("name") or ""
        label = device_label(dev)

        named = [e for e in ents if e.get("name")]  # user-set, non-empty name
        if not named:
            continue  # nothing renamed by the user -> nothing to fix
        candidates = named if any_domain else [e for e in named if domain_of(e["entity_id"]) in PRIMARY_DOMAINS]

        if dev.get("name_by_user") and not include_renamed_devices:
            # Device already renamed by you; only report if it actually looks doubled
            if any(e["name"] != cur_dev_name for e in candidates):
                skips.append(Skip(label, platform,
                    "device already renamed by you (use --include-renamed-devices to process)",
                    dev, named))
            continue
        if len(candidates) == 0:
            skips.append(Skip(label, platform,
                "renamed entities are not a primary type: "
                + ", ".join(f"{e['entity_id']}='{e['name']}'" for e in named)
                + " (use --any-domain if one of them should name the device)", dev, named))
            continue
        if len(candidates) > 1:
            skips.append(Skip(label, platform,
                "several renamed entities, no single one to name the device after: "
                + ", ".join(f"{e['entity_id']}='{e['name']}'" for e in candidates), dev, named))
            continue

        main = candidates[0]
        new_name = main["name"].strip()
        act = Action(dev["id"], label, platform)
        if new_name != cur_dev_name:
            act.new_device_name = new_name

        if (err := make_main(act, dev, main, move_device_area)) is not None:
            skips.append(Skip(label, platform, err, dev, named))
            continue

        # Other renamed entities that would now read "<New device name> <New device name> Power"
        for e in named:
            if e is main:
                continue
            stripped = strip_prefix(e["name"], new_name)
            if stripped is None:
                act.notes.append(f"kept {e['entity_id']}='{e['name']}' (will show as '{new_name} {e['name']}')")
                continue
            if stripped == "":
                act.notes.append(f"kept {e['entity_id']}='{e['name']}' (same as device name - fix by hand)")
                continue
            upd: dict[str, Any] = {"entity_id": e["entity_id"]}
            # If what remains equals the integration's own name, reset to default instead
            upd["name"] = None if stripped == e.get("original_name") else stripped
            act.entity_updates.append(upd)

        actions.append(act)
    return actions, skips


# ----------------------------------------------------------------------------- review file
MAIN, DEFAULT = "<main>", "<default>"
REVIEW_COLS = ["device_id", "platform", "device_name", "new_device_name",
               "entity_id", "entity_name", "new_entity_name", "reason"]


def common_word_prefix(names: list[str]) -> str:
    """Longest run of leading words shared by all names (case-insensitive)."""
    split = [n.split() for n in names]
    prefix: list[str] = []
    for words in zip(*split):
        if len({w.casefold() for w in words}) != 1:
            break
        prefix.append(words[0])
    return " ".join(prefix)


def propose(named: list[dict]) -> tuple[str, dict[str, str]]:
    """Suggest a device name and entity names for a device the automatic pass skipped.

    Returns (new_device_name, {entity_id: new_entity_name}); blanks mean "no suggestion".
    """
    # 1. All names share a prefix: "Kitchen Humidity" + "Kitchen Temperature" -> "Kitchen"
    if len(named) > 1:
        prefix = common_word_prefix([e["name"] for e in named])
        rest = {e["entity_id"]: strip_prefix(e["name"], prefix) for e in named} if prefix else {}
        if prefix and all(rest.values()):
            return prefix, rest  # type: ignore[return-value]
    # 2. Exactly one controllable entity (or one entity at all): it names the device
    primary = [e for e in named if domain_of(e["entity_id"]) in PRIMARY_DOMAINS]
    pick = primary[0] if len(primary) == 1 else named[0] if len(named) == 1 else None
    if pick is not None:
        name = pick["name"].strip()
        out = {pick["entity_id"]: MAIN}
        for e in named:
            if e is not pick:
                out[e["entity_id"]] = strip_prefix(e["name"], name) or ""
        return name, out
    # 3. No idea - leave blank for the human
    return "", {}


def write_review(path, skips: list[Skip]) -> None:
    # utf-8-sig so Excel reads Greek names correctly
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(REVIEW_COLS)
        for s in skips:
            dev_name, ent_names = propose(s.named)
            cur = s.dev.get("name_by_user") or s.dev.get("name") or ""
            for i, e in enumerate(s.named):
                w.writerow([s.dev["id"], s.platform, cur, dev_name, e["entity_id"], e["name"],
                            ent_names.get(e["entity_id"], ""), s.reason.split(":")[0] if i == 0 else ""])


def load_review(path: str, devs_by_id: dict[str, dict], ents_by_id: dict[str, dict],
                move_device_area: bool) -> tuple[list[Action], list[str]]:
    """Turn an edited review file into actions. Returns (actions, problems)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        head = f.readline()
        f.seek(0)
        # Excel in a Greek/European locale saves with ';'
        rows = list(csv.DictReader(f, delimiter=";" if head.count(";") > head.count(",") else ","))
    missing = {"device_id", "new_device_name", "entity_id", "new_entity_name"} - set(rows[0].keys() if rows else [])
    if missing:
        sys.exit(f"{path}: missing column(s) {', '.join(sorted(missing))}")

    per_device: dict[str, list[dict]] = {}
    for r in rows:
        if (r.get("device_id") or "").strip():
            per_device.setdefault(r["device_id"].strip(), []).append(r)

    actions: list[Action] = []
    problems: list[str] = []
    for dev_id, drows in per_device.items():
        dev = devs_by_id.get(dev_id)
        if dev is None:
            problems.append(f"device {dev_id} no longer exists - ignored")
            continue
        label = device_label(dev)
        new_names = {(r.get("new_device_name") or "").strip() for r in drows} - {""}
        if len(new_names) > 1:
            problems.append(f"{label}: different new_device_name values {sorted(new_names)} - ignored")
            continue
        cur_dev_name = dev.get("name_by_user") or dev.get("name") or ""
        act = Action(dev_id, label, drows[0].get("platform") or "?")
        new_dev_name = next(iter(new_names), "")
        if new_dev_name and new_dev_name != cur_dev_name:
            act.new_device_name = new_dev_name

        mains = [r for r in drows if (r.get("new_entity_name") or "").strip().lower() == MAIN]
        if len(mains) > 1:
            problems.append(f"{label}: more than one {MAIN} entity - ignored")
            continue
        bad = False
        for r in sorted(drows, key=lambda r: r not in mains):  # main first
            ent_id = (r.get("entity_id") or "").strip()
            want = (r.get("new_entity_name") or "").strip()
            if not want:
                continue
            ent = ents_by_id.get(ent_id)
            if ent is None or ent.get("device_id") != dev_id:
                problems.append(f"{label}: {ent_id} not found on this device - row ignored")
                continue
            if want.lower() == MAIN:
                own = ent["name"] if ent.get("name") is not None else ent.get("original_name")
                if not own:
                    continue  # already the main entity
                if (err := make_main(act, dev, ent, move_device_area)) is not None:
                    problems.append(f"{label}: {err} - ignored")
                    bad = True
                    break
                continue
            name = None if want.lower() == DEFAULT or want == ent.get("original_name") else want
            if name != ent.get("name"):
                act.entity_updates.append({"entity_id": ent_id, "name": name})
        if bad:
            continue
        if act.new_device_name or act.entity_updates:
            actions.append(act)
    return actions, problems


# ----------------------------------------------------------------------------- output
def print_plan(actions: list[Action], skips: list[Skip], ents_by_id: dict[str, dict]) -> None:
    print(f"\n=== PLANNED CHANGES: {len(actions)} device(s) ===")
    for a in actions:
        print(f"\n* {a.device_label}  [{a.platform}]")
        if a.new_device_name:
            print(f"    device name  -> '{a.new_device_name}'")
        if a.device_area:
            print(f"    device area  -> {a.device_area}")
        for u in a.entity_updates:
            old = ents_by_id[u["entity_id"]].get("name")
            if u["entity_id"] == a.main_entity_id:
                what = "MAIN ENTITY (shown as device name)"
            elif u["name"] is None:
                what = "reset to integration default"
            else:
                what = f"'{u['name']}'"
            print(f"    {u['entity_id']}: '{old}' -> {what}" + ("  (area -> device's)" if "area_id" in u else ""))
        for n in a.notes:
            print(f"    note: {n}")
    if skips:
        print(f"\n=== NOT DECIDED AUTOMATICALLY: {len(skips)} device(s) (see review file) ===")
        for s in skips:
            print(f"- {s.device_label} [{s.platform}]: {s.reason}")


def write_csv(path, actions: list[Action], skips: list[Skip], ents_by_id: dict[str, dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["status", "platform", "device", "new_device_name", "device_area",
                    "entity_id", "old_entity_name", "new_entity_name", "notes"])
        for a in actions:
            for u in a.entity_updates:
                w.writerow(["change", a.platform, a.device_label, a.new_device_name or "",
                            a.device_area or "", u["entity_id"],
                            ents_by_id[u["entity_id"]].get("name") or "",
                            MAIN if u["entity_id"] == a.main_entity_id else (u["name"] or DEFAULT),
                            " | ".join(a.notes)])
        for s in skips:
            w.writerow(["skipped", s.platform, s.device_label, "", "", "", "", "", s.reason])


# ----------------------------------------------------------------------------- main flows
async def run(args, settings: Settings) -> None:
    out = settings.output_dir
    async with HA(settings) as ha:
        if args.rollback:
            await rollback(ha, args.rollback)
            return

        devices = await ha.call("config/device_registry/list")
        entities = await ha.call("config/entity_registry/list")
        devs_by_id = {d["id"]: d for d in devices}
        ents_by_id = {e["entity_id"]: e for e in entities}
        print(f"Loaded {len(devices)} devices, {len(entities)} entities")

        stamp = time.strftime("%Y%m%d-%H%M%S")
        if args.review:
            actions, problems = load_review(args.review, devs_by_id, ents_by_id, args.move_device_area)
            print_plan(actions, [], ents_by_id)
            if problems:
                print(f"\n=== PROBLEMS IN {args.review} ===")
                for pr in problems:
                    print(f"- {pr}")
        else:
            actions, skips = build_plan(
                devices, entities,
                platforms=set(args.platform) if args.platform else None,
                include_renamed_devices=args.include_renamed_devices,
                any_domain=args.any_domain,
                move_device_area=args.move_device_area,
            )
            print_plan(actions, skips, ents_by_id)
            csv_path = out / f"ha_names_plan_{stamp}.csv"
            write_csv(csv_path, actions, skips, ents_by_id)
            print(f"\nPlan written to {csv_path}")
            if skips:
                rpath = out / f"ha_names_review_{stamp}.csv"
                write_review(rpath, skips)
                print(f"Review file for the undecided devices: {rpath}\n"
                      f"  edit it, then run:  --review {rpath}")

        if not args.apply:
            print("\nDRY RUN - nothing changed. Re-run with --apply to make these changes.")
            return
        if not actions:
            print("Nothing to apply.")
            return
        if not args.yes:
            if input(f"\nApply changes to {len(actions)} device(s)? [y/N] ").strip().lower() != "y":
                print("Aborted.")
                return

        # Backup of every value we touch
        backup = {"devices": {}, "entities": {}}
        for a in actions:
            d = devs_by_id[a.device_id]
            backup["devices"][a.device_id] = {"name_by_user": d.get("name_by_user"), "area_id": d.get("area_id")}
            for u in a.entity_updates:
                e = ents_by_id[u["entity_id"]]
                backup["entities"][u["entity_id"]] = {"name": e.get("name"), "area_id": e.get("area_id")}
        bpath = out / f"ha_names_backup_{stamp}.json"
        with open(bpath, "w", encoding="utf-8") as f:
            json.dump(backup, f, indent=2, ensure_ascii=False)
        print(f"Backup written to {bpath}  (undo: --rollback {bpath})")

        ok = fail = 0
        for a in actions:
            try:
                dev_upd: dict[str, Any] = {}
                if a.new_device_name:
                    dev_upd["name_by_user"] = a.new_device_name
                if a.device_area:
                    dev_upd["area_id"] = a.device_area
                if dev_upd:
                    await ha.call("config/device_registry/update", device_id=a.device_id, **dev_upd)
                for u in a.entity_updates:
                    await ha.call("config/entity_registry/update", **u)
                ok += 1
                print(f"  OK   {a.new_device_name or a.device_label}")
            except Exception as err:  # keep going, report at end
                fail += 1
                print(f"  FAIL {a.device_label}: {err}")
        print(f"\nDone: {ok} OK, {fail} failed.")


async def rollback(ha: HA, path: str) -> None:
    with open(path, encoding="utf-8") as f:
        backup = json.load(f)
    # Devices first (area back), then entities (name + area together, so validation passes)
    for dev_id, vals in backup["devices"].items():
        try:
            await ha.call("config/device_registry/update", device_id=dev_id, **vals)
        except Exception as err:
            print(f"  FAIL device {dev_id}: {err}")
    for ent_id, vals in backup["entities"].items():
        try:
            await ha.call("config/entity_registry/update", entity_id=ent_id, **vals)
            print(f"  restored {ent_id}")
        except Exception as err:
            print(f"  FAIL {ent_id}: {err}")
    print("Rollback finished.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_connection_args(p)
    p.add_argument("--apply", action="store_true", help="actually make the changes (default: dry run)")
    p.add_argument("--yes", action="store_true", help="don't ask for confirmation with --apply")
    p.add_argument("--platform", action="append", help="only this integration (repeatable), e.g. shelly")
    p.add_argument("--include-renamed-devices", action="store_true",
                   help="also process devices you already renamed")
    p.add_argument("--any-domain", action="store_true",
                   help="allow sensors/binary_sensors/etc. to become the main entity")
    p.add_argument("--move-device-area", action="store_true",
                   help="if entity area != device area, move the device to the entity's area")
    p.add_argument("--review", metavar="REVIEW.csv",
                   help="apply an edited review file instead of the automatic pass")
    p.add_argument("--rollback", metavar="BACKUP.json", help="restore values from a backup file")
    args = p.parse_args()
    asyncio.run(run(args, load_settings(args)))


if __name__ == "__main__":
    main()