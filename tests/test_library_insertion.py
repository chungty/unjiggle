"""A read-only insertion proposal must fail closed on ambiguous icon state."""

import copy
import json

import pytest
from click.testing import CliRunner

from unjiggle import cli, device, safety
from tests.test_json_contract import FakePhone, failed, ok, run
from unjiggle.library_insertion import (
    project_library_folder_insertion, project_library_insertion, project_library_insertions,
    project_mixed_operations,
)


APP = "org.example.library"


def sample():
    raw = {
        "buttonBar": ["org.example.dock"],
        "iconLists": [["org.example.visible", {"listType": "folder", "displayName": "Other", "iconLists": [["org.example.child"]]}]],
        "ignored": [APP],
        "uniqueIdentifier": "untouched metadata",
    }
    layout = device.parse_layout_state(raw)
    inventory = device.reconcile_installed_apps({APP: {"ApplicationType": "User"}}, layout)
    return layout, inventory


def mixed_inventory(layout, *, visible_type="User", child_type="User"):
    return device.reconcile_installed_apps({
        APP: {"ApplicationType": "User"},
        "org.example.visible": {"ApplicationType": visible_type},
        "org.example.child": {"ApplicationType": child_type},
    }, layout)


def test_mixed_archive_and_reinsert_roundtrip_preserves_membership_and_metadata():
    layout, _ = sample()
    inventory = mixed_inventory(layout)
    steps = project_mixed_operations(layout, inventory, [
        {"action": "move_to_app_library", "bundle_ids": ["org.example.visible"]},
        {"action": "insert_from_library", "bundle_id": "org.example.visible", "target_page": 0},
    ])
    assert steps[0].ignored == [APP, "org.example.visible"]
    assert steps[0].all_bundle_ids.count("org.example.visible") == 0
    assert steps[1].raw["ignored"] == [APP]
    assert sorted(steps[1].all_bundle_ids) == sorted(layout.all_bundle_ids)
    assert steps[1].raw["uniqueIdentifier"] == layout.raw["uniqueIdentifier"]
    assert layout.raw["iconLists"][0][0] == "org.example.visible"


@pytest.mark.parametrize("destination", [
    {"target_page": 0}, {"target_folder": "Other"},
])
def test_mixed_reinsert_rejects_icon_metadata_loss(destination):
    layout, _ = sample()
    raw = copy.deepcopy(layout.raw)
    original_icon = {"bundleIdentifier": "org.example.visible", "displayName": "Keep me"}
    raw["iconLists"][0][0] = original_icon
    layout = device.parse_layout_state(raw)
    with pytest.raises(ValueError, match="original icon metadata"):
        project_mixed_operations(layout, mixed_inventory(layout), [
            {"action": "move_to_app_library", "bundle_ids": ["org.example.visible"]},
            {"action": "insert_from_library", "bundle_id": "org.example.visible", **destination},
        ])
    assert layout.raw["iconLists"][0][0] == original_icon


def test_mixed_archive_insert_and_archive_folder_icon():
    layout, _ = sample()
    inventory = mixed_inventory(layout)
    steps = project_mixed_operations(layout, inventory, [
        {"action": "insert_from_library", "bundle_id": APP, "target_page": 0},
        {"action": "move_to_folder", "bundle_ids": [APP], "folder_name": "Other"},
        {"action": "move_to_app_library", "bundle_ids": [APP]},
        {"action": "insert_from_library", "bundle_id": APP, "target_folder": "Other"},
    ])
    assert steps[2].raw["ignored"] == [APP]
    assert steps[2].all_bundle_ids.count(APP) == 0
    assert steps[3].all_bundle_ids.count(APP) == 1
    assert steps[3].ignored == []
    assert all(device.layout_parse_integrity(step)["structure_preserved"] for step in steps)


def test_mixed_archive_creates_missing_ignored_list():
    layout, _ = sample()
    raw = copy.deepcopy(layout.raw)
    del raw["ignored"]
    layout = device.parse_layout_state(raw)
    steps = project_mixed_operations(layout, mixed_inventory(layout), [
        {"action": "move_to_app_library", "bundle_ids": ["org.example.visible"]},
    ])
    assert steps[0].raw["ignored"] == ["org.example.visible"]


@pytest.mark.parametrize("operations,reason", [
    ([{"action": "move_to_app_library", "bundle_ids": ["org.example.visible"], "target_page": 0}], "unexpected fields"),
    ([{"action": "move_to_app_library", "bundle_ids": ["org.example.visible", "org.example.visible"]}], "distinct"),
    ([{"action": "move_to_app_library", "bundle_ids": [APP]}], "Home Screen"),
    ([{"action": "move_to_app_library", "bundle_ids": ["org.example.dock"]}], "installed User"),
    ([{"action": "move_to_app_library", "bundle_ids": ["org.example.visible"]},
      {"action": "move_to_app_library", "bundle_ids": ["org.example.visible"]}], "Home Screen"),
])
def test_mixed_archive_rejects_invalid_operations(operations, reason):
    layout, _ = sample()
    with pytest.raises(ValueError, match=reason):
        project_mixed_operations(layout, mixed_inventory(layout), operations)


