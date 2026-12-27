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


def _no_lookup(phone):
    phone.lookup_fails = True


def _lookup_without_a_home_screen_app(phone):
    phone.lookup_omits = {"com.example.bank"}  # In a folder.


@pytest.mark.parametrize("break_lookup", [_no_lookup, _lookup_without_a_home_screen_app])
def test_no_write_no_backup_and_no_journal_when_the_installed_apps_are_not_complete(phone, break_lookup):
    backup = safety.verified_backup(phone, device.read_layout(phone))
    code, applied = checked_apply(MOVE)
    assert code == 0, applied
    files, written = sorted(safety.BACKUP_DIR.iterdir()), len(phone.written)
    break_lookup(phone)

    refused = [checked_apply(CREATE), run("apply", payload={"operations": [CREATE]})]
    if phone.lookup_fails:
        refused += [run("restore-checked", payload=applied["recovery"]), run("restore", str(backup))]
    for code, failure in refused:
        assert code == 1
        assert "No changes were sent to the phone" in failure["error"]
        assert "backup" not in failure and "journal" not in failure
    assert len(phone.written) == written
    assert sorted(safety.BACKUP_DIR.iterdir()) == files


@pytest.mark.parametrize("break_lookup, command", [
    (_no_lookup, "restore"), (_no_lookup, "safety-test"), (_lookup_without_a_home_screen_app, "safety-test")])
def test_the_text_commands_say_that_the_phone_did_not_change(phone, break_lookup, command):
    backup = safety.verified_backup(phone, device.read_layout(phone))
    break_lookup(phone)
    for args in ([command, str(backup) if command == "restore" else "--write-roundtrip"],):
        result = CliRunner().invoke(cli.main, args, input="y\n")
        assert result.exit_code == 1
        assert "No changes were sent to the phone" in result.output
        assert "may have changed" not in result.output
    assert phone.written == []


def test_icons_that_the_lookup_can_omit_do_not_stop_a_write(phone):
    """An offloaded app (only a placeholder), a web shortcut and a second icon."""
    phone.state[1] += [
        app(OFFLOADED),
        {"displayIdentifier": "0123ABCD", "displayName": "Shortcut"},
        {**app("com.example.clip"), "displayIdentifier": "6D1B2C4E-0000-4000-8000-000000000000"},
    ]
    code, applied = checked_apply(MOVE)
    assert code == 0, applied


# --- An incomplete lookup that only the read-back can find ---------------------


def test_apply_fails_when_ios_adds_a_library_app(phone):
    phone.lookup_omits = {LIBRARY_USER}
    code, failure = run("apply", payload={"operations": [MOVE]})
    assert code == 1
    assert [added["bundle_id"] for added in failure["ios_added"]] == [LIBRARY_USER]
    assert "App Library" in failure["error"] and failure["backup"] in failure["error"]

    # The home screen now shows the app that the lookup still omits. Undo must work.
    code, restored = run("restore", failure["backup"])
    assert code == 0, restored
    assert [app["bundle_id"] for app in restored["taken_off_home_screen"]] == [LIBRARY_USER]
    assert phone.state == ON_HOME_SCREEN


def test_the_text_restore_goes_back_after_a_write_that_added_an_app(phone):
    """The way back to the first layout after a test session: `unjiggle restore`, with a
    lookup that never lists one app."""
    first = safety.verified_backup(phone, device.read_layout(phone))
    phone.lookup_omits = {LIBRARY_USER}
    code, _ = run("apply", payload={"operations": [MOVE]})
    assert code == 1 and LIBRARY_USER in phone.home_screen_ids()

    result = CliRunner().invoke(cli.main, ["restore", str(first)])
    assert result.exit_code == 0, result.output
    assert "Restore verified" in result.output and "Hidden" in result.output
    assert phone.state == ON_HOME_SCREEN


MANAGED = "com.example.managed"


