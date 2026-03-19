"""
irc_mcp — FastMCP server for IRC.

Usage:
    python server.py

Environment variables (set in .env):
    IRC_SERVER      IRC server hostname
    IRC_PORT        Server port (default: 6667)
    IRC_NICKNAME    Bot nickname
    IRC_PASSWORD    NickServ or server password (optional)
    IRC_CHANNELS    Comma-separated list of channels to auto-join
    IRC_USE_TLS     true/false (default: false)
    IRC_BUFFER_SIZE Messages to keep per channel (default: 200)
"""

import os
import ssl
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Optional

import irc.client
import irc.connection
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv()

mcp = FastMCP("irc")

# ── Config ────────────────────────────────────────────────────────────────────

IRC_SERVER = os.environ.get("IRC_SERVER", "irc.libera.chat")
IRC_PORT = int(os.environ.get("IRC_PORT", "6667"))
IRC_NICKNAME = os.environ.get("IRC_NICKNAME", "mcp-bot")
IRC_PASSWORD = os.environ.get("IRC_PASSWORD", "")
IRC_CHANNELS = [c.strip() for c in os.environ.get("IRC_CHANNELS", "").split(",") if c.strip()]
IRC_USE_TLS = os.environ.get("IRC_USE_TLS", "false").lower() in ("true", "1", "yes")
BUFFER_SIZE = int(os.environ.get("IRC_BUFFER_SIZE", "200"))


# ── IRC client ────────────────────────────────────────────────────────────────

class IRCClient(irc.client.SimpleIRCClient):
    def __init__(self):
        super().__init__()
        self.buffers: dict[str, deque] = {}
        self.joined_channels: set[str] = set()
        self._lock = threading.Lock()
        self._names_result: dict[str, list[str]] = {}
        self._names_events: dict[str, threading.Event] = {}

    def on_welcome(self, connection, event):
        if IRC_PASSWORD:
            connection.privmsg("NickServ", f"IDENTIFY {IRC_PASSWORD}")
        for channel in IRC_CHANNELS:
            connection.join(channel)

    def on_join(self, connection, event):
        channel = event.target.lower()
        with self._lock:
            self.joined_channels.add(channel)
            if channel not in self.buffers:
                self.buffers[channel] = deque(maxlen=BUFFER_SIZE)

    def on_part(self, connection, event):
        channel = event.target.lower()
        with self._lock:
            self.joined_channels.discard(channel)

    def on_pubmsg(self, connection, event):
        channel = event.target.lower()
        nick = irc.client.NickMask(event.source).nick
        text = event.arguments[0]
        ts = datetime.now(timezone.utc).isoformat()
        with self._lock:
            if channel not in self.buffers:
                self.buffers[channel] = deque(maxlen=BUFFER_SIZE)
            self.buffers[channel].append({"nick": nick, "message": text, "timestamp": ts})

    def on_privmsg(self, connection, event):
        nick = irc.client.NickMask(event.source).nick
        text = event.arguments[0]
        ts = datetime.now(timezone.utc).isoformat()
        key = f"dm:{nick.lower()}"
        with self._lock:
            if key not in self.buffers:
                self.buffers[key] = deque(maxlen=BUFFER_SIZE)
            self.buffers[key].append({"nick": nick, "message": text, "timestamp": ts})

    def on_namreply(self, connection, event):
        channel = event.arguments[1].lower()
        nicks = event.arguments[2].split()
        with self._lock:
            if channel not in self._names_result:
                self._names_result[channel] = []
            self._names_result[channel] += nicks

    def on_endofnames(self, connection, event):
        channel = event.arguments[0].lower()
        evt = self._names_events.get(channel)
        if evt:
            evt.set()

    def request_names(self, channel: str, timeout: float = 5.0) -> list[str]:
        channel = channel.lower()
        with self._lock:
            self._names_result[channel] = []
            self._names_events[channel] = threading.Event()
        self.connection.names([channel])
        self._names_events[channel].wait(timeout=timeout)
        with self._lock:
            result = self._names_result.pop(channel, [])
            self._names_events.pop(channel, None)
        return result


