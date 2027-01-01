import type { Plugin } from "@opencode/plugin";
import { decodeHistory, extendPrefix } from "./reminder-history.ts";

// OpenCode loads only top-level plugin files and subdirectories with an index or server entry,
// so this helper directory is not loaded as a plugin.

/** The request's resolved model, independent of the provider selected through chezmoi. */
export type ReminderModel = { providerID: string; id: string };

/** Providers that serve only Claude models; claude-agent IDs are aliases such as `opus`. */
export const isClaude = (model: ReminderModel) =>
  model.providerID === "anthropic" || model.providerID === "claude-agent";

/**
 * Reminder policy. Undefined omits this reminder for the model. The delivery layer snapshots text
 * when first sent; policy changes affect new user messages only. `primaryOnly` excludes child
 * sessions.
 */
export type Reminders = {
  text: (model: ReminderModel) => string | undefined;
  primaryOnly?: boolean;
};

/** Delimit reminder text from ordinary user or tool content. */
export const wrap = (...sections: string[]) =>
  ["<system-reminder>", sections.join("\n\n"), "</system-reminder>"].join("\n");

/**
 * Append the reminder to each new user message, where it stays for the rest of the session. When
 * several arrive in one request, only the last gets it; the model reads them together. Tool
 * results get none: every copy persists, so one per result would fill the context. Messages sent
 * without a reminder are never backfilled. Persist before dispatch so retries and restarts replay
 * exact text. Only agent-loop requests record new reminders. Every other request kind replays
 * recorded ones: compaction and generate requests extend the session's request, and omitting a
 * sent reminder there changes the prefix, so the provider drops later thinking blocks and misses
 * the cache.
 * Start new sessions when adopting this protocol; previous plugins did not record sent reminders.
 * Journals retain reminder text and hashes, not transcript content. They grow with session history;
 * move to per-boundary storage if whole-journal reads/writes become an operational bottleneck.
 */
export async function injectReminders(ctx: Plugin.Context, reminders: Reminders) {
  const pending = new Map<string, Promise<unknown>>();
  const eligible = async (sessionID: Parameters<typeof ctx.session.get>[0]["sessionID"]) =>
    !reminders.primaryOnly || !(await ctx.session.get({ sessionID })).parentID;

  async function replay<T>(
    sessionID: string,
    model: ReminderModel,
    build: (lookup: (anchor: string, record: boolean) => string | undefined) => T,
  ): Promise<T> {
    const identity = encodeURIComponent(JSON.stringify([model.providerID, model.id]));
    const key = `reminders/v1/${sessionID}/${identity}`;
    const previous = pending.get(key) ?? Promise.resolve();
    const task = previous
      .catch(() => undefined)
      .then(async () => {
        const history = decodeHistory(await ctx.storage.get(key));
        let changed = false;
        const output = build((anchor, record) => {
          if (Object.hasOwn(history.entries, anchor)) return history.entries[anchor] ?? undefined;
          if (!record) return;
          const text = reminders.text(model);
          history.entries[anchor] = text ?? null;
          changed = true;
          return text;
        });
        if (changed) await ctx.storage.set(key, history);
        return output;
      });
    pending.set(key, task);
    try {
      return await task;
    } finally {
      if (pending.get(key) === task) pending.delete(key);
    }
  }

  for (const kind of ["context", "compaction", "generate", "title"] as const) {
    const records = kind === "context";
    await ctx.session.hook(kind, async (event) => {
      if (!(await eligible(event.sessionID))) return;
      event.messages = await replay(event.sessionID, event.model, (lookup) => {
        let prefix = "";
        let tail = event.messages.length - 1;
        while (tail >= 0 && event.messages[tail].role === "system") tail--;
        return event.messages.map((message, index) => {
          if (message.role === "system") return message;
          prefix = extendPrefix(prefix, message);
          if (message.role !== "user") return message;
          const text = lookup(prefix, records && index === tail);
          if (!text || message.content.some((part) => part.type === "text" && part.text === text)) {
            return message;
          }
          return { ...message, content: [...message.content, { type: "text" as const, text }] };
        });
      });
    });
  }
}
