// The phone app's screen. Mic, sound, camera and the connection live in the native service
// (apps/iris-phone TalkService.kt); this page only shows its state and passes taps on. The eye, its colours and
// states, and the status numbers are the desktop app's own code fed by the same routes (relayed by the gateway).
import { useEffect, useRef, useState } from "react";
import OrbCanvas from "../components/OrbCanvas";
import type { OrbState } from "../components/orbShared";
import { type Board, Dot, StatusTopBar } from "../components/StatusBoard";
import { CUBE_MORPH_ENABLED, deriveOrbEmotion, deriveOrbSleep, deriveOrbState, LOOKUP_GAZE, lookupPending } from "../orbDerive";
import { useRenderActivity } from "../renderGate";

type Rec = Record<string, unknown>;
type Msg = { role: string; content: string; ts: number };
type Live = {
  state: "offline" | "muted" | "listening" | "thinking" | "speaking"; amp: number;
  mic: boolean; camera: boolean; looking: boolean; paired: boolean; micAllowed: boolean;
  problem: string | null; note: string | null; seq: number;
};
type Feeds = { snapshot?: Rec; board?: Board; history?: Msg[] };
declare global {
  interface Window {
    IrisPhone: {
      poll(): string; feeds(): string; watch(names: string): void; toggleMic(): void;
      camera(on: boolean): void; chat(text: string): boolean; pair(code: string): boolean;
    };
  }
}
const phone = window.IrisPhone;
const LABEL = { offline: "Offline, reconnecting", muted: "Muted", listening: "Listening", thinking: "Thinking", speaking: "Speaking" };
const BOARD_STALE_MS = 10_000;     // same bar as the desktop board

function usePhone() {
  const [live, setLive] = useState<Live>(() => JSON.parse(phone.poll()));
  const [feeds, setFeeds] = useState<Feeds>({});
  const boardAt = useRef(0);
  useEffect(() => {
    let seq = -1;
    const id = setInterval(() => {
      const l = JSON.parse(phone.poll()) as Live;
      setLive(l);
      if (l.seq === seq) return;
      seq = l.seq;
      const f = JSON.parse(phone.feeds()) as Feeds;
      setFeeds((old) => { if (f.board?.ts !== old.board?.ts) boardAt.current = Date.now(); return f; });
    }, 100);
    return () => clearInterval(id);
  }, []);
  return { live, feeds, boardStale: Date.now() - boardAt.current > BOARD_STALE_MS };
}

function Eye({ live, snapshot }: { live: Live; snapshot?: Rec }) {
  const [size, setSize] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const ro = new ResizeObserver(([e]) => setSize(Math.floor(Math.min(e.contentRect.width, e.contentRect.height))));
    ro.observe(box.current!);
    return () => ro.disconnect();
  }, []);
  // The voice state is THIS conversation's (the phone's own mic and speaker); mood, sleep and lookups are the server's.
  const snap: Rec = { ...snapshot, voice_loop: { active: true, state: live.state === "muted" ? "passive" : live.state },
    tts: { tts_speaking: live.state === "speaking" } };
  const { primaryEmotion, orbVisual, effectiveOrbColor } = deriveOrbEmotion(snap);
  const state = deriveOrbState(snap, { online: live.state !== "offline", fallbackPulse: orbVisual.pulse }) as OrbState;
  const energy = Number(((snap.mood as Rec)?.raw_mood as Rec)?.energy ?? 0.5);
  useRenderActivity(state, primaryEmotion);
  return (
    <div className="ph-eye" ref={box}>
      {size > 0 && <OrbCanvas emotion={primaryEmotion} emotionColor={effectiveOrbColor} state={state} size={size}
        amplitude={live.state === "speaking" ? live.amp : 0} energy={energy} cubeMorphEnabled={CUBE_MORPH_ENABLED}
        gaze={state === "thinking" && lookupPending(snap) ? LOOKUP_GAZE : undefined} {...deriveOrbSleep(snap)} />}
    </div>
  );
}

