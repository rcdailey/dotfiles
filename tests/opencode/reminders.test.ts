import { expect, test } from "bun:test";
import type { Plugin } from "@opencode/plugin";
import { ChatBrevity } from "../../home/dot_config/opencode/exact_plugins/chat-brevity/index.ts";
import { FileTools } from "../../home/dot_config/opencode/exact_plugins/file-tools/index.ts";
import * as delivery from "../../home/dot_config/opencode/exact_plugins/lib/system-reminder.ts";

type RequestModel = { providerID: string; id: string; variant?: string };
type Message = { role: string; content: Array<Record<string, unknown>>; id?: string };

const claude: RequestModel = { providerID: "claude-agent", id: "opus" };
const openai: RequestModel = { providerID: "openai", id: "gpt-6-astra" };
const user = (text = "Fix the tests") => ({ role: "user", content: [{ type: "text", text }] });
const reminder = (message: Message) => message.content.at(-1)?.text;

async function harness(
  options: {
    store?: Map<string, unknown>;
    text?: string;
    parentID?: string;
    primaryOnly?: boolean;
    plugins?: Array<{ id: string; setup: (ctx: Plugin.Context) => Promise<unknown> }>;
    failWrites?: boolean;
  } = {},
) {
  const store = options.store ?? new Map<string, unknown>();
  const hooks = new Map<string, Array<(event: unknown) => Promise<void>>>();
  const plugins = options.plugins ?? [
    {
      id: "test",
      setup: (ctx: Plugin.Context) =>
        delivery.injectReminders(ctx, {
          text: () => options.text ?? "Keep it short",
          primaryOnly: options.primaryOnly,
        }),
    },
  ];
  for (const plugin of plugins) {
    const ctx = {
      session: {
        get: async () => ({ parentID: options.parentID }),
        hook: async (name: string, hook: (event: unknown) => Promise<void>) => {
          hooks.set(name, [...(hooks.get(name) ?? []), hook]);
        },
      },
      storage: {
        get: async (key: string) => structuredClone(store.get(`${plugin.id}/${key}`)),
        set: async (key: string, value: unknown) => {
          if (options.failWrites) throw new Error("Storage unavailable");
          store.set(`${plugin.id}/${key}`, structuredClone(value));
        },
      },
    } as unknown as Plugin.Context;
    await plugin.setup(ctx);
  }
  async function dispatch(name: string, event: unknown) {
    for (const hook of hooks.get(name) ?? []) await hook(event);
  }
  return {
    store,
    dispatch,
    async context(
      messages: Message[],
      model: RequestModel = claude,
      sessionID = "session",
      hook = "context",
    ) {
      const event = { sessionID, model, messages: structuredClone(messages) };
      await dispatch(hook, event);
      return event.messages;
    },
  };
}

// Compaction and generate requests extend the session's request, so they reuse its prompt cache
// and thinking signatures only if every reminder already sent stays in place.
test("auxiliary requests replay sent reminders and add none", async () => {
  const host = await harness();
  const sent = await host.context([user()]);
  const journal = structuredClone([...host.store]);
  for (const hook of ["compaction", "generate", "title"]) {
    const summarize = user("Summarize the conversation");
    expect(await host.context([user(), summarize], claude, "session", hook)).toEqual([
      ...sent,
      summarize,
    ]);
  }
  expect([...host.store]).toEqual(journal);
});

test("compaction, provider switches, undo, and sessions stay isolated", async () => {
  const host = await harness();
  const first = await host.context([user()]);
  await host.context([user()], openai);
  const after = await host.context([user("Summary of earlier work")]);
  expect(reminder(after[0])).toBe("Keep it short");
  const restarted = await harness({ store: host.store, text: "Changed later" });
  expect(await restarted.context([user()])).toEqual(first);
  const separate = await restarted.context([user()], claude, "other-session");
  expect(reminder(separate[0])).toBe("Changed later");
});

