import { Plugin } from "@opencode/plugin/tui";
import { createEffect, createMemo, createRoot } from "solid-js";

// A boolean `formatter` resets every lower-priority formatter entry, silently discarding the
// global md-format, mise-format, and Prettier overrides. The warning goes to the TUI, never into
// model requests, so it cannot change a session's prompt or its prompt cache.

// setTimeout's maximum; a larger toast duration overflows and dismisses at once.
const UNTIL_DISMISSED_MS = 2 ** 31 - 1;

/** Warns whenever the TUI moves to a directory whose loaded config sets `formatter: true`. */
export default Plugin.define({
  id: "formatter-true-guard",
  setup(context) {
    async function check(directory: string) {
      const sources = await context.client.config.get({ location: { directory } });
      const files = sources.flatMap((source) =>
        source.type === "document" && source.info.formatter === true
          ? [context.ui.format.path(source.path ?? directory)]
          : [],
      );
      if (files.length === 0) return;
      context.ui.toast.show({
        variant: "warning",
        title: "Global formatters disabled",
        message: [
          `Remove "formatter": true from ${files.join(", ")};`,
          "it discards the global formatter settings.",
        ].join(" "),
        duration: UNTIL_DISMISSED_MS,
      });
    }

    return createRoot((dispose) => {
      // A memo notifies only when the directory string changes, not on every location sync.
      const directory = createMemo(() => context.location?.directory);
      createEffect(() => {
        const current = directory();
        if (!current) return;
        check(current).catch((error: unknown) => {
          const reason = error instanceof Error ? error.message : String(error);
          context.ui.toast.show({ variant: "error", message: `Formatter check failed: ${reason}` });
        });
      });
      return dispose;
    });
  },
});
