"""Local tests. The SSH fixture only listens on loopback and runs no shell."""

import json
from pathlib import Path
import sys
import unittest

import asyncssh

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components/openwrt_iwinfo"))
from client import InvalidSnapshot, Presence, Reader, command, interfaces, parse_names, parse_snapshot, restricted_line
from devices import connected_devices, members, new_device, settings

NAMES = ["ra0", "rax0"]
PHONE = "02:00:00:00:aa:bb"
ROW = {"mac": PHONE.upper(), "authorized": False, "authenticated": False}


def sample(first=(), second=()):
    return json.dumps([{"results": list(first)}, {"results": list(second)}])


class TestTables(unittest.TestCase):
    def test_bands_and_roaming(self):
        for body in (sample([ROW]), sample([], [ROW]), sample([ROW], [ROW])):
            self.assertEqual(parse_snapshot(body, NAMES), {PHONE})
        self.assertEqual(parse_snapshot(sample(), NAMES), set())

    def test_never_accept_partial(self):
        for raw in ["", "{}", '[{"results":[]}]', '[{"results":[]},null]',
                    sample([{}]), sample([{"mac": "not-a-mac"}]), sample()[:-1]]:
            with self.assertRaises(InvalidSnapshot):
                parse_snapshot(raw, NAMES)

    def test_interface_validation(self):
        self.assertEqual(interfaces("ra0, rax0"), NAMES)
        for value in ["", "ra0,", "ra0,ra0", "hi;exit", 'ra"', "x$(id)", "a b", "x\nid"]:
            with self.assertRaises(ValueError):
                command([value])
        self.assertNotIn('"', command(NAMES))
        self.assertEqual(command(NAMES).count("/bin/ubus call iwinfo assoclist"), 2)

    def test_delay_and_return(self):
        state = Presence(300, [PHONE])
        self.assertTrue(state.update({PHONE}, 0)[PHONE])
        for t in range(15, 315, 15):
            self.assertTrue(state.update(set(), t)[PHONE])
        self.assertIs(state.update(set(), 315)[PHONE], False)
        self.assertTrue(state.update({PHONE}, 330)[PHONE])

    def test_startup_unknown_until_confirmed(self):
        state = Presence(30, [PHONE])
        self.assertIsNone(state.update(set(), 0)[PHONE])
        self.assertIsNone(state.update(set(), 15)[PHONE])
        self.assertIs(state.update(set(), 30)[PHONE], False)
        self.assertIs(Presence(0, [PHONE]).update(set(), 0)[PHONE], False)

    def test_interruption_resets_continuity(self):
        state = Presence(30, [PHONE])
        state.update({PHONE}, 0)
        state.update(set(), 15)
        state.interrupted()
        self.assertTrue(state.update(set(), 45)[PHONE])
        self.assertTrue(state.update(set(), 100)[PHONE])
        self.assertTrue(state.update({PHONE}, 115)[PHONE])
        self.assertTrue(state.update(set(), 130)[PHONE])


