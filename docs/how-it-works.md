# How it works

Dot has no calling API, so call-meat runs the [ChatGPT Linux app](https://learn.chatgpt.com/docs/linux/linux-app) and uses it the way a person would.

1. A request goes into a queue in the service. One call runs at a time, in its own process, because the native call library can crash.
2. The process opens the app on a virtual screen (Xvfb) with its own home folder, session bus and sound server.
3. It waits until the app shows one Call button and no call in progress, then pastes the brief into the message box and presses Send.
4. The second Telegram account rings you. Dot isn't called until you pick up, so a missed call uses none of its voice time.
5. When you answer, the process presses Call and connects the sound both ways.
6. It watches the End button. When either side hangs up, or the time limit is reached, it ends both calls and closes the app.

## Buttons

`controls.py` finds buttons over AT-SPI, the interface that screen readers use. A button counts only if its process, role, place in the window, state and exact label all match. If two match, nothing is pressed. Call is never pressed twice for one phone call.

A new version of the app can rename a button, so the `Dockerfile` fixes the version and its checksums.

## Sound

The app's speaker is a PulseAudio null sink. Its microphone is a pipe that takes your voice in frames of 10 ms as they arrive from Telegram. There is no timer in between, because two clocks drift apart and cut the sound. If a side falls behind, old sound is skipped so that the delay doesn't grow.

On our test machine the relay added 1 to 9 ms to the owner's voice. The rest of the delay comes from Telegram, ChatGPT and the network.

After every call the service logs who hung up, whether it heard each side, and how many milliseconds it skipped in which second:

```json
{"event": "ended", "by": "owner", "seconds": 40, "heard": {"owner": true, "dot": true}, "dropped": {"owner": {}, "dot": {}}}
```

## HTTP API

The service listens on a Unix socket in a folder that only its user can open. There is no network port. The socket is `/data/state/api.sock` in the container and `~/.local/share/call-meat/api.sock` without Docker.

```sh
curl --unix-socket ~/.local/share/call-meat/api.sock http://x/calls \
  -H 'Content-Type: application/json' -d '{"brief": "Tests pass. Ship it?", "source": "Site"}'
```

| Request | What it does |
| --- | --- |
| `POST /calls` | Queue a call. `brief` has 1 to 1500 characters, `source` is optional |
| `GET /calls/ID?wait=60` | The state of a call. `wait` holds the answer for up to 60 seconds until the call is over |
| `DELETE /calls/ID` | Drop a call that hasn't started |
| `GET /status` | The queue, the current call and when the next one may start |
