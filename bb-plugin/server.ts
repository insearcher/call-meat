import { setTimeout as sleep } from "node:timers/promises";
import {
  cliCommand,
  defineCli,
  defineRpcContract,
  type BbPluginApi,
} from "@get-bb/plugin-sdk";
import { z } from "zod";
import { briefOf } from "./lib/brief.ts";
import { final, look, next, place, Problem } from "./lib/call-meat.ts";

// Threads that will ring the owner once. The app imports only the type.
export const contract = defineRpcContract({
  armed: {
    input: z.null(),
    output: z.object({ ids: z.array(z.string()) }),
  },
  arm: {
    input: z.object({ threadId: z.string(), on: z.boolean() }).strict(),
    output: z.null(),
  },
});

const tool = "call_owner";
const kept = 20;
const giveUp = 24 * 3_600_000;

type Thread = { id: string; title: string | null };
type Placed = {
  id: string;
  threadId: string;
  title: string;
  at: number;
  state: string;
};

// Never use titleFallback. It can contain the start of a conversation.
const titleOf = (t: Thread) => t.title?.trim() || "Untitled";

export const pauses = {
  settle: 10_000, // a queued message may start the next turn at once
  ask: 60_000, // an owner who is at the screen answers there
  look: 20_000,
};

export default async function plugin(bb: BbPluginApi) {
  const settings = bb.settings.define({
    command: {
      type: "string",
      label: "call-meat command",
      description:
        "Its name, or the full path if BB cannot find it. call-meat must run on the same machine as the BB server.",
      experimental_schema: z.string().trim().min(1),
      default: "call-meat",
    },
    agents: {
      type: "boolean",
      label: "Let agents call you",
      description:
        "Gives the call_owner tool to threads you started. Child threads and threads created by plugins never get it.",
      default: true,
    },
  });
  const command = async () => (await settings.get()).command;
  let agents = (await settings.get()).agents;
  settings.onChange((now) => {
    agents = now.agents;
  });

  // One writer at a time, or two events could lose each other's change.
  let last: Promise<unknown> = Promise.resolve();
  function change<T, R>(key: string, empty: T, edit: (value: T) => [T, R]) {
    const done = last.then(async () => {
      const [value, result] = edit((await bb.storage.kv.get<T>(key)) ?? empty);
      await bb.storage.kv.set(key, value);
      return result;
    });
    last = done.catch(() => {});
    return done;
  }

  // Threads that ring once: id and the time they were turned on.
  type Armed = Record<string, number>;
  const armed = async () => (await bb.storage.kv.get<Armed>("armed")) ?? {};
  async function arm(threadId: string, on: boolean) {
    const was = await change<Armed, boolean>("armed", {}, (all) => {
      const { [threadId]: at, ...rest } = all;
      return [on ? { ...rest, [threadId]: Date.now() } : rest, at != null];
    });
    bb.realtime.publish("armed", null);
    return was;
  }

  const calls = async () => (await bb.storage.kv.get<Placed[]>("calls")) ?? [];
  async function ring(t: Thread, brief: string) {
    const { id, state } = await place(await command(), brief, titleOf(t));
    const row = {
      id,
      state,
      threadId: t.id,
      title: titleOf(t),
      at: Date.now(),
    };
    await change<Placed[], void>("calls", [], (all) => [
      [row, ...all.filter((c) => c.id !== id)].slice(0, kept),
      undefined,
    ]);
  }

  // The phone cannot say that the phone is broken, so BB does.
  async function warn(threadId: string, title: string, why: string) {
    bb.log.warn(`No call about ${threadId}: ${why}`);
    try {
      await bb.sdk.plugins.callRpc({
        pluginId: "push-notifications",
        method: "notifications.send",
        input: { title: `Could not call you: ${title}`, body: why, threadId },
        outputSchema: z.object({ channels: z.array(z.string()) }),
        signal: AbortSignal.timeout(5000),
      });
    } catch {
      bb.log.warn("The notification about it was not sent either");
    }
  }

  async function check(threadId: string) {
    const at = (await armed())[threadId];
    if (at == null) return;
    // Archived and deleted threads are not in the list.
    const [t] = await bb.sdk.threads.list({
      threadIds: [threadId],
      archived: false,
      limit: 1,
    });
    if (!t) return void (await arm(threadId, false));
    const { displayStatus } = t.runtime;
    const reason = t.hasPendingInteraction
      ? "asks"
      : t.statusChangedAt < at ||
          t.queuedWork === "waiting" ||
          t.activity.activeBackgroundAgentCount > 0 // their reports wake it
        ? undefined
        : displayStatus === "idle"
          ? "done"
          : displayStatus === "error"
            ? "failed"
            : undefined;
    // Turned off first, so one result never rings twice.
    if (!reason || !(await arm(threadId, false))) return;
    try {
      const report =
        reason === "done"
          ? (await bb.sdk.threads.output({ threadId })).output
          : null;
      await ring(t, briefOf(reason, report));
    } catch (error) {
      await warn(
        threadId,
        titleOf(t),
        error instanceof Problem
          ? error.message
          : "BB could not prepare the call.",
      );
    }
  }

  const timers = new Set<NodeJS.Timeout>();
  function later(threadId: string, ms: number) {
    const timer = setTimeout(() => {
      timers.delete(timer);
      check(threadId).catch(() => bb.log.warn(`Could not check ${threadId}`));
    }, ms);
    timers.add(timer);
  }
  bb.onDispose(() => timers.forEach(clearTimeout));
  bb.events.on("experimental_thread.settled", ({ thread, outcome }) => {
    if (outcome !== "cancelled") later(thread.id, pauses.settle);
  });
  bb.events.on("interaction.pending", ({ thread }) =>
    later(thread.id, pauses.ask),
  );

  // Follows calls to the end. A lost or failed one must not pass unnoticed.
  bb.background.service("calls", {
    async start(signal) {
      // Threads may have finished while the plugin was not running.
      for (const id of Object.keys(await armed())) later(id, pauses.settle);
      while (!signal.aborted) {
        for (const row of await calls()) {
          if (final.includes(row.state) || row.state === "lost") continue;
          let state = row.state;
          let why = "";
          try {
            const now = await look(await command(), row.id);
            state = now?.state ?? "lost";
            if (!now) why = "call-meat was restarted before the call.";
            else if (state === "failed" && !now.messaged)
              why = now.detail || "The call failed.";
          } catch {
            if (Date.now() - row.at < giveUp) continue;
            state = "lost";
            why = "call-meat stopped answering.";
          }
          if (state === row.state) continue;
          await change<Placed[], void>("calls", [], (all) => [
            all.map((c) => (c.id === row.id ? { ...c, state } : c)),
            undefined,
          ]);
          if (why) await warn(row.threadId, row.title, why);
        }
        await sleep(pauses.look, undefined, { signal }).catch(() => {});
      }
    },
  });

  bb.rpc.register(contract, {
    armed: async () => ({ ids: Object.keys(await armed()) }),
    arm: async ({ threadId, on }) => {
      await arm(threadId, on);
      return null;
    },
  });

  // Children report to their parent, and threads of other plugins may belong
  // to other people.
  bb.agents.configure(({ thread, origin }) => ({
    tools: agents && !thread.parentThreadId && !origin.pluginId ? [tool] : [],
    skills: [],
  }));
  bb.agents.registerTool({
    name: tool,
    description:
      "Ring the owner's phone and put ChatGPT Dot on the line to talk over a result. Use it only when the owner asked for a call in this thread, for example “call me when it's done”, or allowed calls and a long job is now blocked on a decision only they can make. Skip routine progress, questions that can wait and anything a chat reply answers. First finish everything that does not need the owner. Call once per result.",
    presentation: {
      label: { pending: "Calling you", completed: "Asked for a call" },
      icon: { glyph: "call-meat/phone" },
    },
    parameters: z.object({
      brief: z
        .string()
        .trim()
        .min(1)
        .max(1500)
        .describe(
          "One to three sentences in the owner's language: what is done, what is left, what they have to decide. Dot knows only what the brief says. It goes to OpenAI, so leave out secrets, tokens, private messages and file contents.",
        ),
    }),
    async execute({ brief }, { threadId }) {
      const refuse = (text: string) => ({
        isError: true,
        content: [{ type: "text" as const, text }],
      });
      const t = await bb.sdk.threads.get({ threadId });
      if (
        !agents ||
        t.visibility !== "visible" ||
        t.parentThreadId ||
        t.lifecycleOwnerThreadId ||
        t.originPluginId
      )
        return refuse("The owner does not take calls from this thread.");
      try {
        await ring(t, brief);
      } catch (error) {
        if (!(error instanceof Problem)) throw error;
        return refuse(`No call: ${error.message} Tell the owner in the chat.`);
      }
      await arm(threadId, false); // this call replaces the one from the menu
      return "The call is queued. Write your report in the chat and end your turn. You cannot hear the conversation, and an answered call approves nothing: wait until the owner tells you what they decided.";
    },
  });

  bb.cli.register(
    defineCli({
      name: "call-meat",
      summary: "Calls to the owner about BB threads",
      commands: {
        status: cliCommand({
          summary: "The next call, threads that will ring and recent calls",
          async run() {
            const [soon, waiting, recent] = await Promise.all([
              next(await command()).then(
                (n) => "Next call: " + n.next_call + (n.why && ` (${n.why})`),
                (e) => (e instanceof Problem ? e.message : "No answer."),
              ),
              armed(),
              calls(),
            ]);
            return {
              exitCode: 0,
              stdout: [
                soon,
                "Will ring: " +
                  (Object.keys(waiting).join(", ") || "no threads"),
                recent.length ? "Recent calls:" : "No calls yet.",
                ...recent.map(
                  (c) =>
                    `- ${new Date(c.at).toISOString().slice(0, 16)}Z · ${c.title} · ${c.state}`,
                ),
              ].join("\n"),
            };
          },
        }),
      },
    }),
  );
}