class TestDevices(unittest.TestCase):
    second = "02:00:00:00:aa:cc"

    def test_shared_departure_timer_and_roaming(self):
        uid, phone = new_device([PHONE, self.second], {})
        devices = {uid: phone}
        state = Presence(60, devices)

        def at(t, *macs):
            present = connected_devices(devices, set(macs))
            return state.update(present, t)[uid]

        self.assertTrue(at(0, PHONE))
        self.assertTrue(at(15))
        self.assertTrue(at(30, self.second))
        self.assertTrue(at(45, PHONE, self.second))
        self.assertTrue(at(60))
        self.assertTrue(at(90))
        state.interrupted()
        self.assertTrue(at(120))
        self.assertTrue(at(165))
        self.assertIs(at(180), False)
        self.assertTrue(at(195, self.second))

    def test_slow_polling_can_still_confirm_departure(self):
        state = Presence(300, [PHONE], interval=120)
        for now in range(0, 360, 120):
            self.assertIsNone(state.update(set(), now)[PHONE])
        self.assertIs(state.update(set(), 360)[PHONE], False)

    def test_no_automatic_name_merging(self):
        names = {PHONE: "Phone", self.second: "Phone"}
        a, first = new_device([PHONE], names)
        b, second = new_device([self.second], names)
        self.assertNotEqual(a, b)
        self.assertEqual(first["names"], {PHONE: "Phone"})
        self.assertEqual(connected_devices({a: first, b: second}, {PHONE}), {a})

    def test_membership_validation(self):
        devices = {"phone": {"macs": [PHONE]}}
        self.assertEqual(members(devices, "phone", [], self.second.upper().replace(":", "-")), [self.second])
        for value in ("", "bad", PHONE.upper(), PHONE + "," + self.second):
            with self.assertRaises(ValueError):
                members(devices, None, [], value)

    def test_legacy_fallback_and_empty_selection(self):
        class Entry:
            data = {"clients": [PHONE], "away_delay": 0}
            options = {}
        old = settings(Entry)
        self.assertEqual(old["devices"][PHONE]["macs"], [PHONE])
        self.assertEqual((old["interval"], old["away_delay"]), (15, 0))
        Entry.options = {"devices": {}}
        self.assertEqual(settings(Entry)["devices"], {})

    def test_names_filtered_and_optional(self):
        self.assertEqual(parse_names(sample([ROW]), {PHONE}), {})
        body = f"iwinfo-dhcp-v1\n{PHONE.upper()} Pixel-9a\n{self.second} Other\n{PHONE} <bad>\n"
        self.assertEqual(parse_names(body, {PHONE}), {PHONE: "Pixel-9a"})
        self.assertNotIn("dhcp.leases", command(NAMES))
        extended = command(NAMES, dhcp_names=True)
        self.assertNotIn('"', extended)
        self.assertIn("case $SSH_ORIGINAL_COMMAND in", extended)
        self.assertIn(command(NAMES), extended)
        self.assertEqual(extended.count("$SSH_ORIGINAL_COMMAND"), 1)


class TestSSH(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        key = asyncssh.generate_private_key("ssh-ed25519")
        self.line = restricted_line(key, NAMES)
        host = asyncssh.generate_private_key("ssh-ed25519")
        self.payload = sample([ROW])
        self.status = 0
        self.requests = []

        class Server(asyncssh.SSHServer):
            def public_key_auth_supported(self):
                return True

            def validate_public_key(self, username, presented):
                return username == "root" and presented == key.convert_to_public()

        async def respond(process):
            self.requests.append(process.command)
            process.stdout.write(self.payload)
            process.exit(self.status)

        self.listener = await asyncssh.listen(
            "127.0.0.1", 0, server_factory=Server, server_host_keys=[host],
            process_factory=respond,
        )
        self.data = {
            "host": "127.0.0.1", "username": "root", "port": self.listener.get_port(),
            "interfaces": NAMES, "host_key": host.export_public_key().decode(),
            "private_key": key.export_private_key().decode(),
        }
        self.reader = Reader(self.data)

    async def asyncTearDown(self):
        await self.reader.close()
        self.listener.close()
        await self.listener.wait_closed()

    async def test_pinned_handshake_and_reuse(self):
        observed = await asyncssh.get_server_host_key("127.0.0.1", self.data["port"], config=None)
        self.assertEqual(observed.export_public_key().decode(), self.data["host_key"])
        self.assertTrue(self.line.startswith('restrict,command="'))
        self.assertNotIn("PRIVATE", self.line)
        self.assertEqual(await self.reader.read(), {PHONE})
        connection = self.reader.connection
        self.payload = sample()
        self.assertEqual(await self.reader.read(), set())
        self.assertIs(connection, self.reader.connection)
        self.assertEqual(self.requests, ["ha-openwrt-iwinfo"] * 2)

    async def test_discover_with_legacy_key(self):
        self.assertEqual(await self.reader.discover(), ({PHONE}, {}))
        self.assertEqual(self.requests, ["ha-openwrt-iwinfo", "ha-openwrt-iwinfo-names"])
        self.assertIsNone(self.reader.connection)

    async def test_reject_changed_host(self):
        self.data["host_key"] = asyncssh.generate_private_key("ssh-ed25519").export_public_key()
        with self.assertRaises(asyncssh.HostKeyNotVerifiable):
            await self.reader.read()
        self.assertFalse(self.requests)

    async def test_reconnect_after_failure(self):
        self.status = 1
        with self.assertRaises(InvalidSnapshot):
            await self.reader.read()
        self.assertIsNone(self.reader.connection)
        self.status = 0
        self.assertEqual(await self.reader.read(), {PHONE})

    async def test_wrong_identity(self):
        self.data["private_key"] = asyncssh.generate_private_key("ssh-ed25519").export_private_key()
        with self.assertRaises(asyncssh.PermissionDenied):
            await self.reader.read()
        self.assertFalse(self.requests)


if __name__ == "__main__":
    unittest.main()
