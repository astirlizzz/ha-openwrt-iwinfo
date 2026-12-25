"""Local tests. The SSH fixture only listens on loopback and runs no shell."""

import json
from pathlib import Path
import sys
import unittest

import asyncssh

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components/openwrt_iwinfo"))
from client import InvalidSnapshot, Presence, Reader, command, interfaces, parse_snapshot, restricted_line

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
