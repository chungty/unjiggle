"""Conservative, read-only projection for one App Library icon on an existing page.

The dict/ignored format is observed on an iOS simulator. This module does not
establish that a physical handset accepts the projected raw state.
"""

import copy
from collections import Counter
from dataclasses import replace

from unjiggle.analyzer import FOLDER_PAGE_SLOTS, PAGE_SLOTS
from unjiggle.device import is_folder_entry, layout_parse_integrity, parse_layout_state
from unjiggle.layout_engine import _raw_app_items, _raw_page_slots, raw_state_matches


def project_library_insertion(layout, inventory, bundle_id: str, target_page: int):
    """Return the exact projected model; raise ValueError on any uncertain input."""
    raw = layout.raw
    if not isinstance(bundle_id, str) or not bundle_id.strip():
        raise ValueError("A nonempty bundle ID is required")
    if isinstance(target_page, bool) or not isinstance(target_page, int):
        raise ValueError("The destination must be an existing page index")
    if not isinstance(raw, dict) or not all(
        isinstance(raw.get(key), list) for key in ("buttonBar", "iconLists", "ignored")
    ):
        raise ValueError("This icon-state format has no verified App Library ignored list")
    integrity = layout_parse_integrity(layout)
    if not integrity["structure_preserved"] or not raw_state_matches(layout):
        raise ValueError("The source icon state was not completely preserved")
    if len(raw["iconLists"]) != len(layout.pages):
        raise ValueError("A source page could not be mapped exactly")
    if target_page < 0 or target_page >= len(layout.pages):
        raise ValueError("The destination must be an existing page")
    if any(not isinstance(value, str) or not value for value in raw["ignored"]):
        raise ValueError("The ignored list contains an unknown entry")
    if Counter(raw["ignored"])[bundle_id] != 1:
        raise ValueError("The app must appear exactly once in the ignored list")
    if bundle_id in layout.all_bundle_ids:
        raise ValueError("The app already has a Home Screen icon")
    matches = [app for app in inventory.apps if app.bundle_id == bundle_id]
    if len(matches) != 1 or matches[0].application_type != "User" or matches[0].on_home_screen:
        raise ValueError("The app is not one unlisted, installed User app")
    if _raw_page_slots(raw["iconLists"][target_page]) >= PAGE_SLOTS:
        raise ValueError("The destination page is full")

    projected_raw = copy.deepcopy(raw)
    projected_raw["ignored"].remove(bundle_id)
    # SpringBoard omits the key after its final ignored icon is re-added. Keep
    # any remaining ignored entries and their order untouched.
    if not projected_raw["ignored"]:
        del projected_raw["ignored"]
    projected_raw["iconLists"][target_page].append(bundle_id)
    projected = parse_layout_state(projected_raw)
    if (
        not layout_parse_integrity(projected)["structure_preserved"]
        or not raw_state_matches(projected)
        or projected.all_bundle_ids.count(bundle_id) != 1
        or len(projected.pages) != len(layout.pages)
        or projected.ignored.count(bundle_id) != 0
    ):
        raise ValueError("The projected icon state did not preserve its structure")
    return projected


def project_library_insertions(layout, inventory, insertions):
    """Project an ordered sequence from one source and return each checked prefix.

    Installation inventory is deliberately kept fixed: every candidate must
    have been an unlisted User app in the original inventory. No write occurs.
    """
    if not isinstance(insertions, list) or not 1 <= len(insertions) <= 50:
        raise ValueError("Provide one to fifty insertions")
    seen = set()
    steps = []
    current = layout
    for index, insertion in enumerate(insertions, 1):
        if not isinstance(insertion, dict) or set(insertion) != {"bundle_id", "target_page"}:
            raise ValueError(f"Insertion {index} needs a bundle ID and destination page")
        bundle_id = insertion["bundle_id"]
        if not isinstance(bundle_id, str) or bundle_id in seen:
            raise ValueError(f"Insertion {index} repeats or lacks a bundle ID")
        seen.add(bundle_id)
        current = project_library_insertion(current, inventory, bundle_id, insertion["target_page"])
        steps.append(current)
    return steps


