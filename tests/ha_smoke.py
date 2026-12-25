"""Exercise the actual HA options manager, reload, registries and states offline."""

import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import MappingProxyType
from unittest.mock import patch

import asyncssh
from homeassistant import bootstrap, config_entries as ce, core, loader
from homeassistant.helpers import device_registry as dr, entity_registry as er

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from custom_components.openwrt_iwinfo.client import Reader

A, B, C = (f"02:00:00:00:00:0{i}" for i in range(1, 4))
DOMAIN = "openwrt_iwinfo"


async def exercise(hass):
    hass.config.skip_pip = True
    loader.async_setup(hass)
    hass.config_entries = ce.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    assert await bootstrap.async_load_base_functionality(hass)
    key = asyncssh.generate_private_key("ssh-ed25519")
    entry = ce.ConfigEntry(
        version=1, minor_version=1, domain=DOMAIN, title="Test router",
        data={"clients": [A], "away_delay": 300, "host": "192.0.2.1",
              "private_key": key.export_private_key().decode(), "interfaces": ["ra0", "rax0"]},
        options={}, subentries_data=(), source="user", unique_id="test", discovery_keys=MappingProxyType({}),
    )
    original_data = dict(entry.data)
    manager = hass.config_entries
    options = manager.options
    await manager.async_add(entry)
    await hass.async_block_till_done()
    assert entry.state == ce.ConfigEntryState.LOADED, entry.state
    registry = er.async_get(hass)
    devices = dr.async_get(hass)

    def trackers():
        return {r.unique_id: r for r in er.async_entries_for_config_entry(registry, entry.entry_id)}

    async def menu(action):
        start = await options.async_init(entry.entry_id)
        assert action in start["menu_options"], start
        return await options.async_configure(start["flow_id"], {"next_step_id": action})

    async def send(step, **data):
        result = await options.async_configure(step["flow_id"], data)
        if result["type"] == "create_entry":
            await hass.async_block_till_done()
            assert entry.state == ce.ConfigEntryState.LOADED, entry.state
        return result

    original = trackers()[A]
    assert hass.states.get(original.entity_id).state == "home"
    # Recreate the MAC-only registry entry from v0.1 before the first upgrade.
    await manager.async_unload(entry.entry_id)
    devices.async_update_device(original.device_id, new_identifiers=set())
    assert not devices.async_get(original.device_id).identifiers
    devices.async_update_device(original.device_id, name_by_user="Personal phone")
    legacy_pick = await menu("edit")
    legacy_choices = next(iter(legacy_pick["data_schema"].schema.values()))
    assert legacy_choices.config["options"][0]["label"] == f"Personal phone · {A}"
    options.async_abort(legacy_pick["flow_id"])
    await manager.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert trackers()[A].device_id == original.device_id
    assert devices.async_get(original.device_id).identifiers == {(DOMAIN, A)}
    line = await menu("names")
    shown = line["description_placeholders"]["line"]
    assert shown.startswith('restrict,command="case ') and "PRIVATE" not in shown
    assert key.export_public_key().decode().strip() in shown
    options.async_abort(line["flow_id"])
    assert not entry.options
    edit = await send(await menu("edit"), device=A)
    assert edit["step_id"] == "members", edit
    choice = next(iter(edit["data_schema"].schema.values()))
    labels = {opt["value"]: opt["label"] for opt in choice.config["options"]}
    assert "Personal phone" in labels[A] and "Phone" in labels[B]
    done = await send(edit, clients=[A, B])
    assert done["type"] == "create_entry", done
    assert len(trackers()) == 1
    assert entry.options["devices"][A]["macs"] == [A, B]
    seen.clear()
    seen.add(B)
    await entry.runtime_data.async_refresh()
    assert hass.states.get(original.entity_id).state == "home"

    edit = await send(await menu("edit"), device=A)
    choice = next(iter(edit["data_schema"].schema.values()))
    assert any(x["label"].startswith("○") and x["value"] == A for x in choice.config["options"])
    assert (await send(edit, clients=[B]))["type"] == "create_entry"
    row = trackers()[A]
    assert (row.id, row.entity_id, row.device_id) == (original.id, original.entity_id, original.device_id)
    assert devices.async_get(row.device_id).name_by_user == "Personal phone"
    assert devices.async_get(row.device_id).connections == {("mac", B)}
    assert hass.states.get(original.entity_id).state == "home"

    # Simulate a temporarily offline AP. An omitted empty selector must not
    # silently restore the unchecked address on manual replacement.
    with patch.object(Reader, "discover", side_effect=OSError):
        edit = await send(await menu("edit"), device=A)
        assert edit["errors"]["base"] == "offline"
        assert (await send(edit, manual=C))["type"] == "create_entry"
    assert entry.options["devices"][A]["macs"] == [C]
    assert trackers()[A].id == original.id
    edit = await send(await menu("edit"), device=A)
    assert (await send(edit, clients=[B]))["type"] == "create_entry"
    assert devices.async_get(original.device_id).name_by_user == "Personal phone"

    # Unrelated saves must preserve the pending interval and confirmed absence.
    seen.discard(B)
    with patch("custom_components.openwrt_iwinfo.coordinator.monotonic", return_value=1000):
        await entry.runtime_data.async_refresh()
    assert entry.runtime_data.presence.missing[A] == 1000
    with patch("custom_components.openwrt_iwinfo.coordinator.monotonic", return_value=1015):
        add = await menu("add")
        assert (await send(add, manual=C))["type"] == "create_entry"
    assert hass.states.get(original.entity_id).state == "home"
    assert entry.runtime_data.presence.missing[A] == 1000
    with patch("custom_components.openwrt_iwinfo.coordinator.monotonic") as now:
        for tick in range(1030, 1301, 15):
            now.return_value = tick
            await entry.runtime_data.async_refresh()
        assert hass.states.get(original.entity_id).state == "not_home"
        now.return_value = 1315
        assert (await send(await menu("timing"), interval=30, away_delay=300))["type"] == "create_entry"
        assert hass.states.get(original.entity_id).state == "not_home"
    seen.add(B)
    await entry.runtime_data.async_refresh()
    assert hass.states.get(original.entity_id).state == "home"

    # Save multiple changes while the router is down, so the registry still
    # has C on a later row when the first row needs to claim it.
    later, = set(trackers()) - {A}
    devices.async_update_device(trackers()[later].device_id, name_by_user="Other phone")

    async def save_offline(step, **data):
        done = await options.async_configure(step["flow_id"], data)
        assert done["type"] == "create_entry"
        await hass.async_block_till_done()
        assert entry.state == ce.ConfigEntryState.SETUP_RETRY

    with patch.object(Reader, "read", side_effect=OSError), patch.object(
        Reader, "discover", side_effect=OSError
    ):
        await save_offline(await menu("remove"), device=later)
        await save_offline(await send(await menu("edit"), device=A), manual=C)
        pending_edit = await send(await menu("edit"), device=A)
        choices = next(iter(pending_edit["data_schema"].schema.values()))
        assert choices.config["options"] == [{"value": C, "label": f"?  Personal phone · {C}"}]
        options.async_abort(pending_edit["flow_id"])
        pending = await menu("remove")
        labels = next(iter(pending["data_schema"].schema.values())).config["options"]
        assert labels == [{"value": A, "label": f"Personal phone · {C}"}], labels
        options.async_abort(pending["flow_id"])

    seen.add(C)
    await manager.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert set(trackers()) == {A}
    assert trackers()[A].device_id == original.device_id
    assert devices.async_get(original.device_id).connections == {("mac", C)}
    assert hass.states.get(original.entity_id).state == "home"
    edit = await send(await menu("edit"), device=A)
    assert (await send(edit, clients=[B]))["type"] == "create_entry"

    add = await menu("add")
    duplicate = await send(add, manual=B)
    assert duplicate["errors"] == {"base": "assigned"}, duplicate
    assert (await send(duplicate, manual=A))["type"] == "create_entry"
    other, = set(trackers()) - {A}
    assert trackers()[other].device_id != original.device_id
    assert (await send(await menu("timing"), interval=60, away_delay=0))["type"] == "create_entry"
    assert entry.runtime_data.update_interval.total_seconds() == 60
    assert hass.states.get(trackers()[other].entity_id).state == "not_home"
    assert (await send(await menu("remove"), device=other))["type"] == "create_entry"
    assert set(trackers()) == {A}
    assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 1
    assert trackers()[A].id == original.id
    assert entry.data["clients"] == [A]
    assert dict(entry.data) == original_data
    assert "private_key" not in entry.options
    timing = await send(await menu("timing"), interval=0, away_delay=300)
    assert timing["errors"] == {"base": "invalid_timing"}
    options.async_abort(timing["flow_id"])
    assert (await send(await menu("remove"), device=A))["type"] == "create_entry"
    assert not trackers()
    assert not dr.async_entries_for_config_entry(devices, entry.entry_id)
    await manager.async_unload(entry.entry_id)
    seen.add(C)
    with patch("asyncssh.get_server_host_key", return_value=key.convert_to_public()):
        start = await manager.flow.async_init(DOMAIN, context={"source": "user"})
        auth = await manager.flow.async_configure(start["flow_id"], {
            "host": "192.0.2.2", "port": 22, "username": "root",
            "interfaces": "ra0,rax0", "away_delay": 300, "dhcp_names": True,
        })
        assert "ha-openwrt-iwinfo-names" in auth["description_placeholders"]["line"]
        clients = await manager.flow.async_configure(auth["flow_id"], {"verified": True})
        assert clients["step_id"] == "clients", clients["step_id"]
        created = await manager.flow.async_configure(clients["flow_id"], {"clients": [B, C]})
        await hass.async_block_till_done()
        fresh = created["result"]
        assert fresh.state == ce.ConfigEntryState.LOADED
        assert len(fresh.options["devices"]) == 2
        await manager.async_unload(fresh.entry_id)
    print("PASS: identity, roaming, replacement, reuse, removal, timing, reload, offline transfer")


seen = {A, B, C}


async def snapshot(_reader):
    return set(seen)


async def discover(_reader):
    return set(seen), {mac: ("Other" if mac == C else "Phone") for mac in seen}


async def main():
    with TemporaryDirectory() as tmp:
        (Path(tmp) / "custom_components").symlink_to(ROOT / "custom_components", target_is_directory=True)
        hass = core.HomeAssistant(tmp)
        with patch.object(Reader, "read", snapshot), patch.object(
            Reader, "discover", discover
        ):
            try:
                await exercise(hass)
            finally:
                await hass.async_stop(force=True)


if __name__ == "__main__":
    asyncio.run(main())
