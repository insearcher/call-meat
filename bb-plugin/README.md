# call-meat for BB

Your [BB](https://getbb.app) agent finishes, your Telegram rings, and you talk it over with ChatGPT Dot.

![The menu of a thread in BB with the item Call me when done](screenshots/menu.png)

## Set up

1. Set up [call-meat](../README.md#quick-start) on the machine that runs your BB server, start it and make a test call.
2. Put the command where BB can find it: `ln -s "$PWD/call-meat" ~/.local/bin/call-meat`.
3. Install the plugin:

   ```sh
   bb plugin install git:https://github.com/insearcher/call-meat.git@main --plugin call-meat
   ```

4. Run `bb call-meat status`. It should say `Next call: now`.

If BB can't find the command, put its full path in the settings of the plugin.

## Get a call

**From the menu.** Open the menu of a thread and choose **Call me when done**. The phone rings once: when the agent finishes, stops with an error, or has had a question open for a minute. Until then the thread shows **Will call you** at the top. Press it to change your mind. Dot gets the title of the thread and the beginning of the last report.

**From the chat.** Write "call me when you're done". The agent gets a `call_owner` tool and writes the brief itself, so it can say what you need to decide. It works from every machine connected to your BB. Threads that were already open get the tool when their session starts again.

Add [Dot Bridge](https://github.com/insearcher/bb-plugin-dot-bridge) and Dot can also look at your threads and send them tasks while you talk. Open the threads you want to discuss in its settings.

## Good to know

- Titles, reports and briefs go to OpenAI. Don't turn calls on for a thread that holds secrets.
- Only threads you started get the tool. Child threads and threads created by plugins don't, because other people may write there. You can turn the tool off in the settings.
- Quiet hours, pauses and the daily limit come from the [settings of call-meat](../README.md#settings).
- If a call fails and the brief didn't reach Telegram either, BB sends you a notification.
- The menu call waits for queued messages and background agents. It doesn't wait for commands left running in the background, such as a dev server.

`bb call-meat status` shows when the next call may start, which threads will ring and how the last 20 calls ended.

## Development

```sh
npm ci --ignore-scripts
npm run check
npm test
```

The tests use a fake `call-meat` command, so they never ring anyone.