_client: Optional[IRCClient] = None
_client_lock = threading.Lock()


def _get_client() -> IRCClient:
    with _client_lock:
        if _client is None or not _client.connection.is_connected():
            raise RuntimeError("IRC client not connected.")
        return _client


# ── Tools ─────────────────────────────────────────────────────────────────────

@mcp.tool()
def send_message(target: str, message: str) -> dict:
    """
    Send a message to a channel or user.

    Args:
        target: Channel (e.g. #general) or nick for a private message.
        message: Message text.
    """
    try:
        _get_client().connection.privmsg(target, message)
        return {"status": "sent", "target": target}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def read_messages(channel: str, limit: int = 20) -> dict:
    """
    Read recent messages from a channel or DM buffer.

    Args:
        channel: Channel name (e.g. #general) or 'dm:<nick>' for private messages.
        limit: Number of recent messages to return (default: 20, max: 200).
    """
    try:
        client = _get_client()
        key = channel.lower()
        limit = min(limit, 200)
        with client._lock:
            buf = client.buffers.get(key, deque())
            messages = list(buf)[-limit:]
        return {"channel": channel, "count": len(messages), "messages": messages}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def join_channel(channel: str) -> dict:
    """
    Join an IRC channel.

    Args:
        channel: Channel name, e.g. #python.
    """
    try:
        _get_client().connection.join(channel)
        return {"status": "joined", "channel": channel}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def part_channel(channel: str, reason: str = "") -> dict:
    """
    Leave an IRC channel.

    Args:
        channel: Channel name.
        reason: Optional part message.
    """
    try:
        client = _get_client()
        if reason:
            client.connection.part(channel, reason)
        else:
            client.connection.part(channel)
        return {"status": "parted", "channel": channel}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def list_channels() -> dict:
    """List currently joined channels and their buffered message counts."""
    try:
        client = _get_client()
        with client._lock:
            result = [
                {"channel": ch, "buffered": len(client.buffers.get(ch, []))}
                for ch in sorted(client.joined_channels)
            ]
        return {"channels": result}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def get_users(channel: str) -> dict:
    """
    List users currently in a channel.

    Args:
        channel: Channel name, e.g. #python.
    """
    try:
        nicks = _get_client().request_names(channel)
        return {"channel": channel, "count": len(nicks), "users": nicks}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def set_topic(channel: str, topic: str) -> dict:
    """
    Set the topic for a channel (requires channel operator status).

    Args:
        channel: Channel name.
        topic: New topic text.
    """
    try:
        _get_client().connection.topic(channel, topic)
        return {"status": "topic set", "channel": channel, "topic": topic}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def get_status() -> dict:
    """Return current connection status and server info."""
    try:
        client = _get_client()
        return {
            "connected": client.connection.is_connected(),
            "server": IRC_SERVER,
            "port": IRC_PORT,
            "nickname": IRC_NICKNAME,
            "tls": IRC_USE_TLS,
            "channels": sorted(client.joined_channels),
        }
    except Exception as e:
        return {"connected": False, "error": str(e)}


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    if not IRC_SERVER or not IRC_NICKNAME:
        raise RuntimeError("Set IRC_SERVER and IRC_NICKNAME in .env")

    global _client
    _client = IRCClient()

    if IRC_USE_TLS:
        factory = irc.connection.Factory(wrapper=ssl.wrap_socket)
        _client.connect(IRC_SERVER, IRC_PORT, IRC_NICKNAME,
                        password=IRC_PASSWORD or None,
                        connect_factory=factory)
    else:
        _client.connect(IRC_SERVER, IRC_PORT, IRC_NICKNAME,
                        password=IRC_PASSWORD or None)

    thread = threading.Thread(target=_client.reactor.process_forever, daemon=True)
    thread.start()

    mcp.run()


if __name__ == "__main__":
    main()
