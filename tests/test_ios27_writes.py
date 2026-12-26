"""Every command that writes a layout, against an iPhone that behaves like iOS 27.

See tests/fake_ios27_springboard.py for where the behavior comes from. No device is used.
"""

import copy
import json

import pytest
from click.testing import CliRunner

from tests.fake_ios27_springboard import (
    LIBRARY_SYSTEM,
    LIBRARY_USER,
    LIBRARY_WIDGET_APP,
    OFFLOADED,
    ON_HOME_SCREEN,
    IOS27Phone,
    app,
    on_the_wire,
)
from unjiggle import cli, device, itunes, safety
from unjiggle.models import DeviceInfo

LIBRARY_ONLY = {LIBRARY_USER, LIBRARY_SYSTEM, LIBRARY_WIDGET_APP, OFFLOADED}
MOVE = {"action": "move_to_folder", "bundle_ids": ["com.example.news"], "folder_name": "Money"}
CREATE = {"action": "create_folder", "bundle_ids": ["com.example.chess", "com.example.radio"],
          "folder_name": "Fun"}
ARCHIVE = {"action": "move_to_app_library", "bundle_ids": ["com.example.radio"]}


def _use(phone, monkeypatch, tmp_path):
    info = DeviceInfo(name="Test iPhone", model="iPhone18,4",
                      ios_version=phone.all_values["ProductVersion"], udid="FAKE-UDID")
    monkeypatch.setattr(device, "connect", lambda: (phone, info))
    monkeypatch.setattr(itunes, "enrich_layout", lambda layout, progress_callback=None: {})
    monkeypatch.setattr(safety, "BACKUP_DIR", tmp_path / "backups")
    return phone


@pytest.fixture
def phone(monkeypatch, tmp_path):
    return _use(IOS27Phone(), monkeypatch, tmp_path)


def run(command, *args, payload=None):
    result = CliRunner().invoke(cli.main, ["json", command, *args],
                                input=json.dumps(payload) if payload is not None else None)
    return result.exit_code, json.loads(result.stdout)


def checked_apply(operation):
    _, scan = run("scan")
    code, check = run("check-operations",
                      payload={"operations": [operation], "snapshot_id": scan["snapshot_id"]})
    assert code == 0, check
    return run("apply-checked", payload={
        "operations": [operation], "snapshot_id": scan["snapshot_id"],
        **{key: check[key] for key in ("proposed_snapshot_id", "source_raw_sha256", "proposed_raw_sha256")},
    })


# --- Each write path -----------------------------------------------------------


@pytest.mark.parametrize("operation, folders", [(MOVE, ["Money"]), (CREATE, ["Money", "Fun"])])
def test_checked_apply_then_checked_restore_is_exact(phone, operation, folders):
    code, applied = checked_apply(operation)
    assert code == 0, applied
    assert sorted(phone.folder_names()) == sorted(folders)
    assert not phone.home_screen_ids() & LIBRARY_ONLY

    code, restored = run("restore-checked", payload=applied["recovery"])
    assert code == 0, restored
    assert phone.state == ON_HOME_SCREEN


def test_steps_can_be_undone_in_reverse_order(phone):
    receipts = []
    for operation in (MOVE, CREATE):
        code, applied = checked_apply(operation)
        assert code == 0, applied
        receipts.append(applied["recovery"])
    for receipt in reversed(receipts):
        code, restored = run("restore-checked", payload=receipt)
        assert code == 0, restored
    assert phone.state == ON_HOME_SCREEN


def test_interrupted_apply_recovers_from_its_journal(phone, monkeypatch):
    read, write = device.read_layout, device.write_layout

    def write_then_lose_the_cable(lockdown, state):
        write(lockdown, state)
        raise ConnectionError("cable")

    monkeypatch.setattr(device, "write_layout", write_then_lose_the_cable)
    code, _ = checked_apply(CREATE)
    assert code == 1
    monkeypatch.setattr(device, "write_layout", write)
    assert read(phone).raw != ON_HOME_SCREEN

    _, pending = run("pending-checked")
    code, restored = run("restore-checked", payload=pending["records"][0]["recovery"])
    assert code == 0, restored
    assert phone.state == ON_HOME_SCREEN