function Chat({ history, note }: { history: Msg[]; note: string | null }) {
  const [mine, setMine] = useState<{ text: string; ts: number }[]>([]);     // sent, not in the transcript yet
  const [text, setText] = useState("");
  const [failed, setFailed] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const waiting = mine.filter((m) => !history.some((h) => h.role === "user" && h.content === m.text && h.ts > m.ts - 60));
  useEffect(() => { end.current?.scrollIntoView(); }, [history.length, waiting.length, note]);
  const send = () => {
    if (!text.trim()) return;
    const ok = phone.chat(text.trim());
    setFailed(!ok);
    if (ok) { setMine([...waiting, { text: text.trim(), ts: Date.now() / 1000 }]); setText(""); }
  };
  return (
    <>
      <div className="ph-chat">
        {history.length + waiting.length === 0 && <p className="ph-quiet">Our conversation shows up here.</p>}
        {history.map((m) => <p key={`${m.ts}${m.role}`} className={m.role === "user" ? "ph-him" : "ph-me"}>{m.content}</p>)}
        {waiting.map((m) => <p key={m.ts} className="ph-him ph-waiting">{m.text}</p>)}
        {note && <p className="ph-quiet">{note}</p>}
        <div ref={end} />
      </div>
      <form className="ph-write" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <input aria-label="Write to Iris" placeholder="Write to Iris" enterKeyHint="send" value={text} onChange={(e) => setText(e.target.value)} />
        <button type="submit">Send</button>
      </form>
      {failed && <p className="ph-problem">Not sent, I'm offline. Your text is still here.</p>}
    </>
  );
}

function Status({ board, stale, snapshot }: { board?: Board; stale: boolean; snapshot?: Rec }) {
  const { primaryEmotion, effectiveOrbColor } = deriveOrbEmotion(snapshot ?? null);
  return (
    <div className="ph-status">
      <h2>Lights</h2>
      {!board && <p className="ph-quiet">Waiting for the first reading.</p>}
      {board && stale && <p className="ph-quiet">Not live. The last reading is too old to trust.</p>}
      {board && Object.entries(board.links).map(([k, l]) => (
        <div key={k} className="ph-light">
          <Dot ok={stale ? null : l.ok} />
          <span>{l.label}</span>
          {!stale && l.ok !== true && <small>{l.ok === null ? `unknown: ${l.detail}` : l.detail}</small>}
        </div>
      ))}
      <h2>Me and the machine</h2>
      <StatusTopBar sb={{ board: board ?? null, stale, err: "" }} mood={primaryEmotion} moodColor={effectiveOrbColor} />
    </div>
  );
}

function Pair() {
  const [code, setCode] = useState("");
  const [bad, setBad] = useState(false);
  return (
    <form className="ph-pair" onSubmit={(e) => { e.preventDefault(); setBad(!phone.pair(code.trim())); }}>
      <h2>Pair this phone</h2>
      <label htmlFor="code">Pairing code</label>
      <input id="code" autoCapitalize="off" autoComplete="off" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} />
      {bad && <p className="ph-problem">That doesn't look like a pairing code. It has the form host:port/token.</p>}
      <button type="submit" className="ph-mute ph-on">Pair</button>
    </form>
  );
}

export default function PhoneApp() {
  const { live, feeds, boardStale } = usePhone();
  const [tab, setTab] = useState<"talk" | "status">("talk");
  const [pairing, setPairing] = useState(!live.paired);
  useEffect(() => phone.watch(tab === "talk" ? "snapshot,history" : "snapshot,board"), [tab]);
  useEffect(() => { if (live.paired) setPairing(false); }, [live.paired]);
  if (pairing) return <main className="ph"><Pair /></main>;
  const label = live.looking ? "Looking through the camera"
    : !live.micAllowed ? "Tap Unmute to allow the microphone"
    : live.state === "offline" ? live.problem ?? LABEL.offline : LABEL[live.state];
  return (
    <main className="ph">
      <nav>
        <button type="button" aria-pressed={tab === "talk"} onClick={() => setTab("talk")}>Talk</button>
        <button type="button" aria-pressed={tab === "status"} onClick={() => setTab("status")}>Status</button>
        <button type="button" className="ph-repair" onClick={() => { setPairing(true); }}>Pair</button>
      </nav>
      {tab === "talk"
        ? <><Eye live={live} snapshot={feeds.snapshot} /><Chat history={feeds.history ?? []} note={live.note} /></>
        : <Status board={feeds.board} stale={boardStale || live.state === "offline"} snapshot={feeds.snapshot} />}
      <p className={`ph-state${live.looking ? " ph-looking" : ""}`} role="status">{label}</p>
      <button type="button" className={`ph-mute${live.mic ? " ph-on" : ""}`} onClick={() => phone.toggleMic()}>{live.mic ? "Mute" : "Unmute"}</button>
      <label className="ph-camera">
        <span>Iris can use the camera</span>
        <input type="checkbox" role="switch" checked={live.camera} onChange={(e) => phone.camera(e.target.checked)} />
      </label>
    </main>
  );
}
