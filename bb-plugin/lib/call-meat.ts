import { execFile } from "node:child_process";
import { z } from "zod";

// Shown to the agent and to the owner as is.
export class Problem extends Error {}

const call = z.object({
  id: z.string(),
  state: z.string(),
  detail: z.string(),
  messaged: z.boolean(),
});
export type Call = z.infer<typeof call>;

export const final = [
  "answered",
  "no_answer",
  "declined",
  "busy",
  "failed",
  "cancelled",
];

// The command works the same with Docker and without it, the socket does not.
function run(command: string, args: string[], input = "") {
  return new Promise<{ code: number; out: string; error: string }>(
    (resolve, reject) => {
      const child = execFile(
        command,
        args,
        { timeout: 30_000 },
        (error, out, stderr) => {
          if (error && typeof error.code !== "number")
            return reject(
              new Problem(
                error.code === "ENOENT"
                  ? `BB cannot find the command ${command}. Set its full path in the settings of the call-meat plugin.`
                  : `The command ${command} did not finish.`,
              ),
            );
          resolve({
            code: error ? Number(error.code) : 0,
            out,
            error: stderr.trim().split("\n").at(-1)?.slice(0, 300) ?? "",
          });
        },
      );
      child.stdin?.on("error", () => {}); // it may exit before reading
      child.stdin?.end(input);
    },
  );
}

function parse<T>(schema: z.ZodType<T>, out: string) {
  try {
    return schema.parse(JSON.parse(out));
  } catch {
    throw new Problem("call-meat gave an answer the plugin does not know.");
  }
}

export async function place(command: string, brief: string, source: string) {
  const got = await run(command, ["call", "-", `--source=${source}`], brief);
  if (got.code)
    throw new Problem(got.error || "call-meat did not take the call.");
  return parse(call, got.out);
}

// Undefined when the service restarted: its queue lives in memory.
export async function look(command: string, id: string) {
  const got = await run(command, ["status", id]);
  if (got.code && got.out.includes("No such call")) return;
  if (got.code) throw new Problem(got.error || "call-meat did not answer.");
  return parse(call, got.out);
}

export async function next(command: string) {
  const got = await run(command, ["status"]);
  if (got.code) throw new Problem(got.error || "call-meat did not answer.");
  return parse(z.object({ next_call: z.string(), why: z.string() }), got.out);
}
