# irc_mcp

A FastMCP server that connects to an IRC network and exposes channel messaging,
user management, and status tools. Keeps a live connection in a background
thread and buffers incoming messages per channel for on-demand reading.

---

## Files

| File | Purpose |
|------|---------|
| `server.py` | FastMCP server — IRC client + MCP tools |
| `agent.py` | Interactive REPL for testing against Ollama |
| `requirements.txt` | Python dependencies |
| `.env.example` | Configuration template |

---

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env
# Edit .env — set IRC_SERVER, IRC_NICKNAME, IRC_CHANNELS at minimum
python server.py
```

To test interactively:

```bash
python agent.py
```

---

## Configuration (.env)

| Variable | Default | Description |
|----------|---------|-------------|
| `IRC_SERVER` | `irc.libera.chat` | IRC server hostname |
| `IRC_PORT` | `6667` | Server port |
| `IRC_NICKNAME` | `mcp-bot` | Bot nickname |
| `IRC_PASSWORD` | *(empty)* | NickServ or server password |
| `IRC_CHANNELS` | *(empty)* | Comma-separated channels to auto-join on connect |
| `IRC_USE_TLS` | `false` | Use TLS (`true`/`false`) |
| `IRC_BUFFER_SIZE` | `200` | Messages to keep per channel in memory |

Example `.env` for Libera.Chat with NickServ auth:

```dotenv
IRC_SERVER=irc.libera.chat
IRC_PORT=6697
IRC_NICKNAME=benderbot
IRC_PASSWORD=my-nickserv-password
IRC_CHANNELS=#general,#python
IRC_USE_TLS=true
IRC_BUFFER_SIZE=500
```

---

## Tools

### `send_message(target, message)`

Send a message to a channel or user (PRIVMSG).

| Parameter | Type | Description |
|-----------|------|-------------|
| `target` | `str` | Channel (e.g. `#general`) or nick for a private message |
| `message` | `str` | Message text |

Returns `{"status": "sent", "target": "..."}`.

---

### `read_messages(channel, limit)`

Read recent messages from a channel or DM buffer. Messages are buffered in
memory as they arrive — this does **not** fetch history from the server.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `channel` | `str` | required | Channel name or `dm:<nick>` for private messages |
| `limit` | `int` | `20` | Number of recent messages (max 200) |

Each message in the returned list has:
```json
{"nick": "someone", "message": "hello", "timestamp": "2026-03-19T12:00:00+00:00"}
```

Private messages are stored under the key `dm:<lowercased-nick>`. To read DMs
from user `Alice`, pass `channel="dm:alice"`.

---

### `join_channel(channel)`

Join an IRC channel (JOIN command).

| Parameter | Type | Description |
|-----------|------|-------------|
| `channel` | `str` | Channel name, e.g. `#python` |

---

### `part_channel(channel, reason)`

Leave an IRC channel (PART command).

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `channel` | `str` | required | Channel name |
| `reason` | `str` | `""` | Optional part message shown to other users |

---

### `list_channels()`

List all currently joined channels and their in-memory message buffer size.

Returns:
```json
{"channels": [{"channel": "#general", "buffered": 42}, ...]}
```

---

### `get_users(channel)`

List the users currently in a channel (NAMES command). Sends `NAMES` and
waits up to 5 seconds for the server response.

| Parameter | Type | Description |
|-----------|------|-------------|
| `channel` | `str` | Channel name, e.g. `#python` |

Returns:
```json
{"channel": "#python", "count": 12, "users": ["nick1", "@op1", "+voice1", ...]}
```

Nick prefixes follow standard IRC convention: `@` = operator, `+` = voiced.

---

### `set_topic(channel, topic)`

Set the topic for a channel. Requires channel operator status (`+o`).

| Parameter | Type | Description |
|-----------|------|-------------|
| `channel` | `str` | Channel name |
| `topic` | `str` | New topic text |

---

### `get_status()`

Return the current connection status and server info. Useful for confirming
the bot is connected before using other tools.

Returns:
```json
{
  "connected": true,
  "server": "irc.libera.chat",
  "port": 6697,
  "nickname": "benderbot",
  "tls": true,
  "channels": ["#general", "#python"]
}
```

---

## Architecture

```
server.py
├── IRCClient (extends irc.client.SimpleIRCClient)
│   ├── Background thread: reactor.process_forever()
│   ├── Per-channel deque buffers (maxlen=IRC_BUFFER_SIZE)
│   ├── on_pubmsg / on_privmsg → append to buffer
│   ├── on_join / on_part → update joined_channels set
│   └── request_names() → sends NAMES, waits on threading.Event
└── FastMCP tools call _get_client() to access the live connection
```

The IRC reactor runs in a daemon thread started at `main()`. All buffer
access uses a `threading.Lock`. The MCP server runs in the main thread via
`mcp.run()`.

`get_users()` is the only tool that blocks waiting for a server response —
it uses a `threading.Event` with a 5-second timeout per the NAMES/ENDOFNAMES
event pair.

---

## agent.py

Interactive REPL that connects to `server.py` as a subprocess (JSON-RPC over
stdio) and drives an Ollama model with its tools.

### Usage

```
python agent.py [--model <model>] [--url <url>]
```

| Argument | Default | Description |
|----------|---------|-------------|
| `--model` | `qwen2.5:latest` | Ollama model name |
| `--url` | `http://localhost:11434/v1` | Ollama API base URL |

### Example session

```
IRC Agent ready (model: qwen2.5:latest). Type 'quit' to exit.

Tools: ['send_message', 'read_messages', 'join_channel', ...]

You: what's been said in #general?
  [tool] read_messages({"channel": "#general", "limit": 20})
  [result] {"channel": "#general", "count": 5, "messages": [...]}
```

Type `quit` or `exit` to close the session.
