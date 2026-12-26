import {
  chmodSync,
  existsSync,
  mkdtempSync,
  readFileSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  createFakePluginHost,
  makePluginAgentConfigurationContext,
  makeThreadResponse,
} from "@get-bb/plugin-sdk/testing";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import plugin, { pauses } from "../server.ts";

const owner = {
  id: "thr_one",
  title: "Landing page",
  visibility: "visible",
  parentThreadId: null,
  lifecycleOwnerThreadId: null,
  originPluginId: null,
};
type Row = Record<string, unknown>;

let folder: string;
let row: Row | undefined;
let stop: (() => Promise<unknown>) | undefined;

// Stands in for the real command, so no test can ring anyone.
function fakeCommand() {
  const file = join(folder, "call-meat");
  writeFileSync(
    file,
    `#!${process.execPath}
const fs = require("node:fs");
const [name, ...args] = process.argv.slice(2);
const read = (f) => { try { return fs.readFileSync(${JSON.stringify(folder)} + "/" + f, "utf8"); } catch { return ""; } };
const broken = read("broken");
if (broken) { console.error("a line before\\n" + broken); process.exit(1); }
const call = { id: "c1", state: "queued", detail: "", seconds: 0, messaged: false, source: "", created: "" };
if (name === "call") {
  fs.appendFileSync(${JSON.stringify(folder)} + "/log", JSON.stringify({ args, brief: fs.readFileSync(0, "utf8") }) + "\\n");
  console.log(JSON.stringify(call));
} else if (args[0]) {
  const now = read("now") || "{}";
  if (now === "gone") { console.log('{"error": "No such call"}'); process.exit(1); }
  console.log(JSON.stringify({ ...call, ...JSON.parse(now) }, null, 2));
} else console.log(JSON.stringify({ next_call: "now", why: "", calls_today: 0 }));
`,
  );
  chmodSync(file, 0o755);
  return file;
}
const put = (name: string, text: string) =>
  writeFileSync(join(folder, name), text);
const placed = () =>
  existsSync(join(folder, "log"))
    ? readFileSync(join(folder, "log"), "utf8")
        .trim()
        .split("\n")
        .map((line) => JSON.parse(line) as { args: string[]; brief: string })
    : [];

async function start(settings: Row = {}) {
  const warnings: Row[] = [];
  const { bb, harness } = createFakePluginHost({
    pluginId: "call-meat",
    experimental_declaredIconNames: ["phone"],
    settings: { command: fakeCommand(), ...settings },
    sdk: {
      threads: {
        get: async () => row as never,
        list: async () => (row ? [row] : []) as never,
        output: async () =>
          ({ output: "**Done.** See [the page](https://x.test/a)." }) as never,
      },
      plugins: {
        callRpc: async ({ input }: { input: Row }) => {
          warnings.push(input);
          return { channels: ["web"] } as never;
        },
      },
    },
  } as never);
  await plugin(bb);
  stop = () => harness.lifecycle.dispose();
  return { harness, warnings, bb };
}
type Host = Awaited<ReturnType<typeof start>>["harness"];
const arm = (harness: Host, on = true) =>
  harness.behavior.callRpc("arm", { threadId: "thr_one", on });
const armed = (harness: Host) => harness.behavior.callRpc("armed", null);
const settle = (harness: Host) =>
  harness.behavior.emitThreadEvent("thread.idle", {
    thread: makeThreadResponse({ id: "thr_one" }),
    lastAssistantText: null,
  });
const idle = (other: Row = {}): Row => ({
  ...owner,
  runtime: { displayStatus: "idle", failure: null },
  statusChangedAt: Date.now() + 1000,
  hasPendingInteraction: false,
  queuedWork: "none",
  activity: { activeBackgroundAgentCount: 0 },
  ...other,
});
const quiet = () => new Promise((resolve) => setTimeout(resolve, 150));

beforeEach(() => {
  folder = mkdtempSync(join(tmpdir(), "call-meat-"));
  row = idle();
  Object.assign(pauses, { settle: 5, ask: 5, look: 30 });
});
afterEach(async () => {
  await stop?.();
  stop = undefined;
});

test("rings once when an armed thread finishes", async () => {
  const { harness } = await start();
  await arm(harness);
  await settle(harness);
  await vi.waitFor(() => expect(placed()).toHaveLength(1));
  expect(placed()[0]).toEqual({
    args: ["-", "--source=Landing page"],
    brief: "Finished. The agent's last report: Done. See the page.",
  });
  expect(await armed(harness)).toEqual({ ids: [] });
  await settle(harness);
  await quiet();
  expect(placed()).toHaveLength(1);
});

test("two events about one result ring once", async () => {
  const { harness } = await start();
  await arm(harness);
  await Promise.all([settle(harness), settle(harness), settle(harness)]);
  await vi.waitFor(() => expect(placed()).toHaveLength(1));
  await quiet();
  expect(placed()).toHaveLength(1);
});

test("a thread nobody armed stays silent", async () => {
  const { harness } = await start();
  await settle(harness);
  await arm(harness);
  await arm(harness, false);
  await settle(harness);
  await quiet();
  expect(placed()).toEqual([]);
});

