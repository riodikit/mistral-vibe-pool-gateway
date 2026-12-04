# Wire compatibility

What the gateway sends on the wire matters more than what it computes. A client
library does not read this code; it reads headers, chunk boundaries and JSON
shapes. Anything that differs from a native provider is a difference the caller
has to work around, so this file records what was matched and what was measured.

## Streaming

A stream is framed with `Transfer-Encoding: chunked` and the connection is kept
alive. The end of a stream is the zero-length chunk, not a socket close.

This matters in three places:

- **Buffering proxies.** nginx and Cloudflare hold a response that has neither a
  length nor chunked framing, so a stream behind them arrives all at once at the
  end. Chunked framing is what lets each event through as it is written.
- **Connection reuse.** An agent loop makes one call per turn. Marking the end of
  a response by closing the socket forced a new TCP connection every time, which
  showed up as extra latency on every turn of a long session.
- **`X-Accel-Buffering: no`** is sent alongside it, which nginx honours even when
  its own buffering is on by default.

Each event is written as its own chunk and flushed immediately. Events are split
on the blank line that terminates an SSE frame, so a JSON payload split across
two reads is never emitted half-written.

Measured with the OpenAI SDK and with raw sockets: 61–303 events per response,
median gap under 1 ms, largest gap around 80 ms while the model is thinking.

## Usage on the final chunk

`stream_options.include_usage` is added when the caller did not ask for it,
because clients that count tokens read the totals from that last chunk and would
otherwise report zero.

That chunk carries `usage` with the totals. Mistral includes a `choices` entry
with it; `finalize_usage_chunk()` adds an empty-delta placeholder when it does
not, matching what OpenAI sends, so a client indexing `choices[0]` does not throw
on the very chunk that carries the billing numbers.

## Errors

An upstream error is unwrapped before it is forwarded. Mistral answers with a
JSON envelope whose `message` field is itself a JSON document; forwarding that
raw put a JSON string where a sentence belongs, and a client printing
`error.message` showed `{"object":"error",...}` to the reader.

Now the inner message is extracted, and an unknown model is named explicitly:

```json
{"error": {"message": "Invalid model: nope-xyz", "type": "upstream_error", "code": 400}}
```

## CORS

`OPTIONS` is answered so a browser-based client can call the gateway at all: a
JSON POST triggers a preflight, and without an answer the real request is never
sent.

Origins are not wildcarded. A wildcard would let any page open in the browser
spend this account's quota, so only loopback origins are allowed by default, and
`CORS_ORIGINS` (comma-separated) opts specific others in.

## Request bodies

Both framings are accepted. A chunked request body is read rather than answered
with `411`, and both paths are bounded by `MAX_BODY_BYTES` (64 MB by default), so
a runaway caller cannot make the gateway allocate without limit.

`Content-Type: application/json; charset=utf-8` is accepted; only the bare media
type is compared.

## Traceability

Every response carries `X-Request-Id`, which is the feed id, so a caller can
quote it and the same request can be found in the panel's Request tab.

`X-Pool-Key` and the `X-Pool-*` rate-limit headers are gateway-specific and are
sent in addition to the standard ones, never instead of them.

## Interruption

A caller that hangs up mid-stream is recorded as `putus` with the reason
`klien berhenti`, and the tokens already spent are still written to usage. This is
distinguished from an upstream failure, which is also `putus` but carries the
transport error instead.
