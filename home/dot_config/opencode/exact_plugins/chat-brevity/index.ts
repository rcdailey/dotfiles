import type { Plugin } from "@opencode/plugin";
import { injectReminders, wrap } from "../lib/system-reminder.ts";

// Subagents do not chat with the user, so only primary sessions receive this guidance.
// Source fragments join with spaces to avoid reproducing source line wrapping at runtime.
// Chat Style in the build agent prompt owns every chat rule. This reminder repeats only rules
// that fade over long tool loops (reply length and how a turn ends); restating others dilutes
// these and creates a second copy to keep in sync.

// Keep the word limit even though replies overshoot it: it anchors length. On claude-opus-5-5, 16%
// of replies passed 150 words with the limit (to 2026-11-29) and 62-64% without it (after).
const CALIBRATION = [
  "Follow Chat Style: the user can act on your reply after one read. Keep it under 120 words unless",
  "the user asked for detail or a loaded skill or command defines the format.",
].join(" ");

// Each model family errs in one direction from that aim.
const ANTHROPIC_LENGTH = [
  "You tend to pad. The first sentence answers; then only the key reason and what the user needs",
  "to act. Mention process only as evidence, in one clause. No closing recap.",
].join(" ");

const DEFAULT_LENGTH = [
  "Optimize for first-pass comprehension, not minimum length; keep the one example or limit that",
  "prevents a wrong inference.",
].join(" ");

const CLOSING = [
  "End a turn with work remaining only when progress needs the user: then give the current",
  "position and one next action, or one unlabeled yes/no question proposing your recommendation.",
  "Never end a turn to announce a step you can take now, offer to continue, list decisions that",
  "block nothing, or report a milestone. Do not invent a next step after completion.",
].join(" ");

// Reinforcing CLOSING at every tool result can encourage premature stops. The underlying rule
// remains in the agent instructions when a native turn-start reminder expires.
/** Primary-session chat guidance; wording follows the model used for each request. */
export const ChatBrevity = {
  id: "local.chat-brevity",
  setup: (ctx) =>
    injectReminders(ctx, {
      text: (model, phase) => {
        const length = model.providerID === "anthropic" ? ANTHROPIC_LENGTH : DEFAULT_LENGTH;
        return phase === "turn" ? wrap(CALIBRATION, length, CLOSING) : wrap(CALIBRATION, length);
      },
      primaryOnly: true,
    }),
} satisfies Plugin.Plugin;

export default ChatBrevity;
