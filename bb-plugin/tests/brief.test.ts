import { expect, test } from "vitest";
import { briefOf } from "../lib/brief.ts";

test("markdown and code are left out", () => {
  expect(
    briefOf(
      "done",
      "## Result\n- **Two** `tests` fail, see [log](https://x.test)\n```sh\nrm -rf /\n```\nFix them?",
    ),
  ).toBe(
    "Finished. The agent's last report: Result Two tests fail, see log Fix them?",
  );
  expect(briefOf("done", null)).toBe("Finished.");
  expect(briefOf("done", "```\nonly code")).toBe("Finished.");
});

test("a long report ends at a sentence and fits the limit of the service", () => {
  const text = briefOf("done", "Esto es una frase. ".repeat(400));
  expect(text.length).toBeLessThanOrEqual(1500);
  expect(text.endsWith("frase.")).toBe(true);
  expect(briefOf("done", "word ".repeat(900)).endsWith("word…")).toBe(true);
  expect(briefOf("done", "x".repeat(5000)).length).toBeLessThanOrEqual(1500);
});