@pytest.mark.parametrize("in_backup", [True, False])
def test_a_managed_icon_stops_a_new_layout_and_never_a_restore(phone, in_backup):
    """An icon that the phone never lists as an app."""
    code, applied = checked_apply(CREATE)
    assert code == 0, applied
    before = safety.verified_backup(phone, device.read_layout(phone))
    phone.state[-1].append(app(MANAGED))
    with_icon = safety.verified_backup(phone, device.read_layout(phone))
    written = len(phone.written)

    for code, refused in (checked_apply(MOVE), run("apply", payload={"operations": [MOVE]})):
        assert code == 1
        for text in (f"Managed ({MANAGED})", "No changes were sent to the phone", "company or school",
                     "You can still restore a backup"):
            assert text in refused["error"]
    assert len(phone.written) == written

    phone.state[1].reverse()
    backup = with_icon if in_backup else before
    code, restored = run("restore", str(backup))
    assert code == 0, restored
    assert (MANAGED in phone.home_screen_ids()) is in_backup
    assert [a["bundle_id"] for a in restored.get("taken_off_home_screen", [])] == ([] if in_backup else [MANAGED])
    result = CliRunner().invoke(cli.main, ["restore", str(backup)])
    assert result.exit_code == 0, result.output


def test_a_checked_restore_goes_back_when_the_lookup_omits_a_shown_app(phone):
    code, applied = checked_apply(MOVE)
    assert code == 0, applied
    _lookup_without_a_home_screen_app(phone)
    code, restored = run("restore-checked", payload=applied["recovery"])
    assert code == 0, restored
    assert phone.state == ON_HOME_SCREEN


def test_restore_fails_when_ios_adds_a_library_app(phone):
    code, applied = run("apply", payload={"operations": [MOVE]})
    assert code == 0, applied
    phone.lookup_omits = {LIBRARY_USER}
    code, failure = run("restore", applied["backup"])
    assert code == 1
    assert [added["bundle_id"] for added in failure["ios_added"]] == [LIBRARY_USER]
    assert failure["undo_backup"] in failure["error"]
    assert "taken_off_home_screen" not in failure


@pytest.mark.parametrize("ios_adds_an_app", [True, False])
def test_a_failed_restore_names_the_apps_that_it_took_off(phone, monkeypatch, ios_adds_an_app):
    """The phone has a new app that the backup does not have. The restore takes it off, and
    fails: iOS adds another app, or loses an app of the backup."""
    backup = safety.verified_backup(phone, device.read_layout(phone))
    if ios_adds_an_app:
        phone.lookup_omits = {LIBRARY_USER}
    else:
        write = device.write_layout

        def write_and_lose_an_app(lockdown, state):
            write(lockdown, state)
            phone.state = [[i for i in page if i.get("bundleIdentifier") != "com.example.chess"] for page in phone.state]

        monkeypatch.setattr(device, "write_layout", write_and_lose_an_app)

    phone.install("com.example.fresh")
    code, failure = run("restore", str(backup))
    assert code == 1
    names = [entry["name"] for entry in failure["taken_off_home_screen"]]
    assert sorted(names) == (["Fresh"] if ios_adds_an_app else ["Chess", "Fresh"])
    assert ("ios_added" in failure) is ios_adds_an_app
    assert "took it off the home screen: Fresh." in failure["error"]
    assert ("The backup has these icons, but they are gone from the home screen: Chess." in failure["error"]) is not ios_adds_an_app
    assert failure["undo_backup"] in failure["error"]

    phone.state = copy.deepcopy(ON_HOME_SCREEN)
    phone.state[-1].append(app("com.example.fresh"))
    result = CliRunner().invoke(cli.main, ["restore", str(backup)])
    assert result.exit_code == 1
    assert "took it off the home screen: Fresh." in result.output


def test_the_text_apply_fails_when_ios_adds_a_library_app(phone, monkeypatch):
    from types import SimpleNamespace

    from unjiggle import analyzer

    observation = SimpleNamespace(operations=[analyzer.LayoutOperation(**MOVE)])
    phone.lookup_omits = {LIBRARY_USER}
    monkeypatch.setattr(analyzer, "analyze", lambda *args, **kwargs: SimpleNamespace(
        observations=[observation], personality=None))
    result = CliRunner().invoke(cli.main, ["suggest", "--api-key", "x", "--apply-all"], input="y\n")
    assert "Write verification failed" in result.output, result.output
    assert "Done!" not in result.output


