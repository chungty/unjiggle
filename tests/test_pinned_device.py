"""A pinned iPhone: no command reaches another iPhone, or the pinned one over Wi-Fi.

The tests keep the device selection of pymobiledevice3 and give it a made-up device list.
A connection stops at the first byte, so nothing contacts a real iPhone.
"""

import hashlib
import json
import stat
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from unjiggle import cli, device, safety

TEST_PHONE, OTHER_PHONE = "00008150-000000000000001C", "00008140-000000000000002D"


class Reached(Exception):
    """The library tried to talk to this device."""


class Mux:
    def __init__(self, udid, connection_type):
        # usbmux gives the serial without the hyphen for some devices.
        self.serial, self.connection_type = udid.replace("-", ""), connection_type
        self.is_usb = connection_type == "USB"

    def matches_udid(self, udid):
        return udid.replace("-", "") == self.serial

    async def connect(self, *args, **kwargs):
        raise Reached(self.serial, self.connection_type)


@pytest.fixture
def mac(monkeypatch):
    """The devices that the Mac sees."""
    from pymobiledevice3 import usbmux

    mac = SimpleNamespace(devices=[])

    async def list_devices(*args, **kwargs):
        return list(mac.devices)

    monkeypatch.setattr(usbmux, "list_devices", list_devices)
    return mac


@pytest.fixture
def lockdown(monkeypatch, mac):
    """A lockdown connection that works, to the device that the library selects."""
    from pymobiledevice3 import lockdown, usbmux

    async def create(serial=None, connection_type=None):
        selected = await usbmux.select_device(serial, connection_type=connection_type)
        if selected is None:
            from pymobiledevice3.exceptions import NoDeviceConnectedError
            raise NoDeviceConnectedError()
        udid = TEST_PHONE if selected.matches_udid(TEST_PHONE) else OTHER_PHONE
        return SimpleNamespace(all_values={"DeviceName": "[b]My phone", "ProductType": "iPhone18,4",
                                           "ProductVersion": "27.0", "UniqueDeviceID": udid})

    monkeypatch.setattr(lockdown, "create_using_usbmux", create)


def pin(udid=TEST_PHONE):
    device.PIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    device.PIN_FILE.write_text(udid)


def cli_run(*args, **kwargs):
    return CliRunner().invoke(cli.main, list(args), **kwargs)


def test_without_a_pin_the_selection_stays_as_it_was(mac):
    mac.devices = [Mux(OTHER_PHONE, "Network")]
    with pytest.raises(Reached):
        device.connect()


def test_a_pin_reaches_only_the_pinned_iphone_over_usb(mac):
    pin()
    mac.devices = [Mux(OTHER_PHONE, "USB"), Mux(TEST_PHONE, "Network"), Mux(TEST_PHONE, "USB")]
    with pytest.raises(Reached) as reached:
        device.connect()
    assert reached.value.args == (TEST_PHONE.replace("-", ""), "USB")


@pytest.mark.parametrize("command", [
    ["restore", "BACKUP"], ["safety-test", "--write-roundtrip"], ["suggest"], ["json", "restore", "BACKUP"],
    ["json", "apply"], ["json", "apply-checked"], ["json", "restore-checked"], ["json", "inventory"], ["json", "scan"]])
@pytest.mark.parametrize("devices", [
    [], [Mux(OTHER_PHONE, "Network")], [Mux(OTHER_PHONE, "USB")], [Mux(TEST_PHONE, "Network")]])
