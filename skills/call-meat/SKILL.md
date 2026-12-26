---
name: call-meat
description: Ring the owner on Telegram and put ChatGPT Dot on the line to talk over a result. Use when the owner asked for a call, for example "call me when it's done", or allowed calls and a long job is now blocked on a decision only they can make. Skip routine progress, questions that can wait and anything a chat reply answers.
---

# Call the owner

This rings a real phone. Call only if the owner asked for it in this task or gave standing permission.

1. Finish everything that doesn't need the owner, and post your report where they'll read it.
2. Write a brief of one to three sentences in the owner's language: what's done, what's left, what they have to decide. Dot knows only what the brief says. It goes to ChatGPT, so leave out secrets, tokens, private messages and file contents.
3. Ask for the call. `--source` is the name of the project or task:

   ```sh
   call-meat call - --source "Landing page" --wait <<'BRIEF'
   The page is live and tests pass. Decide whether to keep the old domain.
   BRIEF
   ```

   `--wait` returns after the call, which can take a while and also waits for quiet hours. Run it in the background, or leave it out if you don't need the result.
4. Read `state` in the result: `answered`, `no_answer`, `declined`, `busy`, `failed` or `cancelled`. If `messaged` is true, the owner also got the brief as a Telegram message.

Don't call again after `declined`, `busy` or `no_answer`. After `failed`, report `detail` to the owner in the chat.

You can't hear the conversation. An answered call doesn't approve anything, so wait until the owner tells you what they decided.

`call-meat status` shows the queue. `call-meat cancel ID` drops a call that hasn't started.