test("each plugin's scope and wording follow the session and request model", async () => {
  for (const parentID of [undefined, "parent"]) {
    const host = await harness({ parentID, plugins: [ChatBrevity, FileTools] });
    const other = JSON.stringify(await host.context([user()], openai));
    expect(other).not.toContain("Read, search, and edit");
    expect(other.includes("first-pass comprehension")).toBe(!parentID);
    for (const model of [claude, { providerID: "anthropic", id: "claude-sonnet-5" }]) {
      const reminded = JSON.stringify(await host.context([user()], model));
      expect(reminded).toContain("Read, search, and edit");
      expect(reminded.includes("Follow Chat Style")).toBe(!parentID);
      expect(reminded).not.toContain("first-pass comprehension");
    }
  }
});

test("failed writes leave requests unchanged and allow recovery", async () => {
  const store = new Map<string, unknown>();
  const host = await harness({ store, failWrites: true });
  const event = { sessionID: "session", model: claude, messages: [user()] };
  await expect(host.dispatch("context", event)).rejects.toThrow("Storage unavailable");
  expect(event.messages).toEqual([user()]);
  expect(store.size).toBe(0);
  const retry = await harness({ store });
  expect(reminder((await retry.context([user()]))[0])).toBe("Keep it short");
});

test("tool steps keep the sent reminder and add nothing to tool results", async () => {
  const host = await harness();
  const prompt = { id: "user_1", role: "user", content: [{ type: "text", text: "Fix tests" }] };
  const initial = await host.context([prompt]);
  expect(initial[0].content.at(-1)).toEqual({ type: "text", text: "Keep it short" });
  const tool = {
    role: "tool",
    content: [{ type: "tool-result", id: "read_1", result: { type: "text", value: "file" } }],
  };
  const next = await host.context([prompt, { role: "assistant", content: [] }, tool]);
  expect(next[0]).toEqual(initial[0]);
  expect(next.at(-1)).toEqual(tool);
});

test("concurrent requests keep every sent reminder", async () => {
  const host = await harness();
  const prompts = [user("One"), user("Two")];
  const sent = await Promise.all(prompts.map((prompt) => host.context([prompt])));
  const restarted = await harness({ store: host.store, text: "Changed later" });
  for (const [index, prompt] of prompts.entries()) {
    expect(await restarted.context([prompt])).toEqual(sent[index]);
  }
});

test("reminder text survives restart and changes only at new boundaries", async () => {
  const host = await harness();
  const initial = await host.context([user()]);
  const restarted = await harness({ store: host.store, text: "New wording" });
  const tool = { role: "tool", content: [{ type: "tool-result", id: "read_1", result: "file" }] };
  const during = await restarted.context([user(), { role: "assistant", content: [] }, tool]);
  expect(during[0]).toEqual(initial[0]);
  expect(during.at(-1)).toEqual(tool);
  const next = await restarted.context([
    user(),
    { role: "assistant", content: [] },
    user("Thanks"),
  ]);
  expect(next[0]).toEqual(initial[0]);
  expect(next.at(-1)?.content.at(-1)).toEqual({ type: "text", text: "New wording" });
});

test("trailing system updates stay unchanged", async () => {
  const host = await harness();
  const update = { role: "system", content: [{ type: "text", text: "Effort changed" }] };
  const messages = await host.context([user(), update]);
  expect(messages[0].content.at(-1)).toEqual({ type: "text", text: "Keep it short" });
  expect(messages[1]).toEqual(update);
});

test("corrupt history leaves requests unchanged", async () => {
  const host = await harness();
  await host.context([user()]);
  for (const key of host.store.keys()) host.store.set(key, { version: 999, entries: {} });
  const event = { sessionID: "session", model: claude, messages: [user()] };
  await expect(host.dispatch("context", event)).rejects.toThrow("Invalid reminder history");
  expect(event.messages).toEqual([user()]);
});
