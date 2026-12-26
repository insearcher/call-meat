<p align="center">
  <img src="docs/banner.png" width="820" alt="A steak with a ringing telephone handset for a bone. call-meat: your agent finishes, your phone rings, you talk it over with ChatGPT Dot.">
</p>

<p align="center">
  <a href="https://github.com/insearcher/call-meat/actions/workflows/check.yml"><img src="https://github.com/insearcher/call-meat/actions/workflows/check.yml/badge.svg" alt="Check"></a>
  <a href="https://github.com/insearcher/call-meat/releases"><img src="https://img.shields.io/github/v/release/insearcher/call-meat" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
</p>

An agent that finishes while you're out can wait hours for a one-word answer. call-meat lets it ring you on Telegram. You pick up, and [ChatGPT Dot](https://learn.chatgpt.com/docs/dots/channels) is on the line, already told what happened and what you need to decide.

```sh
call-meat call "The migration is done, but two tables conflict. Which copy wins?"
```

It works with any agent or script that can run a command. The meat is you.

[Quick start](#quick-start) · [Let your agents call](#let-your-agents-call) · [Settings](#settings) · [Privacy](#privacy-and-safety) · [How it works](docs/how-it-works.md)

## What happens on a call

```mermaid
sequenceDiagram
    participant A as Your agent
    participant C as call-meat
    participant D as Dot in the ChatGPT app
    participant T as Your Telegram
    A->>C: call "Tests pass. Ship it?"
    C->>D: sends the brief to the chat
    C->>T: rings from a second account
    T-->>C: you pick up
    C->>D: presses Call
    D->>T: "Hi, your tests pass. Should we ship?"
    T->>D: you talk, both ways, live
```

If you don't answer, or something breaks, the brief arrives as a Telegram message. News from several agents shares one call. You can set quiet hours, a pause between calls and a daily limit.

> [!WARNING]
> **You risk your accounts.** call-meat presses buttons in the official ChatGPT app for you. OpenAI's [terms](https://openai.com/policies/row-terms-of-use/) forbid extracting output automatically and bypassing protective measures, and this kind of automation may fall under them. Telegram may limit accounts used for automation, and its [API terms](https://core.telegram.org/api/terms) restrict using Telegram data for AI. An update on either side can also break call-meat at any time. If the app asks whether you are human, call-meat leaves that to you.

## Quick start

You need:

- **Docker** on a computer that stays on, x64 or ARM64, with 5 GB of free disk. We've made real calls from Docker on an Apple Silicon Mac. On Linux, automatic tests run in Docker without accounts. Nobody has tried Windows yet.
- **A ChatGPT account with Dot.** Calls count towards Dot's voice limits, so there's no API bill.
- **A second Telegram account** that will ring you, because Telegram bots can't place calls. Get API keys for it at [my.telegram.org](https://my.telegram.org).

```sh
git clone https://github.com/insearcher/call-meat
cd call-meat
./call-meat setup
./call-meat start
./call-meat call "This is a test. Ask me how the setup went." --wait
```

`setup` downloads the ChatGPT app from OpenAI, asks for your Telegram username and the API keys, and takes you through both sign-ins. If it stops halfway, run it again and it picks up where it left off.

For ChatGPT it prints a local address and a one-time password. Open the address, sign in on that screen, open your Dot and close the app. **Keep only one Dot in this account's app:** call-meat calls whichever chat the app opens. On a server, first run `ssh -L 6097:127.0.0.1:6097 your-server` on your own computer.

In your own Telegram, let the second account call you under **Settings → Privacy → Calls**.

## Let your agents call

Put the command on your PATH and give your agents the [skill](skills/call-meat/SKILL.md), which tells them when a call is worth it and how to write a brief. For Claude Code:

```sh
ln -s "$PWD/call-meat" ~/.local/bin/call-meat
cp -r skills/call-meat ~/.claude/skills/
```

Then say when you want to be called:

> Fix the failing tests and call me when you're done.

### BB

If you run agents in [BB](https://getbb.app), install the [plugin](bb-plugin/README.md) instead of the skill. Every thread gets **Call me when done** in its menu, and your agents can call from any connected machine. With [Dot Bridge](https://github.com/insearcher/bb-plugin-dot-bridge), Dot can also look at their work and hand them tasks while you talk.

## Commands

| Command | What it does |
| --- | --- |
| `call-meat call "BRIEF" [--source NAME] [--wait]` | Queue a call. A brief of `-` is read from stdin. With `--wait`, the exit code is 0 only if you answered |
| `call-meat status [ID]` | Show the queue or one call |
| `call-meat cancel ID` | Drop a call that hasn't started |
| `call-meat check` | Test the sign-ins, the app and the sound without calling |
| `call-meat login chatgpt` or `telegram` | Sign in again |
| `call-meat start`, `stop`, `logs` | Run the service, stop it, follow its log |
| `call-meat config` | Edit the settings |

With `--wait` you get the result as JSON. `state` is `answered`, `no_answer`, `declined`, `busy`, `failed` or `cancelled`:

```json
{
  "id": "05f27372e78e", "state": "answered", "detail": "", "seconds": 40,
  "messaged": false, "source": "Database", "created": "2026-12-26T19:08:15+00:00"
}
```

Programs can use the same queue through a [private HTTP socket](docs/how-it-works.md#http-api).

## Settings

`call-meat config` opens `config.toml` in your editor.

| Setting | Default | Meaning |
| --- | --- | --- |
| `owner` | | Your Telegram username, the only account that can be called |
| `timezone`, `quiet_hours` | `"UTC"`, none | For example `"Europe/Berlin"` and `"23:00-09:00"`. Calls wait until quiet hours end |
| `ring_seconds` | 45 | How long to ring |
| `max_call_minutes` | 30 | When to hang up |
| `min_gap_seconds` | 120 | Pause between calls. Requests made meanwhile share the next one |
| `max_calls_per_day` | 20 | Later requests wait for the next day |
| `message_if_missed` | true | Write the brief on Telegram if the call fails or Dot didn't get it |
| `dot_intro` | | What Dot reads before the brief |

## Privacy and safety

- Only the account in `owner` can be called. A request can't change it.
- Whoever picks up your phone talks to your Dot.
- Briefs and conversations go to OpenAI, so keep secrets out of briefs. call-meat passes the sound on live and never records it.
- The app runs in its own container with its sandbox on. It can't see your desktop or microphone.
- call-meat finds the buttons and the message box through the accessibility interface. It doesn't read your chat.
- The Docker volume `data` holds both sign-ins. Anyone who can read it can use your ChatGPT and the second Telegram account.

## When something goes wrong

Start with `call-meat check`, then look at `call-meat logs`.

| Message | What to do |
| --- | --- |
| No Call button in the ChatGPT app | Run `call-meat login chatgpt`, open your Dot and close the app |
| the owner's privacy settings do not allow calls from this account | In your own Telegram, let the second account call you |
| A call, a check or a sign-in is already running | Wait for it to finish |

To update, run `git pull` and `./call-meat start`.

## Questions

**Will OpenAI build this into Dot?** Its [docs](https://learn.chatgpt.com/docs/dots/channels) say that calls initiated by your dot "are planned for after launch". Once that ships, you may not need call-meat.

**Can I run it without Docker?** Yes, on Linux. See [Linux without Docker](docs/linux.md).

**Can I share the image I built?** No. It contains the ChatGPT app, which only OpenAI may distribute.

## Contributing

Bug reports from machines we haven't tried help the most, above all Windows. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to run the tests, which make a whole call on your computer without any accounts.

## License

[MIT](LICENSE). Calls use [py-tgcalls](https://github.com/pytgcalls/pytgcalls) and [NTgCalls](https://github.com/pytgcalls/ntgcalls), both LGPL-3.0. `docker/seccomp.json` is [Docker's default profile](https://github.com/moby/profiles) (Apache-2.0) with one rule added. This is an independent project, not affiliated with OpenAI or Telegram.
