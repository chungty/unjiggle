"""An in-memory iPhone that treats a layout write as iOS 27 does.

It sits below pymobiledevice3: the tests use the real SpringBoard and
installation-proxy clients and their plist encoding. The behavior comes from two
public reports, https://github.com/chungty/unjiggle/pull/4 (verified on iOS 27.0) and
https://github.com/chungty/unjiggle/issues/8:

- getIconState returns a list and says nothing about the App Library.
- setIconState drops a folder that has no listType "folder".
- setIconState puts each installed app on the Home Screen when the written state
  neither shows it nor names it in "ignored". A list has no "ignored", so a list brings
  back every app that is only in the App Library, offloaded apps included.

One assumption is not in the reports: the phone keeps its own iconModDate for each app
and does not take the date of the write. The write is an XML plist, which has no
fractions of a second, so the date that the phone gave cannot arrive unchanged.

It is a model of those reports. It cannot establish what a real iPhone does.
"""

from __future__ import annotations

import copy
import plistlib
import struct
from datetime import datetime

from unjiggle.device import is_folder_entry, parse_layout_state

SPRINGBOARD = "com.apple.springboardservices.shim.remote"
INSTALLATION_PROXY = "com.apple.mobile.installation_proxy.shim.remote"


ICON_DATE = datetime(2026, 10, 1, 9, 30, 0, 123456)


def app(bundle_id: str) -> dict:
    return {
        "bundleIdentifier": bundle_id,
        "displayIdentifier": bundle_id,
        "displayName": bundle_id.rsplit(".", 1)[-1].title(),
        "iconModDate": ICON_DATE,
    }


def folder(name: str, *bundle_ids: str) -> dict:
    return {"displayName": name, "listType": "folder", "iconLists": [[app(b) for b in bundle_ids]]}


ON_HOME_SCREEN = [
    [app("com.apple.mobilephone")],
    [
        {"iconType": "custom", "gridSize": "small", "displayIdentifier": "W-1", "elements": [
            {"elementType": "widget", "containerBundleIdentifier": "com.apple.weather"},
        ]},
        folder("Money", "com.example.bank"),
        app("com.example.news"),
        app("com.example.chess"),
    ],
    [app("com.example.radio"), app("com.apple.Maps")],
]

# Apps that are only in the App Library. The Weather widget is on page 1, but the
# Weather app is not.
LIBRARY_USER = "com.example.hidden"
LIBRARY_SYSTEM = "com.apple.tips"
LIBRARY_WIDGET_APP = "com.apple.weather"
OFFLOADED = "com.example.offloaded"

INSTALLED = {
    **{b: {"CFBundleIdentifier": b, "ApplicationType": "User"} for b in (
        "com.example.bank", "com.example.news", "com.example.chess", "com.example.radio", LIBRARY_USER)},
    **{b: {"CFBundleIdentifier": b, "ApplicationType": "System"} for b in (
        "com.apple.mobilephone", "com.apple.Maps", LIBRARY_SYSTEM, LIBRARY_WIDGET_APP)},
    "com.apple.internal.helper": {
        "CFBundleIdentifier": "com.apple.internal.helper", "ApplicationType": "Internal"},
}
PLACEHOLDERS = {
    OFFLOADED: {"CFBundleIdentifier": OFFLOADED, "ApplicationType": "User", "IsPlaceholder": True},
}


class IOS27Phone:
    """The lockdown client of the fake phone, and its state."""

    def __init__(self, version: str = "27.0"):
        self.all_values = {
            "DeviceName": "Test iPhone", "ProductType": "iPhone18,4",
            "ProductVersion": version, "UniqueDeviceID": "FAKE-UDID",
        }
        self.state = copy.deepcopy(ON_HOME_SCREEN)
        self.installed = copy.deepcopy(INSTALLED)
        self.placeholders = copy.deepcopy(PLACEHOLDERS)
        self.lookup_fails = False
        self.lookup_omits: set[str] = set()
        self.during_lookup = lambda: None  # What the owner does while the apps are read.
        self.written: list = []

    async def start_lockdown_service(self, name, *, include_escrow_bag=False):
        return {SPRINGBOARD: _SpringBoard, INSTALLATION_PROXY: _InstallationProxy}[name](self)

    def install(self, bundle_id: str) -> None:
        """The owner installs an app, and its icon lands on the last page."""
        self.installed[bundle_id] = {"CFBundleIdentifier": bundle_id, "ApplicationType": "User"}
        self.state[-1].append(app(bundle_id))

    def home_screen_ids(self) -> set[str]:
        return set(parse_layout_state(copy.deepcopy(self.state)).all_bundle_ids)

    def folder_names(self) -> list[str]:
        return [f.display_name for f in parse_layout_state(copy.deepcopy(self.state)).all_folders()]

    def set_icon_state(self, written) -> None:
        self.written.append(copy.deepcopy(written))
        if isinstance(written, dict):
            pages, ignored = [written["buttonBar"], *written["iconLists"]], set(written.get("ignored", []))
        else:
            pages, ignored = written, set()
        self.state = [[item for item in page if not self._drops(item)] for page in pages]
        kept = self.home_screen_ids()
        returned = [
            b for b, record in {**self.installed, **self.placeholders}.items()
            if record["ApplicationType"] in ("User", "System") and b not in kept and b not in ignored
        ]
        if returned:
            self.state.append([app(b) for b in returned])
        for page in self.state:
            for item in page:
                for entry in (item, *(e for inner in item.get("iconLists", []) for e in inner)):
                    if "iconModDate" in entry:
                        entry["iconModDate"] = ICON_DATE

    @staticmethod
    def _drops(item) -> bool:
        return is_folder_entry(item) and item.get("listType") != "folder"


class _SpringBoard:
    def __init__(self, phone: IOS27Phone):
        self.phone = phone

    async def send_recv_plist(self, request):
        assert request == {"command": "getIconState", "formatVersion": "2"}
        return _in_key_order(self.phone.state)

    async def send_recv_prefixed(self, data):
        assert struct.unpack(">L", data[:4])[0] == len(data) - 4
        request = plistlib.loads(data[4:])
        assert request["command"] == "setIconState"
        self.phone.set_icon_state(request["iconState"])
        return b""

    async def close(self):
        pass


class _InstallationProxy:
    def __init__(self, phone: IOS27Phone):
        self.phone = phone
        self.options: dict = {}

    async def send_plist(self, request):
        assert request["Command"] == "Lookup"
        self.options = request["ClientOptions"]

    async def recv_plist(self):
        self.phone.during_lookup()
        if self.phone.lookup_fails:
            return {}
        records = dict(self.phone.installed)
        if self.options.get("ShowPlaceholders"):
            records.update(self.phone.placeholders)
        records = {b: r for b, r in records.items() if b not in self.phone.lookup_omits}
        wanted = self.options.get("BundleIDs")
        return {"LookupResult": {b: r for b, r in records.items() if wanted is None or b in wanted}}

    async def close(self):
        pass


def _in_key_order(value):
    """A copy with the keys of each dict in one fixed order: the phone encodes its own
    state at each read, so the order does not depend on the write."""
    if isinstance(value, list):
        return [_in_key_order(item) for item in value]
    if isinstance(value, dict):
        return {key: _in_key_order(value[key]) for key in sorted(value)}
    return value


def on_the_wire(state):
    """The state as it arrives at the phone: an XML plist, with dates in whole seconds."""
    return plistlib.loads(plistlib.dumps(state))
