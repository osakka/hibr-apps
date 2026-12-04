# mcpc -- an MCP client for scripts

`mcpc` is a library (catalogue kind `lib`) that a hibr script sources to call
the tools of a Model Context Protocol server over Streamable HTTP
(MCP 2025-11-25). It writes no JSON-RPC of yours: open a server, call a
tool, read the result as a map, close.

It is built on hibr's `fetch`, `json` and `sys` modules and runs no program,
so it works on a machine with nothing but hibr on it. It needs hibr 0.99.572
or later: the `fetch` before it could send a call twice after a timeout, and
`set -e` stopped a script whose function answered no.

## Finding it

A library is not loaded for a plain script the way the desktop loads one for
an app, so a script sources it. This looks in the catalogue's own order --
your config folder, the machine's, then your data folder -- and takes the
first:

```sh
for d in ~/.config/hibr/lib "$HIBR_SYSDIR/lib" "${XDG_DATA_HOME:-$HOME/.local/share}/hibr/lib"; do
	[ -r "$d/mcpc.hibr" ] && { . "$d/mcpc.hibr"; break; }
done
command -v mcpc_open > /dev/null || { echo "mcpc is not installed" >&2; exit 1; }
```

`catalogue install mcpc` puts it in your data folder;
`catalogue install --system mcpc` puts it in `$HIBR_SYSDIR/lib`
(`/var/lib/hibr/lib` by default), where every user's scripts find it. A
package that installs the file at that path is found the same way. Sourcing it
twice is harmless.

## Calling a tool

```sh
h := mcpc_open https://tools.example/mcp -t ~/.config/site/mcp.token || { echo "$MCPC_ERR" >&2; exit 1; }
r := mcpc_call "$h" ticket_read '{"id": 42}' || { echo "$MCPC_ERR" >&2; exit 1; }
if [ "${r["isError"]}" = true ]; then
	echo "the tool said no: ${r["content"][0]["text"]}"
fi
mcpc_close "$h"
```

| call | does |
|---|---|
| `h := mcpc_open URL [-t TOKENFILE] [-c CAFILE] [-n NAME] [-w SECONDS]` | initialize a session; its handle |
| `r := mcpc_call H TOOL [ARGS]` | call a tool; its result as a map, JSON types kept |
| `t := mcpc_text H TOOL [ARGS]` | the same, the result's text items joined by newlines; `MCPC_ISERR` says `true` when the tool reported a failure |
| `l := mcpc_tools H` | the server's tools, as `tools/list` gives them |
| `mcpc_close H` | end the session on the server and forget the handle |

`ARGS` is a JSON object, `{}` when left out. Anything else is refused before
a byte is sent.

`-t` names a file holding the bearer token on one line. It must be mode 600 or
400, as the server's own token files are, and the token is never printed. There
is deliberately no environment variable for it: an exported one would reach
every program the script starts. `-c` trusts a private certificate authority
for this handle's requests only (`HIBR_TLS_CAFILE` sets it for every request
of the process). `-n` is the name the server sees in `clientInfo`. `-w` bounds
how long a request may go without progress, 60 seconds by default.

A result is the server's `result` object: `r["content"]` is the list of items
(`text`, `image`, ...), `r["structuredContent"]` the tool's structured answer
when it gives one, and `r["isError"]` `true` when the tool itself reports that
it failed. Read it with `json get r .structuredContent` to have it as JSON text.

Every call is safe under `set -e` and `strict`: a failure comes back to the
caller as its status, and nothing the library sets is a global the caller
must declare.

## What a status means

A job runner has to know whether a call it is about to retry already did
something, so every call answers in one of four ways:

| status | means | bound |
|---|---|---|
| 0 | the tool answered (read `isError`) | the result |
| 1 | a mistake in the call: no such handle, a bad option, a token file that will not do | nothing |
| 2 | **it did not run**: the token refused (401), forbidden (403), the session gone (404), the token at its cap with every session busy (429), the arguments refused, or an error the server answered | nothing |
| 3 | **it may have run**: no answer within `-w`, the connection lost after the request went, a stream that ended without the answer, or a server error (5xx) | nothing |

`MCPC_ERR` says why, whenever the status is not 0. On a 3 the library tells
the server it gave up (`notifications/cancelled`), so the session is not left
busy with work nobody is waiting for.

A **session gone** (404) is said, not repaired: a server restart, or a server
closing an idle session to make room under a token's cap, ends it, and a
session can hold state a new one does not. The handle refuses every later
call without sending; close it and open a new one if the work allows:

```sh
r := mcpc_call "$h" t '{}'
if [ $? = 2 ] && [[ $MCPC_ERR == *"session is gone"* ]]; then
	mcpc_close "$h"
	h := mcpc_open "$url" -t "$tok" && r := mcpc_call "$h" t '{}'
fi
```

The library never sends a call twice. One window is left to `fetch`: a
request on a kept connection that the server closed while idle is sent once
more, which is safe because nothing was read from it -- but a server that ran
a call and then died before a single byte of the answer would see it twice.
A tool whose effect must happen once should take an idempotency key in its
arguments.

## Processes

A handle belongs to the process that opened it. A child process -- `( ... ) &`
or a pipeline stage -- opens its own: a copied handle carries the parent's
count of request ids, so the two would send the same id, and a cancel one
sends for a call it gave up on could stop the other's.

## Servers

It is written to the 2025-11-25 transport: a call answered as JSON or as an
event stream (with notifications and other requests' answers on it skipped,
and data over several lines), a server that keeps no session, and the
`MCP-Protocol-Version` the server chose sent after `initialize`. It is tested
against hibr's own `mcp` and a stand-in written from the specification's text
(`tests/mcpcserve.py`); no third-party server has been run against it yet.

Not done: server-sent requests (sampling, elicitation), resources and prompts,
and the GET stream a server may open for messages of its own. A tool that
needs one of them is not one `mcpc` can call.
