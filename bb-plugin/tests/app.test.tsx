// @vitest-environment jsdom
import { loadPluginApp, renderSlot } from "@get-bb/plugin-sdk/testing/app";
import { expect, test, vi } from "vitest";

test("the menu turns the call on and the header shows it", async () => {
  const app = await loadPluginApp(() => import("../app.tsx"));
  const [menu, header] = app.threadActions as never as {
    placement?: string;
    item(input: unknown): null | {
      label: string;
      disabled?: boolean;
      run(): Promise<void>;
    };
  }[];
  const arm = vi.fn(async () => {});
  const thread = { id: "thr_one", archivedAt: null };
  const off = { thread, data: { ids: [], arm } };
  const on = { thread, data: { ids: ["thr_one"], arm } };

  expect(menu!.item({ thread, data: { arm } })?.disabled).toBe(true);
  expect(menu!.item(off)?.label).toBe("Call me when done");
  await menu!.item(off)!.run();
  expect(arm).toHaveBeenLastCalledWith("thr_one", true);
  expect(menu!.item({ ...off, thread: { ...thread, archivedAt: 1 } })).toBe(
    null,
  );

  expect(header!.placement).toBe("header");
  expect(header!.item(off)).toBe(null);
  expect(header!.item(on)?.label).toBe("Will call you");
  await header!.item(on)!.run();
  expect(arm).toHaveBeenLastCalledWith("thr_one", false);
});

test("the menu follows changes made elsewhere", async () => {
  const app = await loadPluginApp(() => import("../app.tsx"));
  const [menu] = app.threadActions as never as {
    useData(): { ids?: string[]; arm(id: string, on: boolean): Promise<void> };
  }[];
  let ids = ["thr_one"];
  const arm = vi.fn(async () => null);
  function Probe() {
    const data = menu!.useData();
    return (
      <button onClick={() => void data.arm("thr_two", true)}>
        {data.ids?.join() ?? "loading"}
      </button>
    );
  }
  const slot = renderSlot(
    { component: Probe } as never,
    {} as never,
    {
      rpc: { armed: () => ({ ids }), arm },
    } as never,
  );
  const button = await slot.findByText("thr_one");
  button.click();
  await vi.waitFor(() =>
    expect(arm).toHaveBeenCalledWith({ threadId: "thr_two", on: true }),
  );
  ids = ["thr_one", "thr_two"];
  await slot.behavior.emitRealtime("armed", null);
  await slot.findByText("thr_one,thr_two");
});
