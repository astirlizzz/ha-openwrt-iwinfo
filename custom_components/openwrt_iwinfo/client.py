"""Read an atomic snapshot of the configured OpenWrt APs via restricted SSH."""

import asyncio
import json
import re

import asyncssh

IFACE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}")
MAC = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")


class InvalidSnapshot(ValueError):
    """One or more radio results are missing or malformed."""


def interfaces(value: str) -> list[str]:
    names = [name.strip() for name in value.split(",")]
    if not 1 <= len(names) <= 8 or len(set(names)) != len(names):
        raise ValueError("Expected 1 to 8 distinct interfaces")
    if not all(IFACE.fullmatch(name) for name in names):
        raise ValueError("Invalid interface name")
    return names


def command(names: list[str]) -> str:
    """Avoid nested double quotes in Dropbear and OpenSSH authorized_keys."""
    if interfaces(",".join(names)) != names:
        raise ValueError("Invalid interface list")
    calls = []
    for name in names:
        arg = r"""$(printf '{\042device\042:\042%s\042}')""" % name
        calls.append("/bin/ubus call iwinfo assoclist " + arg)
    return "echo '[' && " + " && echo ',' && ".join(calls) + " && echo ']'"


def restricted_line(key, names: list[str]) -> str:
    public = key.export_public_key("openssh").decode("ascii").strip()
    return f'restrict,command="{command(names)}" {public} ha-openwrt-iwinfo'


def parse_snapshot(raw: str, names: list[str]) -> set[str]:
    """Membership in assoclist is intentional. MTK can report authorized=false."""
    try:
        tables = json.loads(raw)
    except (ValueError, RecursionError) as err:
        raise InvalidSnapshot("Malformed response") from err
    if not isinstance(tables, list) or len(tables) != len(names):
        raise InvalidSnapshot("Incomplete radio list")
    clients = set()
    for table in tables:
        if not isinstance(table, dict) or not isinstance(table.get("results"), list):
            raise InvalidSnapshot("Missing associations")
        for row in table["results"]:
            mac = row.get("mac") if isinstance(row, dict) else None
            if not isinstance(mac, str) or not MAC.fullmatch(mac):
                raise InvalidSnapshot("Invalid client address")
            clients.add(mac.lower())
    return clients


class Reader:
    """Reuse the SSH transport across polls. Never use the default key or agent."""

    def __init__(self, data):
        self.data = data
        self.connection = None

    async def close(self):
        if self.connection is not None:
            conn, self.connection = self.connection, None
            conn.close()
            try:
                await asyncio.wait_for(conn.wait_closed(), timeout=2)
            except TimeoutError:
                conn.abort()

    async def read(self) -> set[str]:
        data = self.data
        try:
            async with asyncio.timeout(10):
                if self.connection is None or self.connection.is_closed():
                    host_key = asyncssh.import_public_key(data["host_key"])
                    key = asyncssh.import_private_key(data["private_key"])
                    self.connection = await asyncssh.connect(
                        data["host"], port=data["port"], username=data["username"],
                        config=None, agent_path=None, client_keys=[key],
                        known_hosts=([host_key], [], []), preferred_auth="publickey",
                        keepalive_interval=30, keepalive_count_max=2,
                    )
                # Only a restricted key should turn this marker into a snapshot.
                result = await self.connection.run("ha-openwrt-iwinfo")
                if result.exit_status != 0:
                    raise InvalidSnapshot("Router command failed")
                return parse_snapshot(result.stdout, data["interfaces"])
        except (asyncssh.Error, OSError, ValueError, asyncio.CancelledError):
            await self.close()
            raise


class Presence:
    """Require continuous successful absence before reporting a departure."""

    def __init__(self, delay: int, tracked=()):
        self.delay = delay
        self.states: dict[str, bool | None] = dict.fromkeys(tracked)
        self.missing: dict[str, float] = {}
        self.last_poll: float | None = None

    def interrupted(self):
        self.missing.clear()
        self.last_poll = None

    def update(self, seen: set[str], now: float) -> dict[str, bool | None]:
        if self.last_poll is not None and now - self.last_poll > 45:
            self.interrupted()
        self.last_poll = now
        for mac in seen:
            self.states[mac] = True
            self.missing.pop(mac, None)
        for mac in self.states.keys() - seen:
            if self.states[mac] is False:
                continue
            if now - self.missing.setdefault(mac, now) >= self.delay:
                self.states[mac] = False
                self.missing.pop(mac)
        return self.states.copy()