def test_mixed_archive_rejects_non_user_and_stale_inventory():
    layout, _ = sample()
    operation = [{"action": "move_to_app_library", "bundle_ids": ["org.example.visible"]}]
    for inventory in (mixed_inventory(layout, visible_type="System"),
                      device.reconcile_installed_apps({APP: {"ApplicationType": "User"}}, layout)):
        with pytest.raises(ValueError, match="installed User"):
            project_mixed_operations(layout, inventory, operation)


@pytest.mark.parametrize("bad_ignored", [["org.example.visible"], [APP, APP], [42]])
def test_mixed_archive_rejects_ambiguous_ignored_state(bad_ignored):
    layout, _ = sample()
    raw = copy.deepcopy(layout.raw)
    raw["ignored"] = bad_ignored
    layout = device.parse_layout_state(raw)
    with pytest.raises(ValueError):
        project_mixed_operations(layout, mixed_inventory(layout), [
            {"action": "move_to_app_library", "bundle_ids": ["org.example.visible"]},
        ])


def test_mixed_projection_checks_ordered_move_insertion_and_folder_move():
    layout, inventory = sample()
    original = copy.deepcopy(layout.raw)
    operations = [
        {"action": "move_to_folder", "bundle_ids": ["org.example.visible"], "folder_name": "Other"},
        {"action": "insert_from_library", "bundle_id": APP, "target_page": 0},
        {"action": "move_to_folder", "bundle_ids": [APP], "folder_name": "Other"},
    ]
    steps = project_mixed_operations(layout, inventory, operations)
    assert len(steps) == 3
    assert steps[0].raw["iconLists"][0][0]["iconLists"][0][-1] == "org.example.visible"
    assert steps[1].raw["iconLists"][0][-1] == APP
    assert steps[2].raw["iconLists"][0][0]["iconLists"][0][-1] == APP
    assert layout.raw == original
    assert all(device.layout_parse_integrity(step)["structure_preserved"] for step in steps)


@pytest.mark.parametrize("operations,reason", [
    ([{"action": "move_to_page", "bundle_ids": ["org.example.visible"], "target_page": 9}], "existing page"),
    ([{"action": "move_to_page", "bundle_ids": [APP], "target_page": 0}], "Home Screen"),
    ([{"action": "move_to_folder", "bundle_ids": ["org.example.child"], "folder_name": "Other"}], "no change"),
    ([{"action": "insert_from_library", "bundle_id": APP, "target_page": True}], "page index"),
    ([{"action": "insert_from_library", "bundle_id": APP, "target_page": 0},
      {"action": "insert_from_library", "bundle_id": APP, "target_page": 0}], "repeats"),
    ([{"action": "delete", "bundle_ids": ["org.example.visible"]}], "unsupported"),
    ([{"action": "move_to_folder", "bundle_ids": ["org.example.visible"], "folder_name": "Missing"}], "unambiguous"),
])
def test_mixed_projection_fails_closed_on_invalid_steps(operations, reason):
    layout, inventory = sample()
    with pytest.raises(ValueError, match=reason):
        project_mixed_operations(layout, inventory, operations)


