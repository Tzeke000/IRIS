// What a chat bubble shows. The transcript keeps the notes my voice host wraps around his words ("[pace: ...]",
// "[barge-in] [cut mid-sentence at: ...]"), my own tone marks ("[warm]") and the stars that mark stress; they are for
// me, not for him. Used by the desktop chat and the phone. Tests: sandbox/chatText.test.ts.
export type Line = { role?: string; content?: string; modality?: string };

const HOST_NOTE = new RegExp("^\\[(?:" + ["barge-in\\]", "barge-defer\\]", "bargein_watch\\]", "pace: ", "voice-id: ", "captured \\d", "STALE: ", "\\+\\d+ more input",
  "cut mid-sentence at: ", "of that line he heard: ", "reply had already finished", "barge landed before", "talked over me", "said quietly while",
  "said while ", "continuation - ", "I already answered this before", "unhandled before my restart", "sent \\d+ \\w+ ago, while I was",
  "arrived .{1,30}, unhandled before", "said .{1,30}, BEFORE my restart", "again: an API error", "heard during my last"].join("|") + ")");
const OVERHEARD = /^\[said while you were talking: ([\s\S]*?)(?: - earlier, before this)?\]$/;     // these ARE his words
const AUTOMATED = /^\[(?:ZEKE PRESENCE|VECTOR [A-Z]+|TOWER SENTINEL|FABLE BRIDGE|LLM-BRIDGE|REMINDER FIRED|host[\]:])/;                          // filed under his name, not said by him
const TONE = /\[[a-z][a-z ,'-]{1,40}\] ?/g;
const STRESS = /(\*{1,3})(?=\S)([^*\n]*[^*\s])\1/g;

/** Where the bracket that opens at `from` closes. A quote inside a note can hold brackets, or half of one. */
function close(s: string, from: number): number {
  let depth = 0;
  for (let i = from; i < s.length; i++) {
    if (s[i] === "[") depth++;
    else if (s[i] === "]" && --depth === 0) return i + 1;
  }
  const end = s.slice(from).search(/\](?=\s|$)/);
  return end < 0 ? s.length : from + end + 1;
}

/** "" = nothing here that he or I said. */
export function chatText({ role, content, modality }: Line): string {
  let s = String(content ?? "");
  const spoken = modality === "voice";
  if (role === "user") {
    if (AUTOMATED.test(s)) return "";
    for (let i = s.indexOf("["); i >= 0; i = s.indexOf("[", i)) {
      if (!HOST_NOTE.test(s.slice(i, i + 60))) { i++; continue; }
      const end = close(s, i);
      const his = OVERHEARD.exec(s.slice(i, end))?.[1];
      s = s.slice(0, i) + (his ? `${his}\n` : "") + s.slice(end).replace(/^[ \n]+/, i ? "\n" : "");
      if (his) i += his.length;
    }
  } else if (spoken) s = s.replace(TONE, "");
  if (spoken || role !== "user") s = s.replace(STRESS, "$2");      // what he typed stays as he typed it
  return s.trim();
}
