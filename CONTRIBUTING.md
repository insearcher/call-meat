# Contributing

Tell us how call-meat behaves on your machine. We've used it on an Apple Silicon Mac and Ubuntu 24.04, so reports from Windows and other Linux distributions are especially useful. [Open an issue](https://github.com/insearcher/call-meat/issues/new/choose) with the output of `call-meat check`.

## Run the tests

You don't need a ChatGPT or Telegram account. In Docker:

```sh
docker build --target test -t call-meat-test .
docker run --rm --init --security-opt seccomp="$PWD/docker/seccomp.json" call-meat-test
```

On Linux with the [tools installed](docs/linux.md) and Chrome or Chromium:

```sh
uv sync
uv run ruff check .
uv run pytest
```

`tests/test_live.py` makes a whole call with the real call library, screen and sound server. A local page stands in for the ChatGPT app, and a second instance of the library stands in for your phone. The phone plays 440 Hz and the page 660 Hz, and each has to hear the other without an echo.

## Update the ChatGPT app

Change the version and both checksums in the `Dockerfile`. The checks on GitHub show whether the new version still opens. They have no account and can't see the Call button, so make one real call before you merge.

## Before you send a pull request

- Open an issue first if the change is large.
- Keep call-meat small. It does one thing, and OpenAI may soon do it itself.
- We won't merge code that answers "are you human" checks, hides the automation or lets a request choose whom to call.
- Leave names, keys, session files and chat text out of issues, logs and tests.
