"""iPhone device connection and layout reading via pymobiledevice3.

iOS 26 format: get_icon_state() returns a flat list of lists.
  - state[0] = dock items
  - state[1:] = home screen pages
  - Each item is a dict with bundleIdentifier, displayName, iconType, etc.
  - Folders have iconLists with nested app dicts
  - Widgets have elementType: "widget" or iconType: "custom"

iOS 27 reads the same way, but a write needs another form (see icon_state_for_ios27).
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Mapping

from unjiggle.models import (
    AppItem,
    DeviceInfo,
    FolderItem,
    HomeScreenLayout,
    LayoutItem,
    WidgetItem,
    WidgetSize,
)

_loop: asyncio.AbstractEventLoop | None = None


def _get_loop() -> asyncio.AbstractEventLoop:
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
        asyncio.set_event_loop(_loop)
    return _loop


def reset_connection():
    """Reset the event loop for a fresh connection."""
    global _loop
    if _loop and not _loop.is_closed():
        _loop.close()
    _loop = None


def _run(coro):
    return _get_loop().run_until_complete(coro)


# The identifier of the one iPhone that connect() may use (see pin_device). Without this
# file, connect() uses any iPhone.
PIN_FILE = Path.home() / ".unjiggle" / "pinned-device"


class PinnedDeviceError(RuntimeError):
    """The pinned iPhone is not there, or its pin cannot be read. No other iPhone is used."""


def _pinned_udid() -> str | None:
    """The identifier in PIN_FILE, or None without a pin. A pin that cannot be read stops
    the command, because it must never lead to another iPhone."""
    try:
        udid = PIN_FILE.read_text().strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as error:
        raise PinnedDeviceError("The pinned iPhone is unknown, because the pin file cannot be read") from error
    if not udid:
        raise PinnedDeviceError("The pinned iPhone is unknown, because the pin file is empty")
    return udid


def _same_udid(first: str, second: str) -> bool:
    """Newer identifiers have a hyphen, which usbmux can leave out."""
    return first.replace("-", "").lower() == second.replace("-", "").lower()


def connect() -> tuple:
    """Connect to an iPhone. Returns (lockdown_client, device_info).

    Without a pin, this is the first iPhone on USB, or one that the Mac sees over Wi-Fi
    when no iPhone is on USB. With a pin (see pin_device), it is only the pinned iPhone,
    and only over USB. Each service of the connection then uses the same iPhone and USB.
    """
    pinned = _pinned_udid()
    return _connect() if pinned is None else _connect_over_usb(pinned)


def _connect(**selection) -> tuple:
    from pymobiledevice3.lockdown import create_using_usbmux

    reset_connection()  # Fresh loop for each connect
    lockdown = _run(create_using_usbmux(**selection))
    info = DeviceInfo(
        name=lockdown.all_values.get("DeviceName", "Unknown"),
        model=lockdown.all_values.get("ProductType", "Unknown"),
        ios_version=lockdown.all_values.get("ProductVersion", "Unknown"),
        udid=str(lockdown.all_values.get("UniqueDeviceID", "Unknown")),
    )
    return lockdown, info


def _connect_over_usb(udid: str) -> tuple:
    from pymobiledevice3.exceptions import DeviceNotFoundError, NoDeviceConnectedError

    try:
        lockdown, info = _connect(serial=udid, connection_type="USB")
    except (DeviceNotFoundError, NoDeviceConnectedError):
        # The library's error holds the identifier, so it is not chained.
        raise PinnedDeviceError(
            "The pinned iPhone is not connected with a cable. No other iPhone was used"
        ) from None
    if not _same_udid(info.udid, udid):
        raise PinnedDeviceError("The connected iPhone is not the pinned iPhone. Nothing was read or changed")
    return lockdown, info


def pin_device() -> DeviceInfo:
    """Record the iPhone on USB as the only one that connect() may use, until unpin_device().

    The pin is for a session that must not reach another iPhone, for example when the cable
    comes out. It applies to every command and program that uses this package for this
    user. The identifier stays in PIN_FILE, which only this user can read. Raises
    PinnedDeviceError when another iPhone is already pinned, or when USB does not have
    exactly one iPhone.
    """
    from pymobiledevice3.usbmux import list_devices

    pinned = _pinned_udid()
    if pinned is not None:
        return _connect_over_usb(pinned)[1]
    reset_connection()
    serials = {device.serial for device in _run(list_devices()) if device.is_usb}
    if len(serials) != 1:
        raise PinnedDeviceError(
            f"{len(serials) or 'No'} iPhones are connected with a cable. Connect only the one to pin"
        )
    _, info = _connect_over_usb(serials.pop())
    PIN_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # A new file under another name, so that PIN_FILE never holds a part of the identifier.
    draft = PIN_FILE.with_name(f"{PIN_FILE.name}.{os.getpid()}")
    try:
        with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
            output.write(info.udid)
        os.replace(draft, PIN_FILE)
    finally:
        draft.unlink(missing_ok=True)
    return info


def unpin_device() -> bool:
    """Remove the pin. False when there was none."""
    try:
        PIN_FILE.unlink()
    except FileNotFoundError:
        return False
    return True


def is_widget_entry(raw_item) -> bool:
    """True for a widget or a Smart Stack entry of the icon state."""
    if not isinstance(raw_item, dict):
        return False
    return (
        raw_item.get("iconType") == "widget"
        or raw_item.get("elementType") == "widget"
        or (bool(raw_item.get("elements")) and raw_item.get("iconType") == "custom")
    )


def is_folder_entry(raw_item) -> bool:
    """True for a folder entry of the icon state.

    SpringBoard marks a folder with listType "folder" (older states use iconType
    "folder"). On iOS 26, widgets, Smart Stacks and some apps also have an
    "iconLists" key, often an empty list, so that key alone does not make a folder.
    An entry with no type and no identifier of its own is a folder only when its
    iconLists holds entries.
    """
    if not isinstance(raw_item, dict) or is_widget_entry(raw_item):
        return False
    if raw_item.get("listType") == "folder" or raw_item.get("iconType") == "folder":
        return True
    if raw_item.get("bundleIdentifier") or raw_item.get("displayIdentifier"):
        return False
    return any(raw_item.get("iconLists") or [])


def entry_app_id(raw_item) -> str | None:
    """The ID of an app entry: its bundleIdentifier, or for an icon that the phone
    shows without one (a pinned icon, see is_pinned_entry) its displayIdentifier.
    None for a widget, a folder or an entry that the parser does not show.

    The parser and the write path (layout_engine) find an app by this ID, so both
    see the same apps.
    """
    if isinstance(raw_item, str):
        return raw_item or None
    if not isinstance(raw_item, dict) or is_widget_entry(raw_item) or is_folder_entry(raw_item):
        return None
    bundle_id = raw_item.get("bundleIdentifier")
    if bundle_id:
        return bundle_id
    if raw_item.get("iconType") in (None, "app"):
        return raw_item.get("displayIdentifier") or None
    return None


def is_pinned_entry(raw_item) -> bool:
    """True for an icon that the parser shows as an app, but that has no
    bundleIdentifier (only a displayIdentifier): an icon that is not an App Store app,
    such as a web shortcut or an App Clip. The App Library cannot hold it, so the
    engine never moves or removes it (see models.AppItem.pinned)."""
    return (
        isinstance(raw_item, dict)
        and not raw_item.get("bundleIdentifier")
        and entry_app_id(raw_item) is not None
    )


def is_app_store_entry(raw_item) -> bool:
    """True for an app entry with a bundle ID: an App Store app (or an Apple app) that
    can go to the App Library. A widget, a folder, a pinned icon and an entry that the
    parser does not show are not."""
    return entry_app_id(raw_item) is not None and not is_pinned_entry(raw_item)


# Keys of a widget, a Smart Stack or a folder. The entry of an app icon has none of them.
_NOT_APP_KEYS = ("elementType", "elements", "listType", "containerBundleIdentifier", "widgetIdentifier", "gridSize")


def is_plain_app_entry(raw_item) -> bool:
    """True for an entry that is only the icon of an App Store app, as SpringBoard adds
    an app from the App Library: a bundle ID (the legacy format), or a dict with a
    bundleIdentifier, an iconType that is absent or "app", a displayIdentifier that is
    absent or the bundleIdentifier, no folder pages and no key of a widget or a folder.

    A widget, a folder, a pinned icon, a second icon of an app (its displayIdentifier
    is a UUID) and an entry of another type (for example iconType "custom") are not.
    """
    if isinstance(raw_item, str):
        return bool(raw_item)
    if not is_app_store_entry(raw_item):
        return False
    return (
        raw_item.get("iconType") in (None, "app")
        and raw_item.get("displayIdentifier") in (None, raw_item["bundleIdentifier"])
        and not raw_item.get("iconLists")
        and not any(key in raw_item for key in _NOT_APP_KEYS)
    )


def _parse_item(raw_item) -> LayoutItem | None:
    """Parse a single item from the iOS 26 icon state format."""
    if isinstance(raw_item, str):
        return LayoutItem(app=AppItem(bundle_id=raw_item, plain_entry=bool(raw_item)))

    if not isinstance(raw_item, dict):
        return None

    bundle_id = raw_item.get("bundleIdentifier", "")

    if is_widget_entry(raw_item):
        # A Smart Stack is a custom entry with an elements array of widgets.
        stack = raw_item.get("iconType") != "widget" and raw_item.get("elementType") != "widget"
        return LayoutItem(widget=WidgetItem(
            container_bundle_id="smartstack" if stack else raw_item.get("containerBundleIdentifier", bundle_id),
            grid_size=WidgetSize.parse(raw_item.get("gridSize")),
            raw=raw_item,
        ))

    if is_folder_entry(raw_item):
        folder_pages = []
        for folder_page in raw_item.get("iconLists", []):
            apps = []
            for entry in folder_page:
                app_id = entry_app_id(entry)
                if app_id:
                    name = entry.get("displayName") if isinstance(entry, dict) else None
                    apps.append(AppItem(
                        bundle_id=app_id,
                        display_name=name,
                        pinned=is_pinned_entry(entry),
                        plain_entry=is_plain_app_entry(entry),
                    ))
            folder_pages.append(apps)
        return LayoutItem(folder=FolderItem(
            display_name=raw_item.get("displayName", "Unnamed Folder"),
            pages=folder_pages,
            raw=raw_item,
        ))

    # An app (a dict on iOS 26). An icon with no bundleIdentifier is found by its
    # displayIdentifier: it takes a slot, and it is pinned (not an App Store app).
    app_id = entry_app_id(raw_item)
    if app_id:
        return LayoutItem(app=AppItem(
            bundle_id=app_id,
            display_name=raw_item.get("displayName"),
            pinned=is_pinned_entry(raw_item),
            plain_entry=is_plain_app_entry(raw_item),
        ))

    return None


def parse_layout_state(raw_state) -> HomeScreenLayout:
    """Parse a raw icon-state payload into a HomeScreenLayout."""
    # iOS 26 format: flat list of lists
    # state[0] = dock, state[1:] = pages
    if isinstance(raw_state, list):
        dock_raw = raw_state[0] if raw_state else []
        pages_raw = raw_state[1:] if len(raw_state) > 1 else []

        dock = []
        for item in dock_raw:
            parsed = _parse_item(item)
            if parsed:
                dock.append(parsed)

        pages = []
        for page_items in pages_raw:
            page = []
            for item in page_items:
                parsed = _parse_item(item)
                if parsed:
                    page.append(parsed)
            if page:
                pages.append(page)

        return HomeScreenLayout(dock=dock, pages=pages, ignored=[], raw=raw_state)

    # Legacy format (dict with buttonBar/iconLists/ignored keys)
    elif isinstance(raw_state, dict):
        dock = []
        for item in raw_state.get("buttonBar", []):
            parsed = _parse_item(item)
            if parsed:
                dock.append(parsed)

        pages = []
        for page_items in raw_state.get("iconLists", []):
            page = []
            for item in page_items:
                parsed = _parse_item(item)
                if parsed:
                    page.append(parsed)
            if page:
                pages.append(page)

        ignored = raw_state.get("ignored", [])
        return HomeScreenLayout(dock=dock, pages=pages, ignored=ignored, raw=raw_state)

    raise RuntimeError(f"Unexpected icon state format: {type(raw_state)}")


def layout_parse_integrity(layout: HomeScreenLayout) -> dict:
    """Report whether the parsed scan kept every raw page and icon entry.

    This checks structural preservation, not icon coordinates or whether the
    device will render an edited layout as predicted. An incomplete read must
    not be used as the basis for an exact visual preview.
    """
    raw = layout.raw
    if isinstance(raw, list):
        raw_dock, raw_pages = (raw[0] if raw else []), raw[1:]
    elif isinstance(raw, dict):
        raw_dock, raw_pages = raw.get("buttonBar"), raw.get("iconLists")
    else:
        raw_dock, raw_pages = None, None

    if not isinstance(raw_dock, list) or not isinstance(raw_pages, list):
        return {"structure_preserved": False, "raw_page_count": None,
                "unparsed_items": None, "dropped_empty_pages": None}

    raw_lists = [raw_dock, *raw_pages]
    if any(not isinstance(items, list) for items in raw_lists):
        return {"structure_preserved": False, "raw_page_count": len(raw_pages),
                "unparsed_items": None, "dropped_empty_pages": None}

    unparsed = sum(1 for items in raw_lists for item in items if _parse_item(item) is None)
    dropped_empty_pages = sum(not page for page in raw_pages)
    # A folder's iconLists are themselves pages. Account for unknown contents
    # without including a title or an app identifier in this diagnostic.
    for items in raw_lists:
        for item in items:
            if not is_folder_entry(item):
                continue
            folder_pages = item.get("iconLists")
            if not isinstance(folder_pages, list):
                unparsed += 1
                continue
            for page in folder_pages:
                if not isinstance(page, list):
                    unparsed += 1
                else:
                    unparsed += sum(entry_app_id(child) is None for child in page)

    return {
        "structure_preserved": not unparsed and not dropped_empty_pages,
        "raw_page_count": len(raw_pages),
        "unparsed_items": unparsed,
        "dropped_empty_pages": dropped_empty_pages,
    }


def read_layout(lockdown) -> HomeScreenLayout:
    """Read the current home screen layout from the connected device."""
    from pymobiledevice3.services.springboard import SpringBoardServicesService

    async def _read():
        async with SpringBoardServicesService(lockdown) as sbs:
            return await sbs.get_icon_state(format_version="2")

    raw_state = _run(_read())
    return parse_layout_state(raw_state)


@dataclass(frozen=True)
class InstalledApp:
    """An installation-proxy result; absence from the Home Screen is provisional."""

    bundle_id: str
    display_name: str | None
    on_home_screen: bool
    application_type: str | None


@dataclass(frozen=True)
class InstalledAppInventory:
    apps: tuple[InstalledApp, ...]
    # May include pinned shortcuts and apps omitted by installation proxy.
    unmatched_home_screen_ids: tuple[str, ...]
    # A confirmed placeholder remains unmatched and is never an install candidate.
    placeholder_home_screen_ids: tuple[str, ...] = ()


def reconcile_installed_apps(
    records: Mapping[str, dict], layout: HomeScreenLayout,
    placeholder_records: Mapping[str, dict] | None = None,
) -> InstalledAppInventory:
    """Reconcile read-only installed-app records with a Home Screen snapshot.

    Do not treat an unmatched ID as an uninstalled app: SpringBoard can expose
    shortcuts and managed icons that installation proxy does not return.
    """
    if not isinstance(records, Mapping) or not records:
        raise ValueError("Installed-app response is missing or empty")
    visible = set(layout.all_bundle_ids)
    apps = []
    for bundle_id, data in records.items():
        if not isinstance(bundle_id, str) or not bundle_id.strip() or not isinstance(data, dict):
            raise ValueError("Installed-app response contains an invalid entry")
        reported_id = data.get("CFBundleIdentifier")
        if reported_id is not None and reported_id != bundle_id:
            raise ValueError(f"Installed-app identifier does not match record key: {bundle_id}")
        name = data.get("CFBundleDisplayName") or data.get("CFBundleName")
        if name is not None and not isinstance(name, str):
            raise ValueError(f"Installed-app display name is invalid: {bundle_id}")
        app_type = data.get("ApplicationType")
        if app_type is not None and not isinstance(app_type, str):
            raise ValueError(f"Installed-app type is invalid: {bundle_id}")
        apps.append(InstalledApp(bundle_id, name, bundle_id in visible, app_type))
    apps.sort(key=lambda app: app.bundle_id)
    unmatched = visible - records.keys()
    confirmed_placeholders = []
    for bundle_id, data in (placeholder_records or {}).items():
        if bundle_id not in unmatched or not isinstance(data, dict):
            raise ValueError("Placeholder response contains an unexpected entry")
        if data.get("CFBundleIdentifier", bundle_id) != bundle_id:
            raise ValueError("Placeholder identifier does not match record key")
        marker = data.get("IsPlaceholder")
        if not isinstance(marker, bool):
            raise ValueError("Placeholder status is invalid")
        if marker:
            confirmed_placeholders.append(bundle_id)
    return InstalledAppInventory(
        apps=tuple(apps),
        unmatched_home_screen_ids=tuple(sorted(unmatched)),
        placeholder_home_screen_ids=tuple(sorted(confirmed_placeholders)),
    )


def read_installed_apps(lockdown, layout: HomeScreenLayout) -> InstalledAppInventory:
    """Read a provisional installed-app inventory without changing device state.

    An app absent from the supplied Home Screen snapshot is only a candidate for
    App Library: validate the actual inventory and icon on a device before use.
    """
    from pymobiledevice3.services.installation_proxy import InstallationProxyService

    async def _read():
        async with InstallationProxyService(lockdown) as service:
            records = await service.get_apps(application_type="Any")
            # Query only IDs that the ordinary inventory omitted. A placeholder
            # is an icon in the layout, not an installable App Library app.
            if not isinstance(records, Mapping) or not records:
                raise ValueError("Installed-app response is missing or empty")
            unmatched = sorted(set(layout.all_bundle_ids) - records.keys())
            placeholders = (
                await service.get_apps(
                    application_type="Any", bundle_identifiers=unmatched,
                    show_placeholders=True,
                ) if unmatched else {}
            )
            return records, placeholders

    records, placeholders = _run(_read())
    return reconcile_installed_apps(records, layout, placeholders)


# The first iOS version whose SpringBoard needs the form of icon_state_for_ios27().
# Older versions get the state in the form in which the phone gave it.
DICT_ICON_STATE_SINCE_IOS = 27


class WriteNotStarted(RuntimeError):
    """A write that stopped before the phone got anything. The layout is unchanged."""


def _ios_major(lockdown) -> int:
    """The iOS major version of the connected phone. The two forms of a write are not
    interchangeable, so an unknown version stops the write."""
    version = lockdown.all_values.get("ProductVersion")
    major = str(version or "").strip().split(".")[0]
    if not major.isdecimal():
        raise WriteNotStarted("The iOS version of the phone is unknown. No changes were sent to the phone")
    return int(major)


class _IOS27State(dict):
    """A result of icon_state_for_ios27(), which write_layout() sends as it is."""


def _mark_folder_for_ios27(item) -> None:
    """Give a folder of an old backup the key that iOS 27 writes and reads back."""
    if is_folder_entry(item):
        item["listType"] = "folder"
        if item.get("iconType") == "folder":
            del item["iconType"]


def read_back_on_ios27(state):
    """A copy of a list state as iOS 27 reads it back after a correct write: a folder of
    an old backup comes back with listType "folder" and without iconType "folder"."""
    state = copy.deepcopy(state)
    if isinstance(state, list):
        for page in state:
            for item in page:
                _mark_folder_for_ios27(item)
    return state


def icon_state_for_ios27(state, installed_ids) -> dict:
    """The dict form of an icon state that SpringBoard needs for a write on iOS 27.

    Reported and verified on iOS 27.0 by Lxxyx (chungty/unjiggle#4):

    - A list has no place for the App Library, so SpringBoard puts each app that the
      list leaves out back on the home screen. The dict names those apps in "ignored".
    - getIconState does not return "ignored", so it is made here: the ``installed_ids``
      that the state does not show in the dock, on a page or in a folder. System apps
      count too. A widget does not show its app.
    - SpringBoard drops a folder with iconType "folder". It needs listType "folder".

    The result is only for the write. The phone reads back as a list, so callers compare
    the read-back with ``state``. An app installed after a backup was made is not in that
    backup, so a restore leaves the app in the App Library.
    """
    if isinstance(state, dict):
        payload = _IOS27State(copy.deepcopy(state))
    elif isinstance(state, list):
        payload = _IOS27State({"buttonBar": copy.deepcopy(state[0]) if state else [], "iconLists": copy.deepcopy(state[1:])})
    else:
        raise TypeError(f"Unexpected icon state format: {type(state)}")
    payload.setdefault("buttonBar", [])
    payload.setdefault("iconLists", [])

    for page in [payload["buttonBar"], *payload["iconLists"]]:
        for item in page:
            _mark_folder_for_ios27(item)

    shown = set(parse_layout_state(payload).all_bundle_ids)
    hidden = [*payload.get("ignored", []), *sorted(installed_ids)]
    payload["ignored"] = [app_id for app_id in dict.fromkeys(hidden) if app_id not in shown]
    return payload


def installed_apps_for_write(
    lockdown, current: HomeScreenLayout | None = None, *, restoring: bool = False,
) -> frozenset[str] | None:
    """The installed apps that a write needs on iOS 27 and later, or None when the phone
    takes the state as it is (iOS 26 and older, where nothing is read).

    The result has the IDs of the User and System apps, with placeholders: the icons of
    offloaded apps, which SpringBoard can also put back on the home screen.

    Call this before the last read of the layout. The lookup takes time, and a change
    that the owner makes in that time must not be overwritten.

    Raises WriteNotStarted when the apps cannot be read. For a new layout, it also raises
    when the answer is not complete: ``current`` shows the plain icon of an app that the
    phone did not list, as an app or as a placeholder. Such an answer can also omit App
    Library apps, and SpringBoard would put those on the home screen. A pinned icon and
    a second icon of an app do not count. An answer that omits only App Library apps
    cannot be seen here. The read-back check after the write finds that case.

    ``restoring`` is True for a write that puts a backup back. This check must not block
    the way back, so the result then has each plain app that ``current`` shows, listed or
    not. An app that the backup does not have goes to the App Library.
    """
    if _ios_major(lockdown) < DICT_ICON_STATE_SINCE_IOS:
        return None

    from pymobiledevice3.services.installation_proxy import InstallationProxyService

    async def _read():
        async with InstallationProxyService(lockdown) as service:
            return [
                await service.get_apps(application_type="Any"),
                await service.get_apps(application_type="Any", show_placeholders=True),
            ]

    listed = {}
    try:
        for records in _run(_read()):
            if not isinstance(records, Mapping) or not records:
                raise ValueError("Installed-app response is missing or empty")
            listed.update(records)
        installed = frozenset(
            bundle_id for bundle_id, data in listed.items()
            if data.get("ApplicationType") in (None, "User", "System")
        )
    except Exception as error:
        raise WriteNotStarted(
            f"The installed apps could not be read: {error}. No changes were sent to the phone"
        ) from error

    shown = {} if current is None else {
        app.bundle_id: app.display_name or app.bundle_id for app in _shown_apps(current) if app.plain_entry
    }
    if restoring:
        return installed | shown.keys()
    # An app of any type counts as listed, also one that never goes to the App Library.
    missing = sorted(shown.keys() - listed.keys())
    if missing:
        names = ", ".join(f"{shown[b]} ({b})" if shown[b] != b else b for b in missing[:3])
        raise WriteNotStarted(
            f"The home screen shows {names}{' and others' if len(missing) > 3 else ''}, but the phone's list of"
            " installed apps does not have it. With an incomplete list, iOS can put App Library apps on the home"
            " screen. No changes were sent to the phone. Try again. If you see this again for the same icon, a"
            " company or school can manage it. Then remove that icon from the home screen before a new layout."
            " You can still restore a backup"
        )
    return installed


def _shown_apps(layout: HomeScreenLayout) -> list[AppItem]:
    """Each app icon in the dock, on a page and in a folder."""
    apps = []
    for item in [*layout.dock, *(item for page in layout.pages for item in page)]:
        if item.app:
            apps.append(item.app)
        elif item.folder:
            apps.extend(app for page in item.folder.pages for app in page)
    return apps


def apps_taken_off(before: HomeScreenLayout, after: HomeScreenLayout) -> list[dict]:
    """The icons that ``before`` shows and ``after`` does not, as [{"bundle_id", "name"}].

    A pinned icon (is_pinned_entry), such as a web shortcut, also has
    "in_app_library": False, because the App Library cannot hold it.
    """
    shown = set(after.all_bundle_ids)
    taken_off: dict[str, dict] = {}
    for app in _shown_apps(before):
        if app.bundle_id in shown or (app.bundle_id in taken_off and app.pinned):
            continue
        entry = {"bundle_id": app.bundle_id, "name": app.display_name or app.bundle_id.split(".")[-1]}
        taken_off[app.bundle_id] = {**entry, "in_app_library": False} if app.pinned else entry
    return list(taken_off.values())


def state_for_write(state, installed: frozenset[str] | None):
    """The form of ``state`` that write_layout() sends. ``installed`` is the result of
    installed_apps_for_write(): None gives ``state`` itself."""
    return state if installed is None else icon_state_for_ios27(state, installed)


def write_layout(lockdown, state) -> None:
    """Write a layout state back to the device.

    On iOS 27 and later, the phone gets the form of icon_state_for_ios27(). A caller
    prepares that form with state_for_write(). A state that is not prepared is prepared
    here, so no caller can send a list to iOS 27.
    """
    from pymobiledevice3.services.springboard import SpringBoardServicesService

    if not isinstance(state, _IOS27State):
        state = state_for_write(state, installed_apps_for_write(lockdown))

    async def _write():
        async with SpringBoardServicesService(lockdown) as sbs:
            await sbs.set_icon_state(state)

    _run(_write())


def fetch_icon(lockdown, bundle_id: str) -> bytes | None:
    """Fetch an app icon as PNG bytes from the device."""
    from pymobiledevice3.services.springboard import SpringBoardServicesService

    async def _fetch():
        async with SpringBoardServicesService(lockdown) as sbs:
            return await sbs.get_icon_pngdata(bundle_id)

    return _run(_fetch())


def backup_layout(layout: HomeScreenLayout, path: Path) -> None:
    """Save the raw layout state to a JSON file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(layout.raw, indent=2, default=str))


def restore_layout_from_file(path: Path):
    """Load a raw layout state from a JSON backup file.

    A backup is the icon state as json.dumps(default=str) writes it
    (safety.verified_backup), so each date that the phone gave (the iconModDate of an
    app) is text in the file, such as "2026-09-23 19:06:58.692950". Each such text
    becomes a datetime again (see dates_from_backup), so that a restore writes the same
    types that the phone gave, as a write of `json apply` does.
    """
    return dates_from_backup(json.loads(path.read_text()))


# The keys of the icon state that hold a date. JSON has no date type, so a backup
# holds each one as text.
_DATE_KEYS = frozenset({"iconModDate"})


def dates_from_backup(value):
    """A copy of a raw state from a backup file, with each iconModDate text that is an
    ISO date changed back to a datetime. Other values stay as they are."""
    if isinstance(value, list):
        return [dates_from_backup(item) for item in value]
    if isinstance(value, dict):
        restored = {}
        for key, item in value.items():
            if key in _DATE_KEYS and isinstance(item, str):
                try:
                    item = datetime.fromisoformat(item)
                except ValueError:
                    pass
            else:
                item = dates_from_backup(item)
            restored[key] = item
        return restored
    return value


# Keep old name as alias for tests
_parse_layout_item = _parse_item