test.each([
  ["it was idle before", { statusChangedAt: 1 }],
  ["a message is queued", { queuedWork: "waiting" }],
  ["its agents still work", { activity: { activeBackgroundAgentCount: 1 } }],
  ["it works again", { runtime: { displayStatus: "active", failure: null } }],
])("waits while %s", async (_, state) => {
  const { harness } = await start();
  row = idle(state);
  await arm(harness);
  await settle(harness);
  await quiet();
  expect(placed()).toEqual([]);
  expect(await armed(harness)).toEqual({ ids: ["thr_one"] });
});

test("says that the agent failed or has a question", async () => {
  const { harness } = await start();
  row = idle({ runtime: { displayStatus: "error", failure: null } });
  await arm(harness);
  await settle(harness);
  await vi.waitFor(() => expect(placed()).toHaveLength(1));
  row = idle({
    hasPendingInteraction: true,
    runtime: { displayStatus: "active", failure: null },
  });
  await arm(harness);
  await harness.behavior.emitThreadEvent("interaction.pending", {
    thread: makeThreadResponse({ id: "thr_one" }),
    interaction: {},
  } as never);
  await vi.waitFor(() => expect(placed()).toHaveLength(2));
  expect(placed().map((c) => c.brief)).toEqual([
    "Stopped with an error.",
    "Waits for the owner's answer in BB.",
  ]);
});

test("an archived thread is forgotten", async () => {
  const { harness } = await start();
  await arm(harness);
  row = undefined;
  await settle(harness);
  await vi.waitFor(async () =>
    expect(await armed(harness)).toEqual({ ids: [] }),
  );
  expect(placed()).toEqual([]);
});

test("rings about work that ended while the plugin was off", async () => {
  const { harness } = await start();
  await arm(harness);
  const service = harness.behavior.runService("calls");
  await vi.waitFor(() => expect(placed()).toHaveLength(1));
  service.controller.abort();
  await service.done;
});

test("a call that cannot be placed becomes a notification", async () => {
  const { harness, warnings } = await start();
  put("broken", "The service is not running.");
  await arm(harness);
  await settle(harness);
  await vi.waitFor(() =>
    expect(warnings).toEqual([
      {
        title: "Could not call you: Landing page",
        body: "The service is not running.",
        threadId: "thr_one",
      },
    ]),
  );
});

test.each([
  ["gone", "call-meat was restarted before the call."],
  ['{"state":"failed","detail":"No sign-in"}', "No sign-in"],
])("a lost or failed call becomes a notification: %s", async (now, body) => {
  const { harness, warnings } = await start();
  await harness.behavior.callAgentTool("call_owner", { brief: "Ship it?" }, {
    threadId: "thr_one",
  } as never);
  put("now", now);
  const service = harness.behavior.runService("calls");
  await vi.waitFor(() => expect(warnings).toHaveLength(1));
  expect(warnings[0]!.body).toBe(body);
  await quiet();
  expect(warnings).toHaveLength(1);
  service.controller.abort();
  await service.done;
});

test("no notification if the brief reached Telegram", async () => {
  const { harness, warnings } = await start();
  await harness.behavior.callAgentTool("call_owner", { brief: "Ship it?" }, {
    threadId: "thr_one",
  } as never);
  put("now", '{"state":"failed","detail":"x","messaged":true}');
  const service = harness.behavior.runService("calls");
  await vi.waitFor(async () =>
    expect((await harness.behavior.runCli(["status"])).stdout).toContain(
      "Landing page · failed",
    ),
  );
  expect(warnings).toEqual([]);
  service.controller.abort();
  await service.done;
});

const ask = (harness: Host, brief = "Ship it?") =>
  harness.behavior.callAgentTool("call_owner", { brief }, {
    threadId: "thr_one",
  } as never);

test("an agent's own call replaces the armed one", async () => {
  const { harness } = await start();
  await arm(harness);
  expect(JSON.stringify(await ask(harness, "--wait; $(id)"))).toContain(
    "queued",
  );
  await settle(harness);
  await quiet();
  expect(placed()).toEqual([
    { args: ["-", "--source=Landing page"], brief: "--wait; $(id)" },
  ]);
});

test.each([
  ["a child thread", { parentThreadId: "thr_up" }],
  ["a hidden thread", { visibility: "hidden" }],
  ["a thread of another plugin", { originPluginId: "kabanchik" }],
])("%s cannot ring", async (_, other) => {
  const { harness } = await start();
  row = idle(other);
  expect(await ask(harness)).toMatchObject({ isError: true });
  expect(placed()).toEqual([]);
});

test("the tool is only in threads of the owner and can be turned off", async () => {
  const { harness } = await start();
  const tools = async (other: Row = {}) => {
    const base = makePluginAgentConfigurationContext();
    const got = await harness.behavior.resolveAgentConfiguration({
      ...base,
      ...other,
    } as never);
    return JSON.stringify(got).includes("call_owner");
  };
  const { thread } = makePluginAgentConfigurationContext();
  expect(await tools()).toBe(true);
  expect(await tools({ origin: { kind: null, pluginId: "x" } })).toBe(false);
  expect(await tools({ thread: { ...thread, parentThreadId: "thr_up" } })).toBe(
    false,
  );
  await harness.behavior.setSettings({ agents: false });
  expect(await tools()).toBe(false);
  expect(await ask(harness)).toMatchObject({ isError: true });
});

test("a missing command is explained", async () => {
  const { harness } = await start({ command: "/nowhere/call-meat" });
  expect(JSON.stringify(await ask(harness))).toContain("Set its full path");
  expect((await harness.behavior.runCli(["status"])).stdout).toContain(
    "BB cannot find the command",
  );
});
