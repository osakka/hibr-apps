# mcp: serve a hibr script's tools to MCP clients

`mcp` turns a hibr script into a Model Context Protocol server
(revision 2025-11-25). Each function you declare becomes a tool a client
such as Claude Code can call, over **stdio** (the client starts the server)
or over **Streamable HTTP** (one server, many clients, each with a bearer
token and a role), with TLS when the server is not on loopback.

It comes from the catalogue. It needs hibr 0.99.570 or later and Linux (it
reads `/proc` to watch its own processes), and refuses at start, saying so,
where either is missing. It runs no program: everything it does is hibr and
its modules, so a machine with an empty `PATH` serves as well as any.

    catalogue install mcp             # yours: ~/.local/share/hibr/cli/mcp.hibr
    catalogue install --system mcp    # the machine's: /var/lib/hibr/cli/mcp.hibr

The catalogue places the script and makes no command of it: run it with
`hibr`, by its path. The examples on this page write `mcp` for that, as a
function of your own would:

    mcp() { hibr ~/.local/share/hibr/cli/mcp.hibr "$@"; }

Every example on this page was run against mcp 1.0.1, installed that way,
and the output shown is what it printed. Times and session ids are cut to
`…`.

## Contents

- [A first server](#a-first-server)
- [The tools file](#the-tools-file)
- [Writing a handler](#writing-a-handler)
- [Running it over stdio](#running-it-over-stdio)
- [Running it over HTTP](#running-it-over-http)
- [Sessions](#sessions)
- [The log](#the-log)
- [Connecting Claude Code](#connecting-claude-code)
- [What is not in this version](#what-is-not-in-this-version)

## A first server

A tools file is an ordinary hibr script. It declares the server, its tools
and their arguments, and defines the functions that answer them. This one
keeps notes for the length of a session:

```sh
mcp_server notes 1.0.0 --instructions "Keeps short notes for this session."

mcp_tool add_note nt_add --description "Add a note to this session's list" --idempotent
mcp_arg add_note text string --required --description "The note"
mcp_arg add_note tag string --enum work,home --default work

mcp_tool list_notes nt_list --description "List this session's notes" --read-only

mcp_tool clear_notes nt_clear --description "Forget every note" --destructive --role admin

declare -ga NOTES
fn nt_open() { NOTES=(); mcp_log "session $MCP_SESSION opened for $MCP_ROLE"; }
mcp_on open nt_open

fn nt_add() {
	NOTES+=("[${MCP_ARGS["tag"]}] ${MCP_ARGS["text"]}")
	mcp_text "noted (${#NOTES[@]} so far)"
}
fn nt_list() {
	local IFS=$'\n'
	[ "${#NOTES[@]}" -gt 0 ] || { mcp_error "no notes yet"; return 0; }
	mcp_text "${NOTES[*]}"
	mcp_json "{\"count\":${#NOTES[@]}}"
}
fn nt_clear() { NOTES=(); mcp_text "cleared"; }
```

`mcp tools` prints what a client would be offered, so a tools file can be
checked without a client. Here is its first tool, laid out more compactly
than it prints:

```sh
mcp tools --tools tools.hibr
```

```text
{
    "name": "add_note",
    "description": "Add a note to this session's list",
    "inputSchema": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "The note"},
            "tag": {"type": "string", "enum": ["work", "home"], "default": "work"}
        },
        "required": ["text"],
        "additionalProperties": false
    },
    "annotations": {"idempotentHint": true}
}
```

With `--role user` the list leaves out `clear_notes`, which only `admin`
may call:

```sh
mcp tools --tools tools.hibr --role user     # add_note, list_notes
mcp tools --tools tools.hibr --role admin    # add_note, list_notes, clear_notes
```

## The tools file

The server sources the tools file once at start, and every session's process
sources it again. So its top level runs in each, and anything set there is a
fresh copy per session. Declarations must come before the server starts
serving; handlers are ordinary functions.

### `mcp_server NAME VERSION [--title T] [--instructions TEXT]`

Required, once. NAME and VERSION are the `serverInfo` a client sees.
`--instructions` is text the client may give its model about how to use the
tools. A file without `mcp_server` is refused at start.

### `mcp_tool NAME HANDLER --description TEXT [options]`

Declares a tool, answered by the function HANDLER. NAME is 1 to 128 of
`A-Z a-z 0-9 _ - .`. `--description` is required: it is what the model reads
to decide when to call the tool.

| option | meaning |
|---|---|
| `--title T` | a display name |
| `--role R` | who may call it; give it several times for several roles. A tool with no `--role` is offered to every role |
| `--read-only` | `readOnlyHint`: it changes nothing |
| `--destructive` | `destructiveHint`: it may delete or overwrite |
| `--idempotent` | `idempotentHint`: calling it twice does what once does |
| `--open-world` | `openWorldHint`: it reaches things outside your control |

The hints are advice to the client, which may ask its user before
a destructive call. They enforce nothing; roles do.

A tool declared twice is refused at start.

### `mcp_arg TOOL NAME TYPE [options]`

Declares one argument of TOOL, after its `mcp_tool`. TYPE is `string`,
`integer`, `number`, `boolean`, `array` or `object`. The schema the client
sees is built from these lines, and every call is checked against them
before the handler runs.

| option | meaning |
|---|---|
| `--required` | the call must give it |
| `--description T` | what it is, for the model |
| `--enum a,b,c` | a string must be one of these |
| `--min N`, `--max N` | bounds for an integer |
| `--pattern ERE` | a string must match this POSIX extended regular expression. The schema passes it on as written, and a client may read it as a JavaScript one, so keep to what the two share |
| `--default V` | used when the call leaves it out; shown in the schema. It must be of TYPE (`5` for an integer, `true` for a boolean, `[1,2]` for an array), or the file is refused at start |

An argument the call gives and the tool did not declare is refused, so a
model cannot pass anything the handler did not expect.

A refused call never reaches the handler. The client gets an error result
the model can read and correct itself from:

```text
{"jsonrpc":"2.0","id":5,"result":{"content":[{"type":"text","text":"invalid arguments: text is required"}],"isError":true}}
```

### `mcp_on open|close FUNCTION`

Runs FUNCTION in a session's process as the session starts, and as it ends.
A session ends when the client ends it, when `--idle` passes, when its token
is revoked, when the cap makes room, or when the server stops. Use `open` to
set up what the session keeps, such as a browser tab or a login, and `close`
to let it go.

### `mcp_idle MINUTES`

The default for `--idle` (below), so a tools file whose sessions hold
something expensive can say how long an idle one may keep it. `--idle` on
the command line wins.

### `mcp_log TEXT` or `mcp_log LEVEL TEXT`

A line on standard error, which is the server's log: `mcp: TEXT`, or
`mcp: LEVEL: TEXT`.

## Writing a handler

A handler is called with no arguments. It reads:

| variable | what it holds |
|---|---|
| `MCP_ARGS["name"]` | each argument, already checked. A string, number or integer is its text, a boolean is `true` or `false`, and an array or object is its JSON text (read it with `json parse`) |
| `MCP_ROLE` | the caller's role (`all` on stdio unless `--role` says otherwise) |
| `MCP_TOKEN_NAME` | over HTTP, the token's name (`alice` for `user.alice`); empty on stdio, where the log writes it as `-` |
| `MCP_SESSION` | the session's id |
| `MCP_CLIENT` | the client's name, from its `initialize` |

It answers only through these:

| call | gives the client |
|---|---|
| `mcp_text TEXT` | a text item. `mcp_text -` reads the text from standard input: give it a redirection, `mcp_text - < file` or `mcp_text - < <(cmd)`, never a pipe. In `cmd \| mcp_text -` the item is made in the pipeline's child and lost with it, and the call answers with nothing |
| `mcp_image FILE [MIME]` | an image item, from a file; the MIME type is guessed from `.png`, `.jpg`, `.gif` or `.webp` |
| `mcp_image --data BASE64 MIME` | an image item from data already in base64 |
| `mcp_json OBJECT` | structured content: OBJECT must be a JSON object. It also goes out as a text item, for clients that read only text |
| `mcp_error TEXT` | a text item, and the result is marked `isError` |

Call them as often as needed: the items go out in that order, in one
result.

**Standard output is not the answer.** Anything a handler prints goes to the
server's log, never to the protocol, so a stray `echo` cannot corrupt
a reply. Answer only with the calls above.

**How a call fails.** The handler runs under hibr's `try`:

- a handler that returns nonzero, and did not call `mcp_error`, answers
  `isError` with `the tool failed (status N)`;
- `mcp_error` answers `isError` with your own words, which is better, since
  the model reads them;
- a shell error that does not end the handler, such as an arithmetic error
  part way through, is written to the log and the handler goes on, as `try`
  does everywhere in hibr. It does not by itself make the call `isError`:
  check what matters, and return nonzero or call `mcp_error`.

### Long calls: progress and cancelling

`mcp_progress DONE [TOTAL] [MESSAGE]` tells the client how far a call has
got, if the client asked for progress; otherwise it does nothing.
`mcp_cancelled` is true once the client has cancelled the call. A long
handler checks it between steps, and returns:

```sh
mcp_server slow 1.0.0
mcp_tool wait sl_wait --description "Wait, reporting progress each second" --read-only
mcp_arg wait seconds integer --required --min 1 --max 60
fn sl_wait() {
	local i
	for ((i = 1; i <= MCP_ARGS["seconds"]; i++)); do
		mcp_cancelled && return 0
		sleepms 1000
		mcp_progress "$i" "${MCP_ARGS["seconds"]}" "second $i"
	done
	mcp_text "waited ${MCP_ARGS["seconds"]}s"
}
```

A cancelled call sends no result, as the protocol says. While a call runs,
its session still answers a ping or a cancel at once, and other sessions
never wait for it. (`sleepms` needs `need sys`, which mcp has already loaded.)

### State

A session is a process of its own, and its calls run there one at a time, in
the order they came. A global a handler sets is still there at the session's
next call, as the notes example shows, and no other session sees it. That
makes a session the place for state such as an open page or a cursor. It
also means one slow call holds up that session's later calls, but no one
else's.

## Running it over stdio

```sh
mcp serve stdio --tools FILE [--role ROLE] [--call-timeout S] [--idle M] [--state DIR]
```

The client starts the server and talks to it on standard input and output,
one JSON message a line. That makes one session, which ends when the client
closes standard input. The role is `--role`, `all` by default, which may
call every tool.

The notes server, given an `initialize` and four calls:

```text
{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-11-25","capabilities":{"tools":{}},"serverInfo":{"name":"notes","version":"1.0.0"},"instructions":"Keeps short notes for this session."}}
{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"noted (1 so far)"}],"isError":false}}
{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"noted (2 so far)"}],"isError":false}}
{"jsonrpc":"2.0","id":4,"result":{"content":[{"type":"text","text":"[home] buy milk\n[work] ship 0.99.568"},{"type":"text","text":"{\"count\":2}"}],"structuredContent":{"count":2},"isError":false}}
{"jsonrpc":"2.0","id":5,"result":{"content":[{"type":"text","text":"invalid arguments: text is required"}],"isError":true}}
```

and on standard error:

```text
mcp: session 5cc5184a… opened for all
mcp: call time=… role=all token=- session=… tool=add_note ms=… result=ok
mcp: call time=… role=all token=- session=… tool=add_note ms=… result=ok
mcp: call time=… role=all token=- session=… tool=list_notes ms=… result=ok
mcp: call time=… role=all token=- session=… tool=add_note ms=… result=error
```

## Running it over HTTP

```sh
mcp serve http --tools FILE --listen [ADDR:]PORT --tokens DIR [options]
```

| option | default | meaning |
|---|---|---|
| `--listen` | required | `PORT` listens on every IPv4 address; `127.0.0.1:PORT`, `ADDR:PORT` or `[V6ADDR]:PORT` on one. Numeric addresses only |
| `--tokens DIR` | required | the token files (below) |
| `--tls CERT KEY` | none | serve HTTPS with this certificate and key, in PEM. Both are checked at start, and a file that cannot be read, or a key that does not match, stops the server saying which |
| `--path P` | `/mcp` | the one path served; anything else is 404 |
| `--cap N` | 4 | sessions per token (see [Sessions](#sessions)) |
| `--origin URL` | none | an `Origin` header a browser may send; give it once per origin. A request with any other `Origin` is 403. A request with no `Origin` (a program, not a page) is not affected |
| `--max-body BYTES` | 8388608 | a larger request is 413 |
| `--call-timeout S` | none | see [Sessions](#sessions) |
| `--idle M` | none | see [Sessions](#sessions) |
| `--state DIR` | a new private folder | where sessions keep their sockets; at most 60 characters, since a socket's path is limited |

Use plain HTTP only on loopback (`127.0.0.1:PORT`), where nothing else
can read the tokens. Anywhere else use `--tls`.

### Tokens and roles

DIR holds one file per token, named `ROLE.NAME`, holding the token and
nothing else, mode 0600 (0400 is fine too). `user.alice` is the token called
`alice`, with the role `user`. A role may have any number of tokens, and the
token's name is in every log line, so give each client its own:

```sh
mkdir -m 700 tokens
hibr -c 'need bytes; bytes rand 24' > tokens/user.alice
chmod 600 tokens/user.alice
```

The files are read at every request:

- placing a file grants access, with no restart;
- deleting one revokes it, and closes every session that token had
  (see [Sessions](#sessions));
- a file of any other mode is refused, and so is one for the role `all`,
  which is stdio's.

The server names those at start:

```text
mcp: token file all.root: the role all is stdio's, never a token's; refused
mcp: token file read.loose is mode 644, not 0600: it is refused until that changes
mcp: serving 3 tool(s) of notes 1.0.0 on port 18321
```

A client sends its token as `Authorization: Bearer TOKEN`. Without a good
one the answer is 401 with `WWW-Authenticate: Bearer`.

### A session by hand

The protocol is plain enough to drive with `curl`, which is the quickest way
to see a server working:

```sh
TOK=$(cat tokens/user.alice)
H=(-s -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -H "Authorization: Bearer $TOK")
U=http://127.0.0.1:18321/mcp

curl -s -o /dev/null -w '%{http_code}\n' -X POST $U -d '{}'        # no token
curl "${H[@]}" -D hdr.txt $U -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
SID=$(tr -d '\r' < hdr.txt | sed -n 's/^Mcp-Session-Id: //Ip')
curl "${H[@]}" -o /dev/null -w '%{http_code}\n' -H "Mcp-Session-Id: $SID" $U -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'
curl "${H[@]}" -H "Mcp-Session-Id: $SID" $U -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"add_note","arguments":{"text":"from curl"}}}'
curl "${H[@]}" -H "Mcp-Session-Id: $SID" $U -d '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"clear_notes","arguments":{}}}'
curl "${H[@]}" -o /dev/null -w '%{http_code}\n' -X DELETE -H "Mcp-Session-Id: $SID" $U
```

```text
401
{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-11-25","capabilities":{"tools":{}},"serverInfo":{"name":"notes","version":"1.0.0"},"instructions":"Keeps short notes for this session."}}
202
event: message
data: {"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"noted (1 so far)"}],"isError":false}}

event: message
data: {"jsonrpc":"2.0","id":4,"error":{"code":-32602,"message":"Unknown tool: clear_notes"}}

200
```

`clear_notes` is `admin`'s, so `alice`, a `user`, is told it does not exist,
the same answer as for a tool that really does not exist. A tool call is
answered as an event stream, which is what lets progress reach the client
before the result. Everything else is answered as plain JSON.

### What each answer means

| status | when |
|---|---|
| 200 | a request answered: JSON, or an event stream for `tools/call`. `initialize` carries `Mcp-Session-Id`, and `DELETE` with one ends that session |
| 202 | a notification or a response, accepted |
| 400 | not JSON-RPC, no `Mcp-Session-Id` after `initialize`, or an `MCP-Protocol-Version` it does not speak (2025-11-25, 2025-06-18 and 2025-03-26 are accepted) |
| 401 | no token, or not one in the folder |
| 403 | an `Origin` not given with `--origin` |
| 404 | another path, or a session that has ended. The client starts a new one |
| 405 | `GET`: there is no stream for the server to send on unasked |
| 411, 413 | a chunked body, or one past `--max-body` |
| 431 | more than 100 header lines |
| 429 | the token is at its cap and none of its sessions can be closed: each is in a call or has not had its first yet |

`server/discover` (the 2026-07-28 revision's first request) is answered 200
with error -32601, before any session, so a newer client falls back to
`initialize`.

### Running it as a service

<!-- not run: this machine's system manager is not one to try a unit on. -->
A unit along these lines. It runs as an unprivileged user, its log goes to
the journal, and `systemctl stop` ends every session with its close hook:

```ini
[Unit]
Description=site tools over MCP
After=network-online.target

[Service]
User=mcp
ExecStart=/usr/bin/hibr /var/lib/hibr/cli/mcp.hibr serve http --tools /etc/mcp/site-tools.hibr \
    --listen 8443 --tokens /etc/mcp/tokens --tls /etc/mcp/cert.pem /etc/mcp/key.pem \
    --state /run/mcp --call-timeout 300 --idle 60
RuntimeDirectory=mcp
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

## Sessions

Each session is one process, started at `initialize` with the role and
token of whoever started it; its open hook runs there. It ends, and its
close hook runs, when:

- **the client ends it**: on stdio by closing standard input, over HTTP by
  `DELETE`;
- **`--idle M` passes** with no request (off by default);
- **its token is revoked**: at that token's next request, or within 5
  seconds if none comes;
- **the cap needs room**: a token may have `--cap` sessions (4 by default).
  When it is at the cap and starts another, its least recently used session
  that is not in a call is closed to make room. Claude Code, for one, ends
  a `claude -p` run without a `DELETE`, so idle sessions would otherwise fill
  the cap. A session that has had no tool call yet is not closed for room
  until it has gone 30 seconds without one: a client between its
  `initialize` and its first call keeps the session it was just given
  (1.0.3; before, several clients opening at once on one token closed each
  other's new sessions, and the call then met a 404). Only when no session
  can be closed is the new one refused, with 429, before anything has run,
  so a client can wait and open again;
- **the server stops**, on TERM, INT or HUP: every session is closed, close
  hooks and all. If the server is killed outright, its sessions notice
  within about 5 seconds and end themselves.

**`--call-timeout S`** bounds one call. A call past it answers `isError`, and
its session's process is replaced, open hook and all, because a handler
stopped part way leaves its state unknown. Everything the call started goes
with it, a process it left running in the background included. The state is lost with the call,
and the result says so. A call queued behind the one that timed out runs in
the new process. Off by default, since a call that waits on a person, or on a
page, may rightly take long. With `--call-timeout 4`, a 2-second call, a
9-second one, then a 1-second one:

```text
{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"waited 2s"}],"isError":false}}
{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"timed out after 4 s; the session's state was lost with the call"}],"isError":true}}
{"jsonrpc":"2.0","id":4,"result":{"content":[{"type":"text","text":"waited 1s"}],"isError":false}}
```

The first call asked for progress, so before its result the client was sent:

```text
{"jsonrpc":"2.0","method":"notifications/progress","params":{"progressToken":"p2","progress":1,"total":2,"message":"second 1"}}
{"jsonrpc":"2.0","method":"notifications/progress","params":{"progressToken":"p2","progress":2,"total":2,"message":"second 2"}}
```

## The log

Everything goes to standard error: the server's own lines, what handlers
print and `mcp_log`, and one audit line per call. The audit line never holds
an argument's value, so the log can be kept and read without it holding
anything a caller sent:

```text
mcp: call time=… role=user token=alice session=… tool=add_note ms=… result=ok
mcp: call time=… role=user token=alice session=… tool=clear_notes ms=… result=refused
mcp: session …: wait passed 4s; its processes were replaced
mcp: call time=… role=all token=- session=… tool=wait ms=4000 result=timeout
```

`result` is `ok`, `error` (the call answered `isError`), `cancelled`,
`timeout` or `refused` (a tool the role may not call, or none of that name;
a name that is not a valid tool name is written as `-`, so a caller cannot
write into the log).

## Connecting Claude Code

Give `claude` a configuration with `--mcp-config FILE`, or put the same
`mcpServers` in a project's `.mcp.json`.

Over stdio, Claude Code starts the server itself. It runs a program, not
a shell function, so name `hibr` and the script's path:

```json
{"mcpServers": {"notes": {
    "command": "hibr",
    "args": ["/home/you/.local/share/hibr/cli/mcp.hibr", "serve", "stdio", "--tools", "/srv/mcp/tools.hibr"]
}}}
```

Over HTTP, with the token in a header:

```json
{"mcpServers": {"notes": {
    "type": "http",
    "url": "http://127.0.0.1:18321/mcp",
    "headers": {"Authorization": "Bearer TOKEN"}
}}}
```

Configurations of both shapes were run with Claude Code 2.1.335, with
`claude -p "..." --mcp-config cfg.json --strict-mcp-config`, against the
suite's own tools file. Put the prompt first: anything after
`--mcp-config` is read as more configuration files.

For HTTPS the URL is `https://host:PORT/mcp`. Claude Code runs on Node, which
trusts only its own list of authorities, so a site's own CA has to be named
with `NODE_EXTRA_CA_CERTS=/path/to/ca.pem` in Claude Code's environment.
This has not yet been run with Claude Code; mcp's TLS itself is covered by
its suite.

## What is not in this version

- the 2026-07-28 revision (`server/discover` answers -32601, so a client
  falls back);
- resources, prompts, sampling and elicitation: tools only;
- `tools/list_changed`: the tool list is fixed at start;
- OAuth and its metadata: bearer tokens only;
- JSON-RPC batches and resumable streams (`Last-Event-ID`);
- a hostname for `--listen`: numeric addresses only.

The suite, `tests/mcpserve.py`, drives every call on this page over stdio,
HTTP and TLS, and is the place to look for a working example of something
this page does not show.
