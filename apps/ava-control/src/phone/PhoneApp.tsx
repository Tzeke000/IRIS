// The phone app's screen. Mic, sound, camera and the connection live in the native service
// (apps/iris-phone TalkService.kt); this page only shows its state and passes taps on. The eye, the brain, the debug
// panel and the numbers are the desktop app's own code, fed by the same routes (relayed by the gateway).
import { lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDownIcon, BrainIcon, BugIcon, CameraIcon, CameraSlashIcon, ChatCircleIcon, EarIcon, EarSlashIcon, MicrophoneIcon, MicrophoneSlashIcon, PaperPlaneRightIcon, PulseIcon, TerminalWindowIcon } from "@phosphor-icons/react";
import { chatText, type Line } from "../chatText";
import Boundary from "../components/Boundary";
import type { BrainEdge, BrainNode } from "../components/BrainPanel";
import DebugPanel from "../components/DebugPanel";
import OrbCanvas from "../components/OrbCanvas";
import type { OrbState } from "../components/orbShared";
import { type Board, Dot, StatusTopBar } from "../components/StatusBoard";
import { CUBE_MORPH_ENABLED, deriveOrbEmotion, deriveOrbSleep, deriveOrbState, LOOKUP_GAZE, lookupPending } from "../orbDerive";
import { type HearSounds, soundsHint, soundsState } from "../hearSounds";
import { useRenderActivity } from "../renderGate";

const BrainPanel = lazy(() => import("../components/BrainPanel"));      // its 3D engine loads when the tab is first opened

type Rec = Record<string, unknown>;
type Msg = Line & { ts: number };
type Live = {
  state: "offline" | "muted" | "listening" | "thinking" | "speaking"; amp: number;
  mic: boolean; camera: boolean; looking: boolean; paired: boolean; micAllowed: boolean;
  problem: string | null; note: string | null; seq: number;
};
type Diag = { dns: boolean; internet: boolean; has_ip: boolean; gateway: boolean; discord: boolean; units: Record<string, string>; brain_proc: boolean };
type Feeds = {
  snapshot?: Rec; history?: Msg[]; board?: Board; diag?: Diag; services?: { units: Record<string, string> }; link?: { ms?: number };
  console?: { text: string }; brain?: { nodes: BrainNode[]; edges: BrainEdge[] }; active?: { active_nodes: BrainNode[] };
  tools?: { tools: { name: string }[] }; debug?: string; sounds?: HearSounds; failing?: string[];
};
declare global {
  interface Window {
    IrisPhone: {
      poll(): string; feeds(after: number): string; watch(names: string): void; toggleMic(): void;
      camera(on: boolean): void; chat(text: string): boolean; hearSounds(on: boolean): void; pair(code: string): boolean;
    };
    irisBack(): boolean;
  }
}
const phone = window.IrisPhone;
const LABEL = { offline: "Offline, reconnecting", muted: "Muted", listening: "Listening", thinking: "Thinking", speaking: "Speaking" };
/** The tabs, and the feeds each one needs: a closed tab costs nothing. The buttons under every tab need "sounds". */
const TABS = {
  Talk: { icon: ChatCircleIcon, feeds: "snapshot,history" },
  Status: { icon: PulseIcon, feeds: "snapshot,board,diag,services,link" },
  Console: { icon: TerminalWindowIcon, feeds: "console" },
  Brain: { icon: BrainIcon, feeds: "snapshot,brain,active,tools" },
  Debug: { icon: BugIcon, feeds: "snapshot,debug" },
};
type Tab = keyof typeof TABS;