# --- The layout changes during the lookup --------------------------------------


@pytest.mark.parametrize("command", ["apply", "apply-checked", "restore", "restore-checked", "text restore",
                                     "round trip"])
def test_a_move_during_the_lookup_is_not_overwritten(phone, command):
    backup = safety.verified_backup(phone, device.read_layout(phone))
    code, applied = checked_apply(CREATE)
    assert code == 0, applied
    written = len(phone.written)

    def move_an_icon():
        phone.during_lookup = lambda: None
        phone.state[1].reverse()

    phone.during_lookup = move_an_icon
    text = {"text restore": ["restore", str(backup)], "round trip": ["safety-test", "--write-roundtrip"]}
    if command in text:
        code = CliRunner().invoke(cli.main, text[command], input="y\n").exit_code
    elif command == "apply-checked":
        code, _ = checked_apply(MOVE)
    else:
        args = [str(backup)] if command == "restore" else []
        payload = {"apply": {"operations": [MOVE]}, "restore-checked": applied["recovery"]}.get(command)
        code, _ = run(command, *args, payload=payload)
    assert code == 1
    assert len(phone.written) == written


# --- A restore of a backup that is older than an app or than iOS 27 ------------


def test_restore_names_the_apps_that_it_takes_off_the_home_screen(phone):
    backup = safety.verified_backup(phone, device.read_layout(phone))
    phone.install("com.example.fresh")

    code, restored = run("restore", str(backup))
    assert code == 0, restored
    assert restored["taken_off_home_screen"] == [{"bundle_id": "com.example.fresh", "name": "Fresh"}]
    assert phone.state == ON_HOME_SCREEN

    phone.state[-1].append(app("com.example.fresh"))
    result = CliRunner().invoke(cli.main, ["restore", str(backup)], input="y\n")
    assert result.exit_code == 0, result.output
    assert "Restore verified" in result.output and "Fresh" in result.output

    code, restored = run("restore", str(backup))
    assert code == 0, restored
    assert "taken_off_home_screen" not in restored


def test_restore_does_not_say_that_a_web_shortcut_is_in_the_app_library(phone):
    backup = safety.verified_backup(phone, device.read_layout(phone))
    shortcut = {"displayIdentifier": "0123ABCD", "displayName": "Recipes"}
    phone.state[-1].append(shortcut)
    code, restored = run("restore", str(backup))
    assert code == 0, restored
    [entry] = restored["taken_off_home_screen"]
    assert entry["name"] == "Recipes" and entry["in_app_library"] is False

    # A second icon of an app is not a shortcut: its app stays in the App Library.
    phone.state[-1].append({**app(LIBRARY_USER), "displayIdentifier": "6D1B2C4E-0000-4000-8000-000000000000"})
    code, restored = run("restore", str(backup))
    assert code == 0, restored
    assert restored["taken_off_home_screen"] == [{"bundle_id": LIBRARY_USER, "name": "Hidden"}]

    phone.state[-1].append(shortcut)
    result = CliRunner().invoke(cli.main, ["restore", str(backup)])
    assert "The App Library cannot hold Recipes" in result.output, result.output
    assert "still in the App Library" not in result.output


def test_restore_of_an_old_folder_backup_is_verified(phone, tmp_path):
    old = copy.deepcopy(ON_HOME_SCREEN)
    for item in old[1]:
        if item.get("listType") == "folder":
            del item["listType"]
            item["iconType"] = "folder"
    backup = tmp_path / "old.json"
    backup.write_text(json.dumps(old, default=str))

    result = CliRunner().invoke(cli.main, ["restore", str(backup)], input="y\n")
    assert result.exit_code == 0, result.output
    assert "Restore verified" in result.output

    code, restored = run("restore", str(backup))
    assert code == 0, restored
    assert phone.state == ON_HOME_SCREEN


@pytest.mark.parametrize("version", ["Unknown", "", None])
def test_no_write_when_the_ios_version_is_unknown(phone, version):
    phone.all_values["ProductVersion"] = version
    with pytest.raises(RuntimeError, match="No changes were sent to the phone"):
        device.write_layout(phone, ON_HOME_SCREEN)
    assert phone.written == []
