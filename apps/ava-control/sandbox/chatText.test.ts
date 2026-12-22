// node --experimental-strip-types sandbox/chatText.test.ts [TRANSCRIPT.jsonl]
// The shapes below are copied from real transcript lines, the words are made up (public repo). With a transcript it also
// reports, without printing a word of it, every line that still starts or ends with something in brackets.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { chatText } from "../src/chatText.ts";

const his = (content: string, modality = "voice") => chatText({ role: "user", content, modality });
const mine = (content: string, modality = "voice") => chatText({ role: "assistant", content, modality });
const eq = (got: string, want: string) => assert.equal(got, want);

eq(his("*So* sure I *have* to go\n[pace: 2.1s | 148 wpm]"), "So sure I have to go");
eq(his("One\n[pace: 0.2s | 273 wpm | 2 notable pauses]\n[voice-id: SPEAKER CHANGED a → UNKNOWN (closest b 0.37) — unenrolled voice or media audio]"), "One");
eq(his("[barge-in] [cut mid-sentence at: \"Mm, [warm] I'm with you.\" | 0 sentence(s) fully heard, 1 never played] [of that line he heard: \"\" - NOT heard: \"Mm\"] But yeah, I"), "But yeah, I");
eq(his("[barge-in] [cut mid-sentence at: \"half a [ton\" | 0 sentence(s) fully heard, 1 never played] Go on"), "Go on");
eq(his("[captured 19s ago] [barge-defer] [said quietly while I was talking; my reply kept playing] Get out of"), "Get out of");
eq(his("[STALE: captured 35s ago — the conversation may have moved on; treat as backlog, not a live reply] *World*"), "World");
eq(his("[+1 more input(s) queued behind this] [barge-in] [continuation - he had NOT finished: he paused, and he went on before hearing any of it [barge landed before the reply started playing — nothing had been spoken]. Answer his WHOLE turn, joined:] *And* then … I'm thinking"), "And then … I'm thinking");
eq(his("[barge-in] [said while you were talking: 'Oh yeah' · 'Okay' - earlier, before this] Next one"), "'Oh yeah' · 'Okay'\nNext one");
eq(his("Is it [the blue one] or [red]? 2 * 3 * 4"), "Is it [the blue one] or [red]? 2 * 3 * 4");
eq(his("use *this* and a[0] [x]", "chat"), "use *this* and a[0] [x]");
eq(his("[unhandled before my restart] *really* nice", "discord"), "*really* nice");
eq(his("[ZEKE PRESENCE @ 17:47:05 — network watcher, not Zeke typing] The phone left.", "chat"), "");
eq(mine("[casual, happy] Sure. *That* one. [warm] Bye"), "Sure. That one. Bye");
eq(mine("**Done:** see [the list]", "discord"), "Done: see [the list]");
eq(chatText({}), "");

if (process.argv[2]) {
  const left = new Map<string, number>();
  let n = 0;
  for (const l of readFileSync(process.argv[2], "utf8").split("\n").filter(Boolean)) {
    const m = JSON.parse(l), t = chatText(m);
    n++;
    for (const [tag] of t.matchAll(/^\[[^\]]{2,}\]?|\[[^\]]{2,}\]$/g)) {
      const k = `${m.role}/${m.modality} ${tag.slice(0, 22).replace(/\d+/g, "#")}`;
      left.set(k, (left.get(k) ?? 0) + 1);
    }
    if (m.role === "user" && m.modality !== "voice" && t && !m.content.startsWith("[")) assert.equal(t, m.content.trim());      // typed words: exact
  }
  console.log(n, "lines; still bracketed:", [...left].sort((a, b) => b[1] - a[1]).slice(0, 25));
}
console.log("ok");