def test_apply_and_restore_do_not_bring_back_library_apps(phone):
    code, applied = run("apply", payload={"operations": [MOVE, CREATE]})
    assert code == 0, applied
    assert "ios_added" not in applied

    code, restored = run("restore", applied["backup"])
    assert code == 0, restored
    assert "ios_added" not in restored
    assert phone.state == ON_HOME_SCREEN


def test_interactive_restore_is_exact(phone, tmp_path):
    code, applied = run("apply", payload={"operations": [CREATE]})
    assert code == 0, applied
    result = CliRunner().invoke(cli.main, ["restore", applied["backup"]], input="y\n")
    assert result.exit_code == 0, result.output
    assert "Restore verified" in result.output
    assert phone.state == ON_HOME_SCREEN


def test_archived_app_stays_in_the_library_across_later_writes(phone):
    code, applied = run("apply", payload={"operations": [ARCHIVE]})
    assert code == 0, applied
    assert "com.example.radio" not in phone.home_screen_ids()
    code, applied = checked_apply(MOVE)
    assert code == 0, applied
    assert "com.example.radio" not in phone.home_screen_ids()


def test_writing_the_current_layout_changes_nothing(phone):
    """The report in issue 8: a write of the unchanged layout added pages of apps."""
    result = CliRunner().invoke(cli.main, ["safety-test", "--write-roundtrip"], input="y\n")
    assert result.exit_code == 0, result.output
    assert phone.state == ON_HOME_SCREEN


# --- What goes over the wire ---------------------------------------------------


def test_ios27_payload_is_a_dict_that_names_every_library_app(phone):
    device.write_layout(phone, device.read_layout(phone).raw)

    written = phone.written[0]
    assert set(written) == {"buttonBar", "iconLists", "ignored"}
    assert [written["buttonBar"], *written["iconLists"]] == on_the_wire(ON_HOME_SCREEN)
    assert set(written["ignored"]) == LIBRARY_ONLY
    assert len(written["ignored"]) == len(LIBRARY_ONLY)


def test_ios27_payload_marks_an_old_backup_folder_as_the_phone_does():
    state = [[], [{"displayName": "Old", "iconType": "folder", "iconLists": [[app("com.example.a")]]}]]
    before = copy.deepcopy(state)

    payload = device.icon_state_for_ios27(state, {"com.example.a"})

    assert payload["iconLists"][0][0] == {
        "displayName": "Old", "listType": "folder", "iconLists": [[app("com.example.a")]]}
    assert state == before


def test_ios27_payload_keeps_a_dict_state_and_its_ignored_apps():
    state = {"buttonBar": [app("com.example.a")], "iconLists": [], "other": 1,
             "ignored": ["com.example.kept", "com.example.a"]}

    payload = device.icon_state_for_ios27(state, {"com.example.a", "com.example.b"})

    assert payload == {"buttonBar": [app("com.example.a")], "iconLists": [], "other": 1,
                       "ignored": ["com.example.kept", "com.example.b"]}


@pytest.mark.parametrize("version", ["26.0", "26.4.1", "18.6", "15.0"])
def test_older_ios_gets_the_state_as_it_is(monkeypatch, tmp_path, version):
    phone = _use(IOS27Phone(version), monkeypatch, tmp_path)
    phone.lookup_fails = True  # The write does not ask for the installed apps.

    device.write_layout(phone, device.read_layout(phone).raw)

    assert phone.written == [on_the_wire(ON_HOME_SCREEN)]


# --- Nothing is sent when the payload would be incomplete ----------------------


def test_no_write_when_the_installed_apps_cannot_be_read(phone):
    phone.lookup_fails = True
    code, failure = checked_apply(MOVE)
    assert code == 1
    assert "No changes were sent to the phone" in failure["error"]
    assert phone.written == []


@pytest.mark.parametrize("version", ["Unknown", "", None])
def test_no_write_when_the_ios_version_is_unknown(phone, version):
    phone.all_values["ProductVersion"] = version
    with pytest.raises(RuntimeError, match="No changes were sent to the phone"):
        device.write_layout(phone, ON_HOME_SCREEN)
    assert phone.written == []
