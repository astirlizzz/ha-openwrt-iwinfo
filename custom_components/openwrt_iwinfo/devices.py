"""Persistent logical devices. MAC addresses are membership, never mutable IDs."""

import re
from uuid import uuid4

DEFAULT_INTERVAL = 15


def settings(entry):
    """Read a v0.1 entry without changing its data or its existing entity IDs."""
    options = entry.options
    if "devices" in options:
        devices = options["devices"]
    else:
        # Preserve each original MAC as an opaque historical key forever.
        devices = {mac: {"macs": [mac]} for mac in entry.data["clients"]}
    return {
        "devices": devices,
        "away_delay": options.get("away_delay", entry.data.get("away_delay", 300)),
        "interval": options.get("interval", DEFAULT_INTERVAL),
    }


def new_device(macs, names):
    return uuid4().hex, {"macs": sorted(macs), "names": selected_names(macs, names)}


def selected_names(macs, names):
    return {mac: names[mac] for mac in sorted(macs) if mac in names}


def device_name(device):
    names = device.get("names", {})
    return next((names[m] for m in device["macs"] if m in names), device["macs"][0])


def members(devices, identifier, checked, manual):
    """Validate the complete next set before any changes become visible."""
    result = set(checked)
    for item in manual.split(","):
        if item.strip():
            address = item.strip().lower()
            if not re.fullmatch(r"[0-9a-f]{2}([:-])[0-9a-f]{2}(?:\1[0-9a-f]{2}){4}", address):
                raise ValueError("invalid_mac")
            result.add(address.replace("-", ":"))
    if not result:
        raise ValueError("select_client")
    for other, device in devices.items():
        if other != identifier and result.intersection(device["macs"]):
            raise ValueError("assigned")
    return sorted(result)


def connected_devices(devices, associated):
    return {
        identifier for identifier, device in devices.items()
        if not associated.isdisjoint(device["macs"])
    }