def project_library_folder_insertion(layout, inventory, bundle_id: str, folder_name: str):
    """Project one ignored User app into a uniquely named existing Home Screen folder.

    The projection is only a model of page membership. It does not establish
    whether SpringBoard will accept or display this change on a real phone.
    """
    if not isinstance(folder_name, str) or not folder_name.strip():
        raise ValueError("A nonempty existing folder name is required")
    raw = layout.raw
    if not isinstance(bundle_id, str) or not bundle_id.strip():
        raise ValueError("A nonempty bundle ID is required")
    if not isinstance(raw, dict) or not all(
        isinstance(raw.get(key), list) for key in ("buttonBar", "iconLists", "ignored")
    ):
        raise ValueError("This icon-state format has no verified App Library ignored list")
    if not layout_parse_integrity(layout)["structure_preserved"] or not raw_state_matches(layout):
        raise ValueError("The source icon state was not completely preserved")
    if len(raw["iconLists"]) != len(layout.pages):
        raise ValueError("A source page could not be mapped exactly")
    if any(not isinstance(value, str) or not value for value in raw["ignored"]):
        raise ValueError("The ignored list contains an unknown entry")
    if Counter(raw["ignored"])[bundle_id] != 1 or bundle_id in layout.all_bundle_ids:
        raise ValueError("The app must appear only in the ignored list")
    matches = [app for app in inventory.apps if app.bundle_id == bundle_id]
    if len(matches) != 1 or matches[0].application_type != "User" or matches[0].on_home_screen:
        raise ValueError("The app is not one unlisted, installed User app")

    # Names are not identifiers; duplicate names (including the dock) make
    # selection ambiguous. Keep the target within an existing Home Screen page.
    locations = [(page_index, item_index, item) for page_index, page in
                 enumerate(raw["iconLists"]) for item_index, item in enumerate(page)
                 if is_folder_entry(item) and item.get("displayName") == folder_name]
    if any(is_folder_entry(item) and item.get("displayName") == folder_name
           for item in raw["buttonBar"]):
        raise ValueError("The folder name also occurs in the dock")
    if len(locations) != 1:
        raise ValueError("The destination must be one unambiguous existing Home Screen folder")
    page_index, item_index, folder = locations[0]
    folder_pages = folder.get("iconLists")
    if not isinstance(folder_pages, list) or not folder_pages or any(
        not isinstance(page, list) or not 1 <= len(page) <= FOLDER_PAGE_SLOTS
        for page in folder_pages
    ):
        raise ValueError("The existing folder pages are incomplete or overfull")

    projected_raw = copy.deepcopy(raw)
    projected_raw["ignored"].remove(bundle_id)
    if not projected_raw["ignored"]:
        del projected_raw["ignored"]
    target_pages = projected_raw["iconLists"][page_index][item_index]["iconLists"]
    if len(target_pages[-1]) == FOLDER_PAGE_SLOTS:
        target_pages.append([])
    target_pages[-1].append(bundle_id)
    projected = parse_layout_state(projected_raw)
    if (
        not layout_parse_integrity(projected)["structure_preserved"]
        or not raw_state_matches(projected)
        or projected.all_bundle_ids.count(bundle_id) != 1
        or len(projected.pages) != len(layout.pages)
        or projected.ignored.count(bundle_id) != 0
    ):
        raise ValueError("The projected icon state did not preserve its structure")
    return projected