function usePhone() {
  const [live, setLive] = useState<Live>(() => JSON.parse(phone.poll()));
  const [feeds, setFeeds] = useState<Feeds>({});
  const [events, setEvents] = useState<{ ts: string; message: string }[]>([]);
  const at = useRef<Record<string, number>>({});
  useEffect(() => {
    let seq = -1, before = "", last = "", ticks = 0;
    const id = setInterval(() => {
      const now = phone.poll();
      if (now === last && ++ticks % 10) return;           // nothing new: redraw once a second, so old readings turn grey
      last = now;
      const l = JSON.parse(now) as Live;
      setLive(l);
      const online = l.state === "offline" ? `offline${l.problem ? `: ${l.problem}` : ""}` : "connected";
      if (online !== before) {
        before = online;
        setEvents((old) => [{ ts: new Date().toTimeString().slice(0, 8), message: online }, ...old].slice(0, 50));
      }
      if (l.seq === seq) return;
      const news = JSON.parse(phone.feeds(seq)) as Feeds;
      if (seq >= 0) for (const name of Object.keys(news)) at.current[name] = Date.now();     // the first batch is what the service still had: age unknown
      seq = l.seq;
      setFeeds((old) => ({ ...old, ...news }));
    }, 100);
    return () => clearInterval(id);
  }, []);
  /** May this feed be shown as true right now? `s` = how old it may be, for the ones that always keep coming. */
  const fresh = (name: keyof Feeds, s = Infinity) =>
    live.state !== "offline" && !feeds.failing?.includes(name) && Date.now() - (at.current[name] ?? 0) < s * 1000;
  // a server or gateway from before the switch: nothing to show, nothing to press
  const sounds = feeds.failing?.includes("sounds") ? undefined : feeds.sounds;
  return { live, feeds, fresh, events, sounds };
}
type Phone = ReturnType<typeof usePhone>;

