import { useCallback, useEffect, useState } from "react";
import {
  definePluginApp,
  experimental_THREAD_ACTION_GROUPS as groups,
  useRealtime,
  useRealtimeConnectionState,
  useRpc,
} from "@get-bb/plugin-sdk/app";
import type { contract } from "./server.ts";

const icon = "call-meat/phone";

function useArmed() {
  const rpc = useRpc<typeof contract>();
  const link = useRealtimeConnectionState();
  const [ids, setIds] = useState<string[]>();
  const load = useCallback(
    () =>
      void rpc.call("armed").then(
        (got) => setIds(got.ids),
        () => {},
      ),
    [rpc],
  );
  // Signals are lost while the page is offline.
  useEffect(load, [load, link]);
  useRealtime("armed", load);
  return {
    ids,
    arm: async (threadId: string, on: boolean) => {
      await rpc.call("arm", { threadId, on });
    },
  };
}

export default definePluginApp((app) => {
  app.slots.experimental_threadAction({
    id: "call",
    title: "Call me when done",
    icon,
    group: groups.state,
    useData: useArmed,
    item: ({ thread, data }) => {
      const on = data.ids?.includes(thread.id) ?? false;
      if (thread.archivedAt != null) return null;
      return {
        label: on ? "Don't call me" : "Call me when done",
        detail: on ? undefined : "Rings once, also if it has a question",
        disabled: !data.ids,
        icon,
        run: () => data.arm(thread.id, !on),
      };
    },
  });
  // Shows that the phone is going to ring, so it is there only while it is.
  app.slots.experimental_threadAction({
    id: "will-call",
    title: "Will call you",
    icon,
    group: groups.state,
    placement: "header",
    useData: useArmed,
    item: ({ thread, data }) =>
      data.ids?.includes(thread.id)
        ? {
            label: "Will call you",
            detail: "Press to turn the call off",
            icon,
            run: () => data.arm(thread.id, false),
          }
        : null,
  });
});