def project_mixed_operations(layout, inventory, operations):
    """Check ordered moves, Library removals and additions without device writes.

    Each move is checked against the preceding raw projection, rather than
    combining operations with a different cleanup boundary. The installed-app
    inventory remains the one read for the original layout.
    """
    from unjiggle.analyzer import LayoutOperation
    from unjiggle.layout_engine import check_write

    if not isinstance(operations, list) or not 1 <= len(operations) <= 50:
        raise ValueError("Provide one to fifty operations")
    if not layout_parse_integrity(layout)["structure_preserved"] or not raw_state_matches(layout):
        raise ValueError("The source icon state was not completely preserved")
    if isinstance(layout.raw, dict) and "ignored" in layout.raw:
        ignored = layout.raw["ignored"]
        if (not isinstance(ignored, list) or any(not isinstance(b, str) or not b for b in ignored)
                or len(ignored) != len(set(ignored))):
            raise ValueError("The ignored list contains an unknown or repeated entry")

    current = layout
    steps = []
    added = set()
    removed = set()
    removed_with_metadata = set()
    for index, entry in enumerate(operations, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"Operation {index} must be an object")
        action = entry.get("action")
        if action == "insert_from_library":
            if set(entry) not in ({"action", "bundle_id", "target_page"},
                                  {"action", "bundle_id", "target_folder"}):
                raise ValueError(f"Operation {index} needs one Library app and one destination")
            bundle_id = entry["bundle_id"]
            if not isinstance(bundle_id, str) or not bundle_id.strip() or bundle_id in added:
                raise ValueError(f"Operation {index} repeats or lacks a Library bundle ID")
            # Inventory is bound to the source scan. An app removed earlier in
            # this plan was visible at scan time, but is now eligible to return.
            step_inventory = inventory
            if bundle_id in removed:
                # Library insertion creates a bare bundle-ID entry. A raw icon
                # with its own fields cannot make this round trip unchanged.
                if bundle_id in removed_with_metadata:
                    raise ValueError(f"Operation {index} cannot restore the original icon metadata")
                step_inventory = replace(inventory, apps=tuple(
                    replace(app, on_home_screen=False) if app.bundle_id == bundle_id else app
                    for app in inventory.apps
                ))
            if "target_page" in entry:
                next_layout = project_library_insertion(current, step_inventory, bundle_id, entry["target_page"])
            else:
                next_layout = project_library_folder_insertion(current, step_inventory, bundle_id, entry["target_folder"])
            added.add(bundle_id)
            removed.discard(bundle_id)
        elif action in ("move_to_page", "move_to_folder", "move_to_app_library"):
            destination = "target_page" if action == "move_to_page" else "folder_name"
            expected = {"action", "bundle_ids"} if action == "move_to_app_library" else {"action", "bundle_ids", destination}
            if set(entry) != expected:
                raise ValueError(f"Operation {index} has unexpected fields or lacks bundle IDs and a destination")
            ids = entry["bundle_ids"]
            if (not isinstance(ids, list) or not ids or any(
                not isinstance(b, str) or not b.strip() for b in ids
            ) or len(set(ids)) != len(ids)):
                raise ValueError(f"Operation {index} needs distinct Home Screen bundle IDs")
            if any(current.all_bundle_ids.count(b) != 1 or b in current.fixed_ids() for b in ids):
                raise ValueError(f"Operation {index} needs movable, unique Home Screen icons")
            if action == "move_to_app_library":
                raw = current.raw
                if (not isinstance(raw, dict) or not isinstance(raw.get("buttonBar"), list)
                        or not isinstance(raw.get("iconLists"), list)
                        or not isinstance(raw.get("ignored", []), list)):
                    raise ValueError(f"Operation {index} needs a verified ignored-list icon state")
                if any(not isinstance(value, str) or not value for value in raw.get("ignored", [])):
                    raise ValueError(f"Operation {index} has an unknown ignored-list entry")
                if any(b in raw.get("ignored", []) for b in ids):
                    raise ValueError(f"Operation {index} cannot remove an icon already in the ignored list")
                for bundle_id in ids:
                    matches = [app for app in inventory.apps if app.bundle_id == bundle_id]
                    if (len(matches) != 1 or matches[0].application_type != "User"
                            or matches[0].on_home_screen != (bundle_id in layout.all_bundle_ids)):
                        raise ValueError(f"Operation {index} needs one installed User app on the Home Screen")
                items = _raw_app_items(raw)
                removed_with_metadata.update(b for b in ids if items.get(b) != b)
            elif action == "move_to_page":
                page = entry[destination]
                if isinstance(page, bool) or not isinstance(page, int) or not 0 <= page < len(current.pages):
                    raise ValueError(f"Operation {index} needs an existing page")
            else:
                folder_name = entry[destination]
                if not isinstance(folder_name, str) or not folder_name.strip():
                    raise ValueError(f"Operation {index} needs an existing folder name")
                raw = current.raw
                if not isinstance(raw, dict) or not isinstance(raw.get("iconLists"), list) or not isinstance(raw.get("buttonBar"), list):
                    raise ValueError(f"Operation {index} cannot locate its folder exactly")
                folders = [item for page in raw["iconLists"] for item in page
                           if is_folder_entry(item) and item.get("displayName") == folder_name]
                dock_match = any(is_folder_entry(item) and item.get("displayName") == folder_name
                                 for item in raw["buttonBar"])
                if len(folders) != 1 or dock_match:
                    raise ValueError(f"Operation {index} needs one unambiguous Home Screen folder")
            operation = LayoutOperation(action=action, bundle_ids=ids,
                                        target_page=entry.get("target_page"),
                                        folder_name=entry.get("folder_name"))
            raw, _preview, problem = check_write(current, [operation])
            if problem:
                raise ValueError(f"Operation {index}: {problem}")
            next_layout = parse_layout_state(raw)
            if not raw_state_matches(next_layout) or not layout_parse_integrity(next_layout)["structure_preserved"]:
                raise ValueError(f"Operation {index} did not preserve its structure")
            if action == "move_to_app_library":
                if any(next_layout.all_bundle_ids.count(b) != 0 or next_layout.ignored.count(b) != 1
                       for b in ids):
                    raise ValueError(f"Operation {index} did not move each icon to the ignored list exactly once")
                added.difference_update(ids)
                removed.update(ids)
            elif any(next_layout.all_bundle_ids.count(b) != 1 for b in ids):
                raise ValueError(f"Operation {index} lost or duplicated a moved icon")
        else:
            raise ValueError(f"Operation {index} has an unsupported action")
        if next_layout.raw == current.raw:
            raise ValueError(f"Operation {index} makes no change")
        current = next_layout
        steps.append(current)
    return steps