def test_no_command_reaches_another_iphone(mac, monkeypatch, command, devices):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
    pin()
    mac.devices = devices
    safety.BACKUP_DIR.mkdir(parents=True)
    backup = safety.BACKUP_DIR / "layout-20261226-120000.json"
    backup.write_text(json.dumps([[], [{"bundleIdentifier": "com.example.app"}]]))
    digest = "a" * 64
    payload = {"operations": [{"action": "move_to_app_library", "bundle_ids": ["com.example.app"]}], "snapshot_id": "x",
               "source_raw_sha256": digest, "proposed_snapshot_id": "x", "proposed_raw_sha256": digest}
    if command[-1] == "restore-checked":
        source = device.parse_layout_state(json.loads(backup.read_text()))
        payload = {"backup": str(backup), "backup_sha256": hashlib.sha256(backup.read_bytes()).hexdigest(),
                   "source_raw_sha256": cli._raw_state_fingerprint(source), "applied_raw_sha256": digest,
                   "applied_snapshot_id": "x", "device_id_sha256": digest}
        safety.checked_recovery_journal(backup, payload)
    result = cli_run(*(str(backup) if arg == "BACKUP" else arg for arg in command),
                     input="y\n" if command[0] != "json" else json.dumps(payload))
    assert result.exit_code == 1, result.output
    assert "The pinned iPhone is not connected with a cable" in " ".join(result.output.split())
    assert TEST_PHONE not in result.output and TEST_PHONE.replace("-", "") not in result.output


def test_a_restore_says_why_it_did_not_run(mac, tmp_path):
    pin()
    mac.devices = [Mux(OTHER_PHONE, "Network")]
    backup = tmp_path / "backup.json"
    backup.write_text("[]")
    text = "The pinned iPhone is not connected with a cable. No other iPhone was used"
    for args in (["restore", str(backup)], ["json", "restore", str(backup)]):
        result = cli_run(*args)
        output = " ".join(result.output.split())
        assert result.exit_code == 1
        assert "No iPhone detected" in output and text in output
    assert json.loads(cli_run("json", "status").stdout) == {"connected": False}


def test_a_pin_that_cannot_be_read_stops_every_connection(mac):
    mac.devices = [Mux(TEST_PHONE, "USB")]
    pin("")
    with pytest.raises(device.PinnedDeviceError):
        device.connect()
    device.PIN_FILE.unlink()
    device.PIN_FILE.mkdir()
    with pytest.raises(device.PinnedDeviceError):
        device.connect()


def test_a_connection_to_a_wrong_iphone_is_refused(mac, lockdown, monkeypatch):
    """The identifier that the iPhone itself reports decides, not only the usbmux list."""
    pin()
    mac.devices = [Mux(TEST_PHONE, "USB")]
    assert device.connect()[1].udid == TEST_PHONE

    from pymobiledevice3 import lockdown as library

    async def other(**_):
        return SimpleNamespace(all_values={"UniqueDeviceID": OTHER_PHONE})

    monkeypatch.setattr(library, "create_using_usbmux", other)
    with pytest.raises(device.PinnedDeviceError, match="not the pinned iPhone"):
        device.connect()


def test_pin_and_unpin(mac, lockdown):
    mac.devices = [Mux(OTHER_PHONE, "Network"), Mux(TEST_PHONE, "USB")]
    result = cli_run("pin-device")
    assert result.exit_code == 0, result.output
    assert "Pinned: [b]My phone (iPhone18,4, iOS 27.0)" in result.output
    assert TEST_PHONE not in result.output
    assert device.PIN_FILE.read_text() == TEST_PHONE
    assert stat.S_IMODE(device.PIN_FILE.stat().st_mode) == 0o600
    assert [path.name for path in device.PIN_FILE.parent.iterdir()] == ["pinned-device"]

    # A second iPhone does not replace the pin.
    mac.devices = [Mux(OTHER_PHONE, "USB")]
    assert cli_run("pin-device").exit_code == 1
    assert device.PIN_FILE.read_text() == TEST_PHONE

    assert "Unpinned" in cli_run("unpin-device").output
    assert "No iPhone was pinned" in cli_run("unpin-device").output
    assert device.connect()[1].udid == OTHER_PHONE


@pytest.mark.parametrize("devices", [
    [], [Mux(TEST_PHONE, "Network")], [Mux(TEST_PHONE, "USB"), Mux(OTHER_PHONE, "USB")]])
def test_pin_needs_exactly_one_iphone_on_the_cable(mac, lockdown, devices):
    mac.devices = devices
    result = cli_run("pin-device")
    assert result.exit_code == 1
    assert "Not pinned" in result.output
    assert not device.PIN_FILE.exists()