function Eye({ live, snapshot }: { live: Live; snapshot?: Rec }) {
  const [size, setSize] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // the eye with room for its cable arms: at rest they span 1.75 times its size, the rest is air
    const ro = new ResizeObserver(([e]) => setSize(Math.floor(Math.min(e.contentRect.width, e.contentRect.height) / 1.8)));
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

/** Keeps the newest line in view until he scrolls up; then a button brings him back down. */
function Tail({ className, of, children }: { className: string; of: unknown; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const [follow, setFollow] = useState(true);
  const down = () => box.current?.scrollTo(0, box.current.scrollHeight);
  useEffect(() => { if (follow) down(); }, [of, follow]);
  useEffect(() => {                             // the keyboard or a rotation changes the height
    const ro = new ResizeObserver(() => setFollow((f) => { if (f) down(); return f; }));
    ro.observe(box.current!);
    return () => ro.disconnect();
  }, []);
  return (
    <div className="ph-tail">
      <div className={className} ref={box} onScroll={(e) => { const t = e.currentTarget; setFollow(t.scrollHeight - t.scrollTop - t.clientHeight < 40); }}>{children}</div>
      {!follow && <button type="button" className="ph-newest" onClick={() => setFollow(true)}><ArrowDownIcon weight="bold" /> Newest</button>}
    </div>
  );
}

function Talk({ live, feeds }: Phone) {
  const [mine, setMine] = useState<{ text: string; ts: number }[]>([]);     // sent, not in the transcript yet
  const [text, setText] = useState("");
  const [failed, setFailed] = useState(false);
  const history = feeds.history ?? [];
  const waiting = mine.filter((m) => !history.some((h) => h.role === "user" && h.content === m.text && h.ts > m.ts - 60));
  const lines = history.map((m) => ({ ...m, text: chatText(m) })).filter((m) => m.text);
  const send = () => {
    if (!text.trim()) return;
    const ok = phone.chat(text.trim());
    setFailed(!ok);
    if (ok) { setMine([...waiting, { text: text.trim(), ts: Date.now() / 1000 }]); setText(""); }
  };
  return (
    <>
      <Eye live={live} snapshot={feeds.snapshot} />
      <Tail className="ph-chat" of={`${lines[lines.length - 1]?.ts}${waiting.length}${live.note}`}>
        {lines.length + waiting.length === 0 && <p className="ph-quiet">Our conversation shows up here.</p>}
        {lines.map((m) => <p key={`${m.ts}${m.role}`} className={m.role === "user" ? "ph-him" : "ph-me"}>{m.text}</p>)}
        {waiting.map((m) => <p key={m.ts} className="ph-him ph-waiting">{m.text}</p>)}
        {live.note && <p className="ph-quiet">{live.note}</p>}
      </Tail>
      {failed && <p className="ph-problem">Not sent, I'm offline. Your text is still here.</p>}
      <form className="ph-write" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <input aria-label="Write to Iris" placeholder="Write to Iris" enterKeyHint="send" value={text} onChange={(e) => setText(e.target.value)} />
        <button type="submit" aria-label="Send"><PaperPlaneRightIcon size={22} /></button>
      </form>
    </>
  );
}

type Light = { label: string; ok: boolean | null; why?: string; paused?: boolean };
const UNIT: Record<string, string> = {
  diag: "Diagnostics", "phone-gateway": "Phone gateway", "postoffice-monitor": "Post-office monitor", presence: "Presence watcher",
  "stream-asr": "Live speech-to-text", "vector-brain": "Vector's brain", "vector-nerves": "Vector's nerves", "vr-hear": "Temple ears", wirepod: "Vector's voice",
};

/** Every light, from what really answered just now. No fresh answer = unknown, never green. */
function lights({ live, feeds, fresh }: Phone): Record<string, Light[]> {
  const board = fresh("board", 10) ? feeds.board : undefined;
  const diag = fresh("diag", 150) ? feeds.diag : undefined;           // the server looks once a minute
  const units = fresh("services", 30) ? feeds.services?.units : undefined;
  const ms = fresh("link", 10) ? feeds.link?.ms : undefined;
  const all = (...oks: (boolean | undefined)[]) => (oks.includes(false) ? false : oks.includes(undefined) ? null : true);
  const from = (label: string, ok: boolean | null, why: string) => ({ label, ok, why: ok === null ? "No fresh reading" : why });
  const link = (k: string) => {
    const l = (board?.links ?? feeds.board?.links)?.[k];
    if (!l) return [];
    const paused = !!board && l.ok === null && / GATED OFF: /.test(l.detail ?? "");        // off on purpose (quiet hours) is not unknown
    return [{ label: l.label, ok: board ? l.ok : null, paused, why: !board ? "No fresh reading" : paused ? `Paused: ${l.detail!.split(" GATED OFF: ")[1]}` : l.detail }];
  };
  return {
    Connection: [
      { label: ms === undefined ? "Phone link" : `Phone link ${ms} ms`, ok: live.state === "offline" ? false : ms === undefined ? null : true,
        why: live.state === "offline" ? live.problem ?? "not connected" : "Measuring" },
      from("Internet", all(diag?.dns, diag?.internet), "no answer from outside"),
      from("Home network", all(diag?.has_ip, diag?.gateway), "can't reach the router"),
      from("Discord", all(diag?.discord), "no answer"),
    ],
    Server: [
      from("My brain", all(diag && diag.units?.["iris-stack"] === "active", diag?.brain_proc), "not running"),
      { label: "Server machine", ok: board?.host_cpus ? true : null, why: board?.host_cpus_error ?? "No fresh reading" },
      ...["mouth", "ears", "post_office"].flatMap(link),
      // the mouth, the ears, the post office and my brain have a better check above
      ...Object.entries(units ?? {}).filter(([u]) => !["mouth", "ears", "postoffice", "stack"].includes(u))
        // the temple ears run only while someone is in VR: stopped is their normal state, a crash still says "failed"
        .map(([u, s]) => u === "vr-hear" && s === "inactive" ? { label: UNIT[u], ok: null, paused: true, why: "Paused: nobody in VR" }
          : { label: UNIT[u] ?? u, ok: s === "active" ? true : s === "failed" || s === "inactive" ? false : null, why: s }),
      ...(units ? [] : [{ label: "Other services", ok: null, why: "No fresh reading" }]),
    ],
    PC: ["tower_ssh", "desktop_bridge", "mic_link", "wake_on_lan"].flatMap(link),
  };
}

function Status({ onPair, ...p }: Phone & { onPair: () => void }) {
  const { primaryEmotion, effectiveOrbColor } = deriveOrbEmotion(p.feeds.snapshot ?? null);
  const groups = lights(p);
  const every = Object.values(groups).flat();
  const off = every.filter((l) => l.ok === false), paused = every.filter((l) => l.paused).length;
  const unknown = every.filter((l) => l.ok === null).length - paused;
  const list = (name: string, some: Light[]) => (
    <section key={name}>
      <h2>{name}</h2>
      <div className="ph-lights">
        {some.map((l) => (
          <div key={l.label} className={l.ok === true ? "" : l.paused ? "ph-wide ph-paused" : l.ok === false ? "ph-wide ph-off" : "ph-wide"}>
            <Dot ok={l.ok} /><span>{l.label}{l.ok !== true && <small>{l.why}</small>}</span>
          </div>
        ))}
        {some.length === 0 && <p className="ph-quiet">No reading yet.</p>}
      </div>
    </section>
  );
  return (
    <div className="ph-main">
      <h1><Dot ok={off.length ? false : unknown ? null : true} />{off.length ? `${off.length} not working` : unknown ? "Nothing broken that I can see" : "Everything is on"}</h1>
      <p className="ph-quiet">{[`${every.filter((l) => l.ok).length} on`, `${off.length} off`, paused && `${paused} paused`, unknown && `${unknown} unknown`].filter(Boolean).join(", ")}</p>
      {off.length > 0 && list("Off", off)}
      <Sounds {...p} />
      {Object.entries(groups).map(([name, all]) => list(name, [null, true].flatMap((ok) => all.filter((l) => l.ok === ok))))}
      <section>
        <h2>Load</h2>
        <StatusTopBar sb={{ board: p.feeds.board?.host ? p.feeds.board : null, stale: !p.fresh("board", 10), err: "" }} mood={primaryEmotion} moodColor={effectiveOrbColor} />
      </section>
      <section>
        <h2>This phone</h2>
        <button type="button" className="ph-plain" onClick={onPair}>Pair again</button>
      </section>
    </div>
  );
}

const clock = (ts: number) => {
  const d = new Date(ts * 1000), at = d.toTimeString().slice(0, 5);
  return d.toDateString() === new Date().toDateString() ? at : `${d.toLocaleDateString("en", { weekday: "short" })} ${at}`;
};

function Sounds({ live, sounds }: Phone) {
  if (!sounds) return null;
  return (
    <section>
      <h2>Sounds I heard</h2>
      <p className="ph-quiet">{soundsHint(sounds.on, !live.mic)}</p>
      {sounds.sounds.length > 0 && <ul className="ph-sounds">{sounds.sounds.map(([ts, what]) => <li key={ts}><span>{what}</span><time>{clock(ts)}</time></li>).reverse()}</ul>}
    </section>
  );
}

function SoundsSwitch({ live, sounds }: Phone) {
  const [asked, setAsked] = useState<boolean>();         // tapped; the server has not said yes yet
  useEffect(() => {
    const id = setTimeout(() => setAsked(undefined), 3000);
    return () => clearTimeout(id);
  }, [asked]);
  if (!sounds) return null;
  const { on } = sounds, Icon = on ? EarIcon : EarSlashIcon;
  return (
    <button type="button" className={`ph-side${on && live.mic ? " ph-on" : ""}`} role="switch" aria-checked={on} aria-label="Hear sounds" aria-description={soundsHint(on, !live.mic)}
      disabled={live.state === "offline" || (asked !== undefined && asked !== on)} onClick={() => { setAsked(!on); phone.hearSounds(!on); }}>
      <Icon size={24} weight={on && live.mic ? "fill" : "regular"} /><span>Hear sounds<br />{soundsState(on, !live.mic)}</span>
    </button>
  );
}

const KIND: [RegExp, string][] = [[/^\[host\]/, "host"], [/^\s+x /, "bad"], [/^\s+\. /, "do"], [/^\s+\+ /, "got"]];

function Console({ feeds, fresh }: Phone) {
  const text = feeds.console?.text ?? "";
  return (
    <Tail className="ph-console" of={text}>
      {!fresh("console") && <p className="ph-problem">{text ? "Not live. This is the last thing I saw." : "My session isn't answering."}</p>}
      <pre>{text.split("\n").map((l, i) => <span key={i} className={`ph-c-${KIND.find(([rx]) => rx.test(l))?.[1] ?? "say"}`}>{l}</span>)}</pre>
    </Tail>
  );
}

const NONE: never[] = [];

function Brain({ feeds, fresh }: Phone) {
  const { brain, active, tools } = feeds;
  if (!brain?.nodes) return <p className="ph-main ph-quiet">{fresh("brain") || !feeds.failing ? "Loading my brain." : "My brain map isn't answering."}</p>;
  return (
    <div className="ph-main ph-brain">
      {!fresh("brain") && <p className="ph-problem">Not live. This is the last map I got.</p>}
      <Suspense fallback={<p className="ph-quiet">Loading my brain.</p>}>
        <BrainPanel graph={brain} active={fresh("active") ? active?.active_nodes ?? NONE : NONE} tools={tools?.tools ?? NONE}
          snapshotGraph={feeds.snapshot?.brain_graph as Rec} maxNodes={350} />
      </Suspense>
    </div>
  );
}

function Debug({ feeds, fresh, events }: Phone) {
  const [said, setSaid] = useState("");
  const copy = async (text: string, label: string) => {
    try { await navigator.clipboard.writeText(text); setSaid(`Copied the ${label}.`); } catch { setSaid("Copying was refused. Hold a finger on the text to select it."); }
  };
  return (
    <div className="ph-main">
      {!(fresh("debug") && fresh("snapshot")) && <p className="ph-problem">Not live. This is the last thing I got.</p>}
      {said && <p className="ph-quiet" role="alert">{said}</p>}
      <DebugPanel exportText={feeds.debug ?? ""} snapshot={feeds.snapshot ?? null} events={events} copy={copy} />
    </div>
  );
}

function Pair({ done }: { done?: () => void }) {
  const [code, setCode] = useState("");
  const [bad, setBad] = useState(false);
  return (
    <form className="ph-pair" onSubmit={(e) => { e.preventDefault(); if (phone.pair(code.trim())) done?.(); else setBad(true); }}>
      <h1>Pair this phone</h1>
      <p className="ph-quiet">{done ? "It is paired already. A new code replaces the old one." : "I make the code on the server. It works once per phone."}</p>
      <label htmlFor="code">Pairing code</label>
      <input id="code" autoCapitalize="off" autoComplete="off" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} />
      {bad && <p className="ph-problem">That doesn't look like a pairing code. It has the form host:port/token.</p>}
      <button type="submit" className="ph-mute">Pair</button>
      {done && <button type="button" className="ph-plain" onClick={done}>Cancel</button>}
    </form>
  );
}

export default function PhoneApp() {
  const p = usePhone();
  const { live } = p;
  const [tab, setTab] = useState<Tab>("Talk");
  const [pairing, setPairing] = useState(false);
  const home = useCallback(() => { setPairing(false); setTab("Talk"); }, []);
  useEffect(() => phone.watch(`${TABS[tab].feeds},sounds`), [tab]);
  useEffect(() => {
    window.irisBack = () => {              // Android's Back button: true = used here, false = leave the app
      if (!live.paired || (tab === "Talk" && !pairing)) return false;
      home();
      return true;
    };
  }, [tab, pairing, live.paired, home]);
  if (!live.paired || pairing) return <main className="ph"><Pair done={live.paired ? home : undefined} /></main>;
  const label = live.looking ? "Looking through the camera"
    : !live.micAllowed ? "Tap Unmute to allow the microphone"
    : live.state === "offline" ? live.problem ?? LABEL.offline : LABEL[live.state];
  return (
    <main className="ph" data-state={live.looking ? "looking" : live.state}>
      <header><i className="ph-iris" /><b>Iris</b><p role="status">{label}</p></header>
      <div className="ph-tab">
        <Boundary key={tab}>
          {tab === "Talk" ? <Talk {...p} /> : tab === "Status" ? <Status {...p} onPair={() => setPairing(true)} />
            : tab === "Console" ? <Console {...p} /> : tab === "Brain" ? <Brain {...p} /> : <Debug {...p} />}
        </Boundary>
      </div>
      <footer>
        <div className="ph-dock">
          <button type="button" className={`ph-mute${live.mic ? " ph-on" : ""}`} onClick={() => phone.toggleMic()}>
            {live.mic ? <MicrophoneIcon size={26} weight="fill" /> : <MicrophoneSlashIcon size={26} />}{live.mic ? "Mute" : "Unmute"}
          </button>
          <SoundsSwitch {...p} />
          <button type="button" className="ph-side ph-camera" role="switch" aria-checked={live.camera} aria-label="Iris can use the camera" onClick={() => phone.camera(!live.camera)}>
            {live.camera ? <CameraIcon size={24} weight="fill" /> : <CameraSlashIcon size={24} />}{live.camera ? "Camera on" : "Camera off"}
          </button>
        </div>
        <nav>
          {(Object.keys(TABS) as Tab[]).map((t) => {
            const Icon = TABS[t].icon;
            return <button key={t} type="button" aria-pressed={tab === t} onClick={() => setTab(t)}><Icon size={24} weight={tab === t ? "fill" : "regular"} />{t}</button>;
          })}
        </nav>
      </footer>
    </main>
  );
}
