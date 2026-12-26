An agent that finishes while you're out can wait hours for a one-word answer. With this plugin it rings you on Telegram, and ChatGPT Dot is on the line, already told what happened.

## What you get

- **Call me when done** in the menu of every thread. Your phone rings once, when the agent finishes, fails or has a question.
- A `call_owner` tool for your agents. Write "call me when you're done" and the agent briefs Dot itself.
- `bb call-meat status` with the next call, the threads that will ring and the recent calls.
- A BB notification if a call fails and the brief didn't reach Telegram.

With the Dot Bridge plugin, Dot can also look at your threads and send them tasks during the call.

## Requirements

- [call-meat](https://github.com/insearcher/call-meat) running on the same machine as your BB server, in Docker or on Linux.
- A ChatGPT account with Dot. Calls count towards its voice limits.
- A second Telegram account that rings you.

## Before you install

call-meat presses buttons in the official ChatGPT app for you. OpenAI or Telegram may limit your accounts for that. Titles, reports and briefs of the threads you turn on go to OpenAI.