def test_mixed_cli_returns_exact_prefix_hashes_without_writes(monkeypatch):
    layout, inventory = sample()
    reads = [layout, layout]
    monkeypatch.setattr(device, "connect", lambda: ("phone", object()))
    monkeypatch.setattr(device, "read_layout", lambda _: reads.pop(0))
    monkeypatch.setattr(device, "read_installed_apps", lambda _lockdown, _layout: inventory)
    monkeypatch.setattr(device, "write_layout", lambda *args: pytest.fail("projection wrote"))
    operations = [
        {"action": "move_to_folder", "bundle_ids": ["org.example.visible"], "folder_name": "Other"},
        {"action": "insert_from_library", "bundle_id": APP, "target_page": 0},
    ]
    request = {"operations": operations, "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    result = CliRunner().invoke(cli.main, ["json", "check-mixed-operations"], input=json.dumps(request))
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    prefixes = project_mixed_operations(layout, inventory, operations)
    assert payload["writable"] is False
    assert payload["source_raw_sha256"] == request["source_raw_sha256"]
    assert [s["raw_sha256"] for s in payload["steps"]] == [cli._raw_state_fingerprint(s) for s in prefixes]
    assert [s["snapshot_id"] for s in payload["steps"]] == [cli._layout_signature(s) for s in prefixes]
    assert payload["proposed_raw_sha256"] == payload["steps"][-1]["raw_sha256"]
    assert payload["proposed_snapshot_id"] == payload["steps"][-1]["snapshot_id"]
    assert reads == []


def test_mixed_cli_rejects_raw_drift_during_inventory(monkeypatch):
    layout, inventory = sample()
    altered = copy.deepcopy(layout.raw)
    altered["uniqueIdentifier"] = "different"
    reads = [layout, device.parse_layout_state(altered)]
    monkeypatch.setattr(device, "connect", lambda: ("phone", object()))
    monkeypatch.setattr(device, "read_layout", lambda _: reads.pop(0))
    monkeypatch.setattr(device, "read_installed_apps", lambda _lockdown, _layout: inventory)
    request = {"operations": [{"action": "insert_from_library", "bundle_id": APP, "target_page": 0}],
               "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    result = CliRunner().invoke(cli.main, ["json", "check-mixed-operations"], input=json.dumps(request))
    assert "changed while reading" in json.loads(result.stdout)["error"]


def test_mixed_cli_rejects_stale_raw_hash_before_inventory(monkeypatch):
    layout, _ = sample()
    monkeypatch.setattr(device, "connect", lambda: ("phone", object()))
    monkeypatch.setattr(device, "read_layout", lambda _: layout)
    monkeypatch.setattr(device, "read_installed_apps", lambda *_: pytest.fail("stale scan read inventory"))
    request = {"operations": [{"action": "insert_from_library", "bundle_id": APP, "target_page": 0}],
               "snapshot_id": cli._layout_signature(layout), "source_raw_sha256": "0" * 64}
    result = CliRunner().invoke(cli.main, ["json", "check-mixed-operations"], input=json.dumps(request))
    assert "changed since the scan" in json.loads(result.stdout)["error"]


def test_mixed_projection_rejects_duplicate_folder_name():
    layout, inventory = sample()
    raw = copy.deepcopy(layout.raw)
    raw["iconLists"].append([copy.deepcopy(raw["iconLists"][0][1])])
    layout = device.parse_layout_state(raw)
    with pytest.raises(ValueError, match="unambiguous"):
        project_mixed_operations(layout, inventory, [
            {"action": "move_to_folder", "bundle_ids": ["org.example.visible"], "folder_name": "Other"},
        ])


def test_projection_changes_only_ignored_and_chosen_page():
    layout, inventory = sample()
    before = copy.deepcopy(layout.raw)
    projected = project_library_insertion(layout, inventory, APP, 0)
    expected = copy.deepcopy(before)
    del expected["ignored"]
    expected["iconLists"][0].append(APP)
    assert layout.raw == before
    assert projected.raw == expected
    assert projected.all_bundle_ids.count(APP) == 1


def test_projection_preserves_other_ignored_apps_in_order():
    layout, _ = sample()
    raw = copy.deepcopy(layout.raw)
    raw["ignored"] = ["org.example.first", APP, "org.example.last"]
    layout = device.parse_layout_state(raw)
    inventory = device.reconcile_installed_apps({APP: {"ApplicationType": "User"}}, layout)
    projected = project_library_insertion(layout, inventory, APP, 0)
    assert projected.raw["ignored"] == ["org.example.first", "org.example.last"]
    assert projected.raw["iconLists"][0][-1] == APP


def test_folder_projection_changes_only_ignored_and_target_folder():
    layout, inventory = sample()
    original = copy.deepcopy(layout.raw)
    projected = project_library_folder_insertion(layout, inventory, APP, "Other")
    expected = copy.deepcopy(original)
    del expected["ignored"]
    expected["iconLists"][0][1]["iconLists"][0].append(APP)
    assert layout.raw == original
    assert projected.raw == expected
    assert projected.all_bundle_ids.count(APP) == 1


def test_folder_projection_appends_page_when_last_folder_page_is_full():
    layout, _ = sample()
    raw = copy.deepcopy(layout.raw)
    raw["iconLists"][0][1]["iconLists"][0].extend(
        f"org.example.child.{index}" for index in range(8)
    )
    layout = device.parse_layout_state(raw)
    inventory = device.reconcile_installed_apps({APP: {"ApplicationType": "User"}}, layout)
    projected = project_library_folder_insertion(layout, inventory, APP, "Other")
    assert len(projected.raw["iconLists"][0][1]["iconLists"][0]) == 9
    assert projected.raw["iconLists"][0][1]["iconLists"][1] == [APP]


@pytest.mark.parametrize("alter", [
    lambda raw: raw["iconLists"][0].append(copy.deepcopy(raw["iconLists"][0][1])),
    lambda raw: raw["buttonBar"].append(copy.deepcopy(raw["iconLists"][0][1])),
    lambda raw: raw["iconLists"][0][1]["iconLists"][0].extend(
        f"org.example.child.{i}" for i in range(9)),
    lambda raw: raw["iconLists"][0][1].update(iconLists=[]),
    lambda raw: raw["ignored"].append(APP),
    lambda raw: raw["iconLists"][0][1]["iconLists"][0].append(APP),
])
def test_folder_projection_refuses_ambiguous_overfull_or_duplicate_source(alter):
    layout, _ = sample()
    raw = copy.deepcopy(layout.raw)
    alter(raw)
    changed = device.parse_layout_state(raw)
    inventory = device.reconcile_installed_apps({APP: {"ApplicationType": "User"}}, changed)
    with pytest.raises(ValueError):
        project_library_folder_insertion(changed, inventory, APP, "Other")


@pytest.mark.parametrize("folder_name", ["Missing", "", None, True])
def test_folder_projection_requires_existing_named_folder(folder_name):
    layout, inventory = sample()
    with pytest.raises(ValueError):
        project_library_folder_insertion(layout, inventory, APP, folder_name)


@pytest.mark.parametrize("application_type,on_home_screen", [("System", False), ("User", True)])
def test_folder_projection_requires_unlisted_installed_user_app(application_type, on_home_screen):
    layout, _ = sample()
    inventory = device.InstalledAppInventory((
        device.InstalledApp(APP, "App", on_home_screen, application_type),
    ), ())
    with pytest.raises(ValueError, match="User app"):
        project_library_folder_insertion(layout, inventory, APP, "Other")


@pytest.mark.parametrize("alter", [
    lambda raw: raw.update(ignored=[]),
    lambda raw: raw.update(ignored=[APP, APP]),
    lambda raw: raw["buttonBar"].append(APP),
    lambda raw: raw["iconLists"][0][1]["iconLists"][0].append(APP),
    lambda raw: raw["iconLists"][0].extend([f"org.example.extra.{i}" for i in range(23)]),
    lambda raw: raw["iconLists"].append([]),
    lambda raw: raw["iconLists"][0].append({"unknown": "icon"}),
])
def test_refuses_missing_duplicate_visible_full_or_incomplete_state(alter):
    layout, inventory = sample()
    raw = copy.deepcopy(layout.raw)
    alter(raw)
    with pytest.raises(ValueError):
        project_library_insertion(device.parse_layout_state(raw), inventory, APP, 0)


@pytest.mark.parametrize("app_type,seen", [("System", False), (None, False), ("User", True)])
def test_requires_installed_unlisted_user_app(app_type, seen):
    layout, _ = sample()
    inventory = device.InstalledAppInventory((device.InstalledApp(APP, "App", seen, app_type),), ())
    with pytest.raises(ValueError):
        project_library_insertion(layout, inventory, APP, 0)


@pytest.mark.parametrize("page", [-1, 1, True, "0"])
def test_requires_exact_existing_page(page):
    layout, inventory = sample()
    with pytest.raises(ValueError):
        project_library_insertion(layout, inventory, APP, page)


def test_cli_checks_fresh_raw_before_and_after_inventory_and_never_writes(monkeypatch):
    layout, inventory = sample()
    monkeypatch.setattr(device, "connect", lambda: ("phone", object()))
    states = [layout, layout]
    monkeypatch.setattr(device, "read_layout", lambda lockdown: states.pop(0))
    monkeypatch.setattr(device, "read_installed_apps", lambda lockdown, current: inventory)
    monkeypatch.setattr(device, "write_layout", lambda *args: pytest.fail("preflight wrote"))
    request = {"bundle_id": APP, "target_page": 0, "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    result = CliRunner().invoke(cli.main, ["json", "check-library-insertion"], input=json.dumps(request))
    assert result.exit_code == 0, result.output
    output = json.loads(result.stdout)
    assert output["writable"] is False
    assert output["proposed_raw_sha256"] == cli._raw_state_fingerprint(
        project_library_insertion(layout, inventory, APP, 0))
    assert output["proposed_layout"]["pages"][0][-1]["app"]["bundle_id"] == APP
    assert output["parse_integrity"]["structure_preserved"] is True
    assert states == []


def test_cli_checks_folder_destination_without_writing(monkeypatch):
    layout, inventory = sample()
    states = [layout, layout]
    monkeypatch.setattr(device, "connect", lambda: ("phone", object()))
    monkeypatch.setattr(device, "read_layout", lambda lockdown: states.pop(0))
    monkeypatch.setattr(device, "read_installed_apps", lambda lockdown, current: inventory)
    monkeypatch.setattr(device, "write_layout", lambda *args: pytest.fail("preflight wrote"))
    request = {"bundle_id": APP, "target_folder": "Other",
               "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    result = CliRunner().invoke(cli.main, ["json", "check-library-insertion"], input=json.dumps(request))
    assert result.exit_code == 0, result.output
    output = json.loads(result.stdout)
    assert output["writable"] is False
    assert output["target_folder"] == "Other"
    assert "target_page" not in output
    assert output["proposed_raw_sha256"] == cli._raw_state_fingerprint(
        project_library_folder_insertion(layout, inventory, APP, "Other"))
    assert states == []


def test_cli_rejects_ambiguous_destination_before_connect(monkeypatch):
    layout, _ = sample()
    monkeypatch.setattr(device, "connect", lambda: pytest.fail("invalid plan opened device"))
    base = {"bundle_id": APP, "snapshot_id": cli._layout_signature(layout),
            "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    for destination in ({}, {"target_page": 0, "target_folder": "Other"}):
        request = {**base, **destination}
        result = CliRunner().invoke(cli.main, ["json", "check-library-insertion"], input=json.dumps(request))
        assert result.exit_code != 0
        assert "exactly one" in json.loads(result.stdout)["error"]


def test_cli_rejects_raw_metadata_drift_even_with_same_visible_layout(monkeypatch):
    layout, inventory = sample()
    raw = copy.deepcopy(layout.raw)
    raw["uniqueIdentifier"] = "changed behind inventory read"
    monkeypatch.setattr(device, "connect", lambda: ("phone", object()))
    states = [layout, device.parse_layout_state(raw)]
    monkeypatch.setattr(device, "read_layout", lambda lockdown: states.pop(0))
    monkeypatch.setattr(device, "read_installed_apps", lambda lockdown, current: inventory)
    request = {"bundle_id": APP, "target_page": 0, "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    result = CliRunner().invoke(cli.main, ["json", "check-library-insertion"], input=json.dumps(request))
    assert result.exit_code != 0
    assert "changed while reading" in json.loads(result.stdout)["error"]


def test_batch_prefixes_preserve_original_and_unrelated_raw_state():
    layout, _ = sample()
    second = "org.example.second"
    raw = copy.deepcopy(layout.raw)
    raw["ignored"] = [APP, second, "org.example.untouched"]
    layout = device.parse_layout_state(raw)
    inventory = device.reconcile_installed_apps({
        APP: {"ApplicationType": "User"}, second: {"ApplicationType": "User"},
    }, layout)
    before = copy.deepcopy(layout.raw)
    steps = project_library_insertions(layout, inventory, [
        {"bundle_id": APP, "target_page": 0},
        {"bundle_id": second, "target_page": 0},
    ])
    assert layout.raw == before
    assert steps[0].raw["ignored"] == [second, "org.example.untouched"]
    assert steps[0].raw["iconLists"][0][-1] == APP
    assert steps[1].raw["ignored"] == ["org.example.untouched"]
    assert steps[1].raw["iconLists"][0][-2:] == [APP, second]
    assert steps[1].raw["buttonBar"] == before["buttonBar"]


def test_batch_rejects_duplicate_and_full_second_destination():
    layout, inventory = sample()
    with pytest.raises(ValueError, match="repeats"):
        project_library_insertions(layout, inventory, [
            {"bundle_id": APP, "target_page": 0},
            {"bundle_id": APP, "target_page": 0},
        ])
    second = "org.example.second"
    raw = copy.deepcopy(layout.raw)
    raw["ignored"].append(second)
    raw["iconLists"][0].extend([f"org.example.filler.{i}" for i in range(21)])
    layout = device.parse_layout_state(raw)
    inventory = device.reconcile_installed_apps({
        APP: {"ApplicationType": "User"}, second: {"ApplicationType": "User"},
    }, layout)
    with pytest.raises(ValueError, match="full"):
        project_library_insertions(layout, inventory, [
            {"bundle_id": APP, "target_page": 0},
            {"bundle_id": second, "target_page": 0},
        ])


def test_batch_cli_binds_one_scan_and_returns_nonwritable_checked_steps(monkeypatch):
    layout, _ = sample()
    raw = copy.deepcopy(layout.raw)
    second = "org.example.second"
    raw["ignored"].append(second)
    layout = device.parse_layout_state(raw)
    inventory = device.reconcile_installed_apps({
        APP: {"ApplicationType": "User"}, second: {"ApplicationType": "User"},
    }, layout)
    states = [layout, layout]
    monkeypatch.setattr(device, "connect", lambda: ("phone", object()))
    monkeypatch.setattr(device, "read_layout", lambda lockdown: states.pop(0))
    monkeypatch.setattr(device, "read_installed_apps", lambda lockdown, current: inventory)
    monkeypatch.setattr(device, "write_layout", lambda *args: pytest.fail("preflight wrote"))
    request = {"insertions": [{"bundle_id": APP, "target_page": 0},
                              {"bundle_id": second, "target_page": 0}],
               "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    result = CliRunner().invoke(cli.main, ["json", "check-library-insertions"], input=json.dumps(request))
    assert result.exit_code == 0, result.output
    result_data = json.loads(result.stdout)
    assert result_data["writable"] is False
    assert len(result_data["steps"]) == 2
    assert result_data["steps"][-1]["snapshot_id"] == result_data["proposed_snapshot_id"]
    projected = project_library_insertions(layout, inventory, request["insertions"])
    assert [step["raw_sha256"] for step in result_data["steps"]] == [
        cli._raw_state_fingerprint(prefix) for prefix in projected]
    assert result_data["proposed_raw_sha256"] == result_data["steps"][-1]["raw_sha256"]
    assert result_data["steps"][0]["raw_sha256"] != result_data["steps"][1]["raw_sha256"]
    assert result_data["steps"][0]["layout"]["pages"][0][-1]["app"]["bundle_id"] == APP
    assert result_data["proposed_layout"]["pages"][0][-1]["app"]["bundle_id"] == second
    assert states == []


@pytest.fixture
def insertion_phone(monkeypatch, tmp_path):
    layout, inventory = sample()
    fake = FakePhone(layout.raw, {}, tmp_path)
    monkeypatch.setattr(device, "connect", fake.connect)
    monkeypatch.setattr(device, "read_layout", fake.read_layout)
    monkeypatch.setattr(device, "write_layout", fake.write_layout)
    monkeypatch.setattr(device, "read_installed_apps", lambda _lockdown, _layout: inventory)
    monkeypatch.setattr(safety, "BACKUP_DIR", fake.backup_dir)
    monkeypatch.setattr(cli, "BACKUP_DIR", fake.backup_dir)
    monkeypatch.setattr(cli, "UNJIGGLE_DIR", tmp_path / ".unjiggle")
    return fake


def checked_insertion(layout, *, folder=False):
    request = {"bundle_id": APP, "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    request.update({"target_folder": "Other"} if folder else {"target_page": 0})
    checked = ok(run("check-library-insertion", stdin=json.dumps(request)))
    return {**request, "proposed_snapshot_id": checked["proposed_snapshot_id"],
            "proposed_raw_sha256": checked["proposed_raw_sha256"],
            "experimental_library_write": True}


@pytest.mark.parametrize("folder", [False, True])
def test_experimental_library_apply_journals_writes_once_and_restores(insertion_phone, monkeypatch, folder):
    original = copy.deepcopy(insertion_phone.raw)
    request = checked_insertion(device.parse_layout_state(original), folder=folder)
    assert "disabled" in failed(run("apply-library-checked", stdin=json.dumps(request)))["error"]
    assert not insertion_phone.writes and not insertion_phone.backups()
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")
    applied = ok(run("apply-library-checked", stdin=json.dumps(request)))
    assert applied["recovery"]["applied_raw_sha256"] == request["proposed_raw_sha256"]
    assert len(insertion_phone.writes) == 1
    assert applied["journal"] == ok(run("pending-checked"))["records"][0]["journal"]
    assert json.loads(insertion_phone.backups()[0].read_text()) == original
    ok(run("restore-checked", stdin=json.dumps(applied["recovery"])))
    assert insertion_phone.raw == original


def test_experimental_library_apply_fails_closed_on_drift_and_tampered_destination(insertion_phone, monkeypatch):
    request = checked_insertion(device.parse_layout_state(insertion_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")
    tampered = {**request, "proposed_raw_sha256": "0" * 64}
    assert "destination" in failed(run("apply-library-checked", stdin=json.dumps(tampered)))["error"]
    assert not insertion_phone.writes and not insertion_phone.backups()
    insertion_phone.raw["uniqueIdentifier"] = "drift"
    assert "changed" in failed(run("apply-library-checked", stdin=json.dumps(request)))["error"]
    assert not insertion_phone.writes and not insertion_phone.backups()


def test_experimental_library_apply_stops_when_inventory_read_changes_raw_state(insertion_phone, monkeypatch):
    request = checked_insertion(device.parse_layout_state(insertion_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")
    inventory = sample()[1]

    def drift(_lockdown, _layout):
        insertion_phone.raw["uniqueIdentifier"] = "inventory changed icon metadata"
        return inventory

    monkeypatch.setattr(device, "read_installed_apps", drift)
    assert "changed while reading" in failed(run("apply-library-checked", stdin=json.dumps(request)))["error"]
    assert not insertion_phone.writes and not insertion_phone.backups()


def test_experimental_library_apply_fails_before_write_if_journal_fails(insertion_phone, monkeypatch):
    request = checked_insertion(device.parse_layout_state(insertion_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")

    def no_journal(*_args):
        raise OSError("cannot sync recovery journal")

    monkeypatch.setattr(safety, "checked_recovery_journal", no_journal)
    assert "journal could not be saved" in failed(run("apply-library-checked", stdin=json.dumps(request)))["error"]
    assert not insertion_phone.writes and len(insertion_phone.backups()) == 1


def test_experimental_library_apply_keeps_candidate_if_readback_does_not_match(insertion_phone, monkeypatch):
    request = checked_insertion(device.parse_layout_state(insertion_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")

    def normalized(raw):
        changed = copy.deepcopy(raw)
        changed["uniqueIdentifier"] = "iOS normalized raw metadata"
        return changed

    insertion_phone.keep = normalized
    failure = failed(run("apply-library-checked", stdin=json.dumps(request)))
    assert "verification failed" in failure["error"]
    assert "recovery" not in failure
    assert len(insertion_phone.writes) == 1
    assert len(ok(run("pending-checked"))["records"]) == 1


@pytest.fixture
def batch_phone(insertion_phone, monkeypatch):
    second = "org.example.second"
    insertion_phone.raw["ignored"].append(second)

    def inventory(_lockdown, layout):
        return device.reconcile_installed_apps({
            APP: {"ApplicationType": "User"}, second: {"ApplicationType": "User"},
        }, layout)

    monkeypatch.setattr(device, "read_installed_apps", inventory)
    return insertion_phone


def checked_batch(layout):
    request = {"insertions": [
        {"bundle_id": APP, "target_page": 0},
        {"bundle_id": "org.example.second", "target_page": 0},
    ], "snapshot_id": cli._layout_signature(layout),
        "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    checked = ok(run("check-library-insertions", stdin=json.dumps(request)))
    return {**request, "proposed_snapshot_id": checked["proposed_snapshot_id"],
            "proposed_raw_sha256": checked["proposed_raw_sha256"],
            "checked_step_raw_sha256": [step["raw_sha256"] for step in checked["steps"]],
            "experimental_library_write": True}


def checked_mixed(layout):
    operations = [
        {"action": "move_to_folder", "bundle_ids": ["org.example.visible"], "folder_name": "Other"},
        {"action": "insert_from_library", "bundle_id": APP, "target_page": 0},
    ]
    request = {"operations": operations, "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    checked = ok(run("check-mixed-operations", stdin=json.dumps(request)))
    return {**request, "proposed_snapshot_id": checked["proposed_snapshot_id"],
            "proposed_raw_sha256": checked["proposed_raw_sha256"],
            "checked_step_raw_sha256": [step["raw_sha256"] for step in checked["steps"]],
            "experimental_mixed_write": True}


def test_mixed_apply_requires_own_gate_and_restores_exact_original(insertion_phone, monkeypatch):
    original = copy.deepcopy(insertion_phone.raw)
    request = checked_mixed(device.parse_layout_state(original))
    assert "disabled" in failed(run("apply-mixed-checked", stdin=json.dumps(request)))["error"]
    assert not insertion_phone.backups() and not insertion_phone.writes
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")
    assert "disabled" in failed(run("apply-mixed-checked", stdin=json.dumps(request)))["error"]
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_MIXED_WRITE", "1")
    assert "disabled" in failed(run("apply-mixed-checked", stdin=json.dumps({
        **request, "experimental_mixed_write": False})))["error"]
    applied = ok(run("apply-mixed-checked", stdin=json.dumps(request)))
    assert len(insertion_phone.writes) == len(insertion_phone.backups()) == 1
    assert json.loads(insertion_phone.backups()[0].read_text()) == original
    assert applied["recovery"]["applied_raw_sha256"] == request["proposed_raw_sha256"]
    assert len(ok(run("pending-checked"))["records"]) == 1
    assert insertion_phone.raw["iconLists"][0][-1] == APP
    ok(run("restore-checked", stdin=json.dumps(applied["recovery"])))
    assert insertion_phone.raw == original


def test_mixed_archive_checked_write_and_exact_restore(insertion_phone, monkeypatch):
    original = copy.deepcopy(insertion_phone.raw)
    layout = device.parse_layout_state(original)
    monkeypatch.setattr(device, "read_installed_apps", lambda _lockdown, _layout: mixed_inventory(layout))
    operations = [
        {"action": "move_to_app_library", "bundle_ids": ["org.example.visible"]},
        {"action": "insert_from_library", "bundle_id": "org.example.visible", "target_page": 0},
        {"action": "move_to_app_library", "bundle_ids": ["org.example.child"]},
    ]
    request = {"operations": operations, "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    checked = ok(run("check-mixed-operations", stdin=json.dumps(request)))
    assert checked["writable"] is False
    assert len(checked["steps"]) == 3
    write_request = {**request, "proposed_snapshot_id": checked["proposed_snapshot_id"],
                     "proposed_raw_sha256": checked["proposed_raw_sha256"],
                     "checked_step_raw_sha256": [step["raw_sha256"] for step in checked["steps"]],
                     "experimental_mixed_write": True}
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_MIXED_WRITE", "1")
    applied = ok(run("apply-mixed-checked", stdin=json.dumps(write_request)))
    assert len(insertion_phone.writes) == len(insertion_phone.backups()) == 1
    assert json.loads(insertion_phone.backups()[0].read_text()) == original
    assert insertion_phone.raw["ignored"] == [APP, "org.example.child"]
    ok(run("restore-checked", stdin=json.dumps(applied["recovery"])))
    assert insertion_phone.raw == original


@pytest.mark.parametrize("mutation", [
    lambda request: request.update(checked_step_raw_sha256=["0" * 64, request["proposed_raw_sha256"]]),
    lambda request: request.update(proposed_raw_sha256="0" * 64),
    lambda request: request["operations"][1].update(target_page=True),
    lambda request: request.update(checked_step_raw_sha256=[request["proposed_raw_sha256"]]),
])
def test_mixed_apply_rejects_tampering_before_backup(insertion_phone, monkeypatch, mutation):
    request = checked_mixed(device.parse_layout_state(insertion_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_MIXED_WRITE", "1")
    mutation(request)
    assert "Not written" in failed(run("apply-mixed-checked", stdin=json.dumps(request)))["error"]
    assert not insertion_phone.writes and not insertion_phone.backups()


def test_mixed_apply_rejects_inventory_drift_before_backup(insertion_phone, monkeypatch):
    request = checked_mixed(device.parse_layout_state(insertion_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_MIXED_WRITE", "1")
    inventory = device.read_installed_apps

    def drift(lockdown, layout):
        result = inventory(lockdown, layout)
        insertion_phone.raw["uniqueIdentifier"] = "drift during inventory"
        return result

    monkeypatch.setattr(device, "read_installed_apps", drift)
    assert "changed while reading" in failed(run("apply-mixed-checked", stdin=json.dumps(request)))["error"]
    assert not insertion_phone.writes and not insertion_phone.backups()


def test_mixed_apply_failed_journal_never_writes(insertion_phone, monkeypatch):
    request = checked_mixed(device.parse_layout_state(insertion_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_MIXED_WRITE", "1")
    monkeypatch.setattr(safety, "checked_recovery_journal", lambda *_: (_ for _ in ()).throw(OSError("unavailable")))
    assert "journal could not be saved" in failed(run("apply-mixed-checked", stdin=json.dumps(request)))["error"]
    assert not insertion_phone.writes and len(insertion_phone.backups()) == 1


def test_mixed_apply_readback_mismatch_leaves_recovery_candidate(insertion_phone, monkeypatch):
    request = checked_mixed(device.parse_layout_state(insertion_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_MIXED_WRITE", "1")

    def normalized(raw):
        changed = copy.deepcopy(raw)
        changed["uniqueIdentifier"] = "iOS normalized metadata"
        return changed

    insertion_phone.keep = normalized
    assert "verification failed" in failed(run("apply-mixed-checked", stdin=json.dumps(request)))["error"]
    assert len(insertion_phone.writes) == 1
    assert len(ok(run("pending-checked"))["records"]) == 1


def test_batch_apply_one_write_one_backup_journal_and_exact_restore(batch_phone, monkeypatch):
    original = copy.deepcopy(batch_phone.raw)
    request = checked_batch(device.parse_layout_state(original))
    assert "disabled" in failed(run("apply-library-batch-checked", stdin=json.dumps(request)))["error"]
    assert not batch_phone.writes and not batch_phone.backups()
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")
    assert "disabled" in failed(run("apply-library-batch-checked", stdin=json.dumps({
        **request, "experimental_library_write": False})))["error"]
    assert not batch_phone.writes and not batch_phone.backups()
    applied = ok(run("apply-library-batch-checked", stdin=json.dumps(request)))
    assert len(batch_phone.writes) == 1
    assert len(batch_phone.backups()) == 1
    assert json.loads(batch_phone.backups()[0].read_text()) == original
    assert applied["recovery"]["applied_raw_sha256"] == request["proposed_raw_sha256"]
    assert applied["journal"] == ok(run("pending-checked"))["records"][0]["journal"]
    assert batch_phone.raw["iconLists"][0][-2:] == [APP, "org.example.second"]
    ok(run("restore-checked", stdin=json.dumps(applied["recovery"])))
    assert batch_phone.raw == original


@pytest.mark.parametrize("change", [
    lambda request: request.update(checked_step_raw_sha256=["0" * 64, request["proposed_raw_sha256"]]),
    lambda request: request.update(proposed_raw_sha256="0" * 64),
    lambda request: request["insertions"][1].update(target_page=True),
])
def test_batch_apply_rejects_tampered_plan_without_write(batch_phone, monkeypatch, change):
    request = checked_batch(device.parse_layout_state(batch_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")
    change(request)
    assert "Not written" in failed(run("apply-library-batch-checked", stdin=json.dumps(request)))["error"]
    assert not batch_phone.writes and not batch_phone.backups()


def test_batch_apply_refuses_inventory_drift_before_backup(batch_phone, monkeypatch):
    request = checked_batch(device.parse_layout_state(batch_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")
    inventory = device.read_installed_apps

    def drift(lockdown, layout):
        result = inventory(lockdown, layout)
        batch_phone.raw["uniqueIdentifier"] = "drift during inventory"
        return result

    monkeypatch.setattr(device, "read_installed_apps", drift)
    assert "changed while reading" in failed(run("apply-library-batch-checked", stdin=json.dumps(request)))["error"]
    assert not batch_phone.writes and not batch_phone.backups()


def test_batch_apply_journal_failure_keeps_backup_without_write(batch_phone, monkeypatch):
    request = checked_batch(device.parse_layout_state(batch_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")

    def no_journal(*_args):
        raise OSError("journal unavailable")

    monkeypatch.setattr(safety, "checked_recovery_journal", no_journal)
    assert "journal could not be saved" in failed(run("apply-library-batch-checked", stdin=json.dumps(request)))["error"]
    assert not batch_phone.writes and len(batch_phone.backups()) == 1


def test_batch_apply_readback_mismatch_keeps_recovery_candidate(batch_phone, monkeypatch):
    request = checked_batch(device.parse_layout_state(batch_phone.raw))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")

    def normalized(raw):
        changed = copy.deepcopy(raw)
        changed["uniqueIdentifier"] = "iOS changed raw metadata"
        return changed

    batch_phone.keep = normalized
    assert "verification failed" in failed(run("apply-library-batch-checked", stdin=json.dumps(request)))["error"]
    assert len(batch_phone.writes) == 1
    assert len(ok(run("pending-checked"))["records"]) == 1


def test_batch_apply_lost_response_recovers_exact_original(batch_phone, monkeypatch):
    original = copy.deepcopy(batch_phone.raw)
    request = checked_batch(device.parse_layout_state(original))
    monkeypatch.setenv("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE", "1")
    original_output = cli._json_out

    def process_stopped_before_response(payload, *args, **kwargs):
        if payload.get("changed") and payload.get("journal"):
            raise SystemExit(137)
        return original_output(payload, *args, **kwargs)

    monkeypatch.setattr(cli, "_json_out", process_stopped_before_response)
    stopped = run("apply-library-batch-checked", stdin=json.dumps(request))
    assert stopped.exit_code == 137
    assert not stopped.stdout
    monkeypatch.setattr(cli, "_json_out", original_output)

    assert len(batch_phone.writes) == 1
    assert len(batch_phone.backups()) == 1
    assert json.loads(batch_phone.backups()[0].read_text()) == original
    records = ok(run("pending-checked"))["records"]
    assert len(records) == 1
    receipt = records[0]["recovery"]
    assert ok(run("check-recovery", stdin=json.dumps(receipt)))["eligible_for_restore_attempt"] is True
    assert len(batch_phone.writes) == 1
    ok(run("restore-checked", stdin=json.dumps(receipt)))
    assert len(batch_phone.writes) == 2
    assert batch_phone.raw == original


def test_batch_cli_rejects_bad_plan_before_connect_and_stale_state(monkeypatch):
    layout, _ = sample()
    monkeypatch.setattr(device, "connect", lambda: pytest.fail("invalid plan opened device"))
    request = {"insertions": [{"bundle_id": APP, "target_page": True}],
               "snapshot_id": cli._layout_signature(layout),
               "source_raw_sha256": cli._raw_state_fingerprint(layout)}
    result = CliRunner().invoke(cli.main, ["json", "check-library-insertions"], input=json.dumps(request))
    assert result.exit_code != 0
    monkeypatch.setattr(device, "connect", lambda: ("phone", object()))
    monkeypatch.setattr(device, "read_layout", lambda lockdown: layout)
    request["insertions"][0]["target_page"] = 0
    request["source_raw_sha256"] = "0" * 64
    result = CliRunner().invoke(cli.main, ["json", "check-library-insertions"], input=json.dumps(request))
    assert result.exit_code != 0
    assert "changed since the scan" in json.loads(result.stdout)["error"]
