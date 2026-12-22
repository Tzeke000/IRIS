import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API_BASE, ApiLogEntry, authHeaders, getJson, getText, postJson, registerApiLogger, withToken } from "./api";
import { JsonBlock, Kv, Section } from "./components/Ui";
import BrainPanel, { type BrainEdge, type BrainNode } from "./components/BrainPanel";
import DebugPanel from "./components/DebugPanel";
import { chatText } from "./chatText";
import { EarIcon, EarSlashIcon } from "@phosphor-icons/react";
import { type HearSounds, soundsHint, soundsState } from "./hearSounds";
import LiveWords from "./components/LiveWords";
import { StatusCorner, StatusTopBar, useStatusBoard } from "./components/StatusBoard";
import ServerPanel from "./components/ServerPanel";
import ToolsPanel from "./components/ToolsPanel";
import VectorPanel from "./components/VectorPanel";
import WorldPanel from "./components/WorldPanel";
import RemindersPanel from "./components/RemindersPanel";
import PcPanel from "./components/PcPanel";
import { CUBE_MORPH_ENABLED, EMOTION_VISUALS, LOOKUP_GAZE, deriveOrbEmotion, deriveOrbSleep, deriveOrbState, lookupPending, mixHex, shadeHex, type EmotionVisual } from "./orbDerive";
import OrbCanvas, { setBodyStyle, useBodyStyle } from "./components/OrbCanvas";
import { listen } from "@tauri-apps/api/event";
import GuideOverlay from "./guide/GuideOverlay";
import { useAttentionGaze } from "./guide/useAttentionGaze";
import { renderVisible, useRenderActivity, useRenderVisible } from "./renderGate";

/** Operator HTTP API aggregate (brain/operator_server.py — started from avaagent.py). */
type Snapshot = Record<string, unknown>;
type ChatMessage = {
  role?: string;
  content?: string;
  source?: string;            // zeke | claude_code | ava_response | ava_initiative | unknown_user | <person_id>
  meta?: Record<string, unknown>;
  ts?: number;
};

// ── Presence-v2 feature flags ───────────────────────────────────────────
// When PRESENCE_V2_ENABLED is true, the streaming speaking-text and
// inner-state-line regions render. The earlier drift symptom (orb falling
// off-screen on snapshot ticks) was traced to two interacting patterns:
//
//   (a) `key={text || "empty"}` on the text divs forced React to unmount
//       and remount the element on every content change.
//   (b) The `from { transform: translateY(2px) }` entry keyframe in
//       speakingFadeIn fires fresh on each remount. Per-tick remounts
//       caused per-tick transform shifts that didn't fully settle before
//       the next remount, producing cumulative drift.
//
// Fix: removed `key=` from both divs so React reuses the same DOM node
// across content changes. The empty→live class transition still drives
// a one-shot fade-in on each speaking session start; subsequent word
// updates within a session no longer trigger animation.
//
// PRESENCE_V2_CUBE_MORPH_ENABLED gates the OrbCanvas cube-morph
// independently so the user can verify text+inner-state stable, then
// flip the cube-morph flag separately if drift returns.
const PRESENCE_V2_ENABLED = true;
const PRESENCE_V2_CUBE_MORPH_ENABLED = CUBE_MORPH_ENABLED; // shared with the widget (orbDerive.ts)

const TABS = [
  { id: "voice" as const, label: "Voice" },
  { id: "server" as const, label: "Server" },
  { id: "vector" as const, label: "Vector" },
  { id: "world" as const, label: "World" },
  { id: "reminders" as const, label: "Reminders" },
  { id: "pc" as const, label: "PC" },
  { id: "chat" as const, label: "Chat" },
  { id: "brain" as const, label: "Brain" },
  { id: "status" as const, label: "Status / Heartbeat" },
  { id: "memory" as const, label: "Memory" },
  { id: "tools" as const, label: "Tools" },
  { id: "models" as const, label: "Models / Brains" },
  { id: "creative" as const, label: "Creative" },
  { id: "finetune" as const, label: "Finetune" },
  { id: "workbench" as const, label: "Workbench" },
  { id: "plans" as const, label: "Plans" },
  { id: "journal" as const, label: "Journal" },
  { id: "learning" as const, label: "Learning" },
  { id: "people" as const, label: "People" },
  { id: "proposals" as const, label: "Proposals" },
  { id: "identity" as const, label: "Identity" },
  { id: "debug" as const, label: "Debug" },
];
type TabId = (typeof TABS)[number]["id"];

// Redesign 2026-10-06: the panel's tabs, grouped. Any tab not listed lands in "Other" — nothing is lost.
const NAV_GROUPS: { title: string; ids: string[] }[] = [
  { title: "Me", ids: ["voice", "vector", "memory", "brain", "journal", "learning", "identity"] },
  { title: "Around me", ids: ["people", "world", "reminders", "pc", "server", "chat", "tools"] },
  { title: "Workshop", ids: ["plans", "proposals", "workbench", "creative", "models", "finetune"] },
  { title: "System", ids: ["status", "debug"] },
];
// What I'm doing, in plain words, for the header ("here · listening").
const STATE_WORDS: Record<string, string> = {
  listening: "listening", attentive: "listening closely", speaking: "talking", thinking: "thinking",
  deep: "thinking hard", sleeping: "asleep", waking: "waking up", offline: "offline",
};
const Ico = ({ d }: { d: string }) => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
);
const ICON = {
  mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM19 11a7 7 0 0 1-14 0M12 18v3",
  micOff: "M3 3l18 18M9 9v3a3 3 0 0 0 5 2.2M15 9.3V6a3 3 0 0 0-5.9-.6M19 11a7 7 0 0 1-1.2 3.9M5 11a7 7 0 0 0 11 5.7M12 18v3",
  speaker: "M4 9h4l5-4v14l-5-4H4zM17 9a4 4 0 0 1 0 6M19.5 6.5a8 8 0 0 1 0 11",
  speakerOff: "M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6",
  menu: "M4 7h16M4 12h16M4 17h10",
  power: "M12 3v8M6.3 6.3a8 8 0 1 0 11.4 0",
  send: "M5 12h13M13 6l6 6-6 6",
};


function hexToRgbTriplet(hex: string): string {
  const clean = hex.replace("#", "").trim();
  const full = clean.length === 3 ? clean.split("").map((c) => `${c}${c}`).join("") : clean;
  const n = Number.parseInt(full.slice(0, 6), 16);
  if (!Number.isFinite(n)) return "26 108 245";
  return `${(n >> 16) & 255} ${(n >> 8) & 255} ${n & 255}`;
}



type FinetunePrereq = {
  ready?: boolean;
  issues?: string[];
  checks?: Record<string, boolean>;
  free_gb?: number;
};


function asRecord(v: unknown): Record<string, unknown> | undefined {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : undefined;
}

/** "2 s ago" / "4 min ago" / "3 h ago" / "2 d ago" from a unix-seconds timestamp; "" when unknown. */
function fmtAgo(tsSec: unknown): string {
  const t = Number(tsSec);
  if (!Number.isFinite(t) || t <= 0) return "";
  const s = Math.max(0, Math.round(Date.now() / 1000 - t));
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

/** A string field if it's a non-empty string, else "" — never lets an object reach JSX. */
function strField(v: unknown): string {
  return typeof v === "string" ? v.trim() : typeof v === "number" ? String(v) : "";
}

// ── Custom tab renderer ──────────────────────────────────────────────────────
// Tabs created at runtime via brain/command_builder. Read from
// /api/v1/ui/custom_tabs. The config.content_type drives the rendering.

type CustomTabConfig = {
  id: string;
  name: string;
  content_type: string;
  data_source?: string;
  config?: Record<string, unknown>;
};

function CustomTabRenderer({ config, snap }: { config: CustomTabConfig; snap: Snapshot | null }) {
  const t = config.content_type;
  if (t === "web_embed") {
    const url = String(config.data_source || "");
    return (
      <div className="op-pane">
        <h1 className="op-h1">{config.name}</h1>
        {url ? (
          <iframe
            src={url}
            title={config.name}
            style={{ width: "100%", height: "70vh", border: "none", borderRadius: 6, background: "#0b0f1a" }}
          />
        ) : (
          <p className="op-muted">No URL configured.</p>
        )}
      </div>
    );
  }
  if (t === "journal_view") {
    return (
      <div className="op-pane">
        <h1 className="op-h1">{config.name}</h1>
        <p className="op-muted">Pulls from <code>{String(config.data_source || "/api/v1/journal/shared")}</code>.</p>
        <div style={{ marginTop: 12, opacity: 0.85 }}>
          {/* Lightweight inline viewer — full impl reads journal entries on focus. */}
          <iframe
            src={withToken(`${API_BASE}${String(config.data_source || "/api/v1/journal/shared")}`)}
            title={`${config.name}-journal`}
            style={{ width: "100%", height: "60vh", border: "none", borderRadius: 6, background: "#0b0f1a" }}
          />
        </div>
      </div>
    );
  }
  if (t === "custom_stats") {
    const fields = (config.config?.stats_fields as string[] | undefined) || [];
    return (
      <div className="op-pane">
        <h1 className="op-h1">{config.name}</h1>
        <pre className="debug-pre" style={{ maxHeight: "70vh", overflow: "auto" }}>
          {fields.length === 0
            ? JSON.stringify(snap, null, 2)
            : JSON.stringify(
                fields.reduce<Record<string, unknown>>((acc, f) => {
                  acc[f] = (snap as Record<string, unknown> | null)?.[f];
                  return acc;
                }, {}),
                null,
                2,
              )}
        </pre>
      </div>
    );
  }
  if (t === "image_gallery") {
    return (
      <div className="op-pane">
        <h1 className="op-h1">{config.name}</h1>
        <p className="op-muted">Image gallery — fetch from <code>{String(config.data_source || "/api/v1/images/list")}</code>.</p>
      </div>
    );
  }
  if (t === "data_display") {
    return (
      <div className="op-pane">
        <h1 className="op-h1">{config.name}</h1>
        <p className="op-muted">Data from <code>{String(config.data_source || "")}</code>.</p>
      </div>
    );
  }
  if (t === "chat_log") {
    return (
      <div className="op-pane">
        <h1 className="op-h1">{config.name}</h1>
        <p className="op-muted">Chat log filter — UI TBD.</p>
      </div>
    );
  }
  return (
    <div className="op-pane">
      <h1 className="op-h1">{config.name}</h1>
      <p className="op-muted">Unknown content type: <code>{t}</code></p>
    </div>
  );
}

type CustomTab = {
  id: string;
  name: string;
  content_type: string;
  data_source?: string;
  config?: Record<string, unknown>;
};

export default function App() {
  const bodyStyle = useBodyStyle();
  // Tab id can be a built-in TabId OR a custom tab id created at runtime.
  const [tab, setTab] = useState<string>("voice");
  const [customTabs, setCustomTabs] = useState<CustomTab[]>([]);
  const [online, setOnline] = useState(false);
  const [connecting, setConnecting] = useState(true);
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [pollErr, setPollErr] = useState<string>("");
  const [lastUpdated, setLastUpdated] = useState<number | null>(null);

  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [chatHist, setChatHist] = useState<ChatMessage[]>([]);
  const [lastChatErr, setLastChatErr] = useState<string>("");
  const [wbActionMsg, setWbActionMsg] = useState<string>("");
  // Phase 55: drag-drop file input
  const [dropHover, setDropHover] = useState(false);
  const [dropProcessing, setDropProcessing] = useState(false);
  const [chatThinking, setChatThinking] = useState(false);
  const chatScrollRef = useRef<HTMLDivElement | null>(null);
  const [cameraTick, setCameraTick] = useState(() => Date.now());
  const [sttListening, setSttListening] = useState(false);
  const [sttProcessing, setSttProcessing] = useState(false);
  const [cameraFrameOk, setCameraFrameOk] = useState(false);
  const [presenceCameraOk, setPresenceCameraOk] = useState(false);
  const [brainGraph, setBrainGraph] = useState<{ nodes: BrainNode[]; edges: BrainEdge[]; stats?: Record<string, unknown> }>({
    nodes: [],
    edges: [],
  });
  const [brainLoading, setBrainLoading] = useState(false);
  const [brainGraphError, setBrainGraphError] = useState<string>("");
  const [brainActive, setBrainActive] = useState<{ active_nodes: BrainNode[]; firing_paths: BrainEdge[] }>({
    active_nodes: [],
    firing_paths: [],
  });
  // Middle-click → recenter orb. orbRecenterCounter increments on each
  // middle-click; OrbCanvas watches the prop and snaps drift back to (0,0).
  // orbRecenterPulse drives a brief scale-up CSS animation so the user gets
  // immediate visual feedback even before the Three.js drift settles.
  const [orbRecenterCounter, setOrbRecenterCounter] = useState(0);
  const [orbRecenterPulse, setOrbRecenterPulse] = useState(false);
  // 12-16 brain v2: my live tool registry becomes the motor strip (fetched once when the Brain tab opens).
  const [brainTools, setBrainTools] = useState<{ name: string; description?: string }[]>([]);
  useEffect(() => {
    if (tab !== "brain" || brainTools.length) return;
    getJson<{ tools?: { name: string; description?: string }[] }>("/api/v1/tools").then((d) => setBrainTools(d.tools ?? [])).catch(() => {});
  }, [tab, brainTools.length]);
  const [finetuneStatus, setFinetuneStatus] = useState<Record<string, unknown>>({});
  const [finetunePrep, setFinetunePrep] = useState<Record<string, unknown>>({});
  const [finetunePrereq, setFinetunePrereq] = useState<FinetunePrereq>({});
  const [finetuneLog, setFinetuneLog] = useState<string[]>([]);
  const [finetuneBusy, setFinetuneBusy] = useState(false);

  const [overrideModel, setOverrideModel] = useState("");
  const [overrideMode, setOverrideMode] = useState("");
  const [routeMsg, setRouteMsg] = useState<string>("");

  const [identity, setIdentity] = useState<{ identity: string; soul: string; user: string; err?: string }>({
    identity: "",
    soul: "",
    user: "",
  });

  const [plans, setPlans] = useState<{ plans?: Record<string, unknown>[]; active_count?: number } | null>(null);
  const [plansBusy, setPlansBusy] = useState(false);
  const [planGoalInput, setPlanGoalInput] = useState("");
  const [planMsg, setPlanMsg] = useState("");

  // Phase 86: journal state
  const [journalEntries, setJournalEntries] = useState<Record<string, unknown>[] | null>(null);
  const [journalBusy, setJournalBusy] = useState(false);
  const [journalTotal, setJournalTotal] = useState(0);
  const [journalSharedCount, setJournalSharedCount] = useState(0);

  // Phase 94: learning tab state
  const [learningLog, setLearningLog] = useState<Record<string, unknown>[] | null>(null);
  const [learningGaps, setLearningGaps] = useState<{ topic: string; note?: string }[]>([]);
  const [learningWeekSummary, setLearningWeekSummary] = useState<string>("");
  const [learningBusy, setLearningBusy] = useState(false);

  // Phase 94: people tab state
  const [profiles, setProfiles] = useState<Record<string, unknown>[] | null>(null);
  const [peopleBusy, setPeopleBusy] = useState(false);


  const [proposals, setProposals] = useState<Record<string, unknown>[] | null>(null);
  const [proposalMsg, setProposalMsg] = useState("");
  const [proposalsBusy, setProposalsBusy] = useState(false);
  const [identityExtensions, setIdentityExtensions] = useState<string | null>(null);

  // 2026-10-06 dead-tab sweep: real data from brain/app_extra_routes.py (/api/v1/app/*).
  const [sceneInfo, setSceneInfo] = useState<{ text: string; ts: number | null } | null>(null);
  const [brainsInfo, setBrainsInfo] = useState<Record<string, unknown> | null>(null);
  const [wbList, setWbList] = useState<Record<string, unknown>[] | null>(null);
  const [wbListBusy, setWbListBusy] = useState(false);
  const [imageGenMsg, setImageGenMsg] = useState("");

  const [apiCallLog, setApiCallLog] = useState<ApiLogEntry[]>([]);
  const [lastChatResponse, setLastChatResponse] = useState<Record<string, unknown> | null>(null);
  const [lastSnapshotRaw, setLastSnapshotRaw] = useState<Snapshot | null>(null);
  const [debugExportText, setDebugExportText] = useState<string>("");
  const [debugExportBusy, setDebugExportBusy] = useState(false);
  const [appEventLog, setAppEventLog] = useState<{ ts: string; message: string }[]>([]);
  const [shutdownConfirmOpen, setShutdownConfirmOpen] = useState(false);
  const [shutdownInProgress, setShutdownInProgress] = useState(false);
  const [shutdownGoodbye, setShutdownGoodbye] = useState("");
  const [shutdownDone, setShutdownDone] = useState(false);
  const [shutdownError, setShutdownError] = useState<string>("");
  const [shutdownWindowCloseHint, setShutdownWindowCloseHint] = useState(false);
  const [inputMuted, setInputMuted] = useState(false);
  const [backendShutdownDetected, setBackendShutdownDetected] = useState(false);
  const [operatorOpen, setOperatorOpen] = useState(false);
  const [guideFloating, setGuideFloating] = useState(false);   // my eye has lifted onto the guide layer
  const homeGaze = useAttentionGaze();                          // the whole ball turns toward who I'm following
  const [cameraOverlayOpen, setCameraOverlayOpen] = useState(false);

  // Connectivity state
  const [connOnline, setConnOnline] = useState(false);
  const [connQuality, setConnQuality] = useState<string>("offline");
  const [connCloudAvailable, setConnCloudAvailable] = useState(false);

  // Creative / image generation state
  const [imagePrompt, setImagePrompt] = useState("");
  const [imageStyle, setImageStyle] = useState("");
  const [imageBusy, setImageBusy] = useState(false);
  const [imageResult, setImageResult] = useState<string | null>(null);
  const [imageList, setImageList] = useState<Record<string, unknown>[]>([]);
  const [imageListBusy, setImageListBusy] = useState(false);
  const [comfyuiOnline, setComfyuiOnline] = useState(false);

  // Phase 79: onboarding overlay
  const [onboardingActive, setOnboardingActive] = useState(false);
  const [onboardingStage, setOnboardingStage] = useState<string | null>(null);
  const [onboardingReply, setOnboardingReply] = useState<string>("");
  const [onboardingInput, setOnboardingInput] = useState("");
  const [onboardingBusy, setOnboardingBusy] = useState(false);
  const [onboardingStageIndex, setOnboardingStageIndex] = useState(0);
  const [onboardingStageCount, setOnboardingStageCount] = useState(13);
  const PHOTO_STAGES_UI = ["photo_front", "photo_left", "photo_right", "photo_up", "photo_down"];
  const [liveFrameSrcRaw, setLiveFrameSrc] = useState<string | null>(null);
  // 11-02: nobody can see the window (minimized / covered) ⇒ drop the MJPEG <img> source. That closes the stream,
  // so ~19 fps of 1280x720 JPEGs stop being fetched + decoded for a thumbnail no one is looking at.
  const [camEpoch, setCamEpoch] = useState(0);   // bumped after any failed poll: a cut MJPEG <img> never says so
  const windowSeen = useRenderVisible();
  const liveFrameSrc = windowSeen ? liveFrameSrcRaw : null;
  // mem0 memory state — refreshed every 30s while Memory tab is active.
  const [mem0Entries, setMem0Entries] = useState<Array<Record<string, unknown>>>([]);
  const [mem0Searching, setMem0Searching] = useState<boolean>(false);
  const [mem0SearchQuery, setMem0SearchQuery] = useState<string>("");
  const [mem0SearchResults, setMem0SearchResults] = useState<Array<Record<string, unknown>> | null>(null);
  // Fast TTS amplitude poll — drives the orb's real-time speech reaction.
  // Pulled separately from the slow snapshot poll so the orb pulses with each
  // syllable instead of every 5 seconds.
  const [liveTtsAmp, setLiveTtsAmp] = useState<number>(0);
  const [liveTtsSpeaking, setLiveTtsSpeaking] = useState<boolean>(false);
  const liveTtsSpeakingRef = useRef<boolean>(false);
  liveTtsSpeakingRef.current = liveTtsSpeaking;
  // Inner thought cross-fade: hold the displayed thought, fade in new ones.
  const [displayedThought, setDisplayedThought] = useState<string>("");
  const [thoughtVisible, setThoughtVisible] = useState<boolean>(false);
  const prevOnlineRef = useRef<boolean | null>(null);
  // Widget standing mode (widget_pin tool, 2026-07-13): mirrors
  // snapshot.widget.pinned so the widget show/hide effect (below) can keep the
  // widget visible alongside the main window.
  const widgetPinnedRef = useRef<boolean>(false);
  const appStartedAtRef = useRef(Date.now());
  const connectStartRef = useRef(Date.now());
  const pollFailureCountRef = useRef(0);
  const sttPollRef = useRef<number | null>(null);

  const pushEvent = useCallback((message: string) => {
    const row = { ts: new Date().toISOString(), message };
    setAppEventLog((prev) => [row, ...prev].slice(0, 400));
  }, [shutdownDone, shutdownInProgress]);

  useEffect(() => {
    registerApiLogger((entry) => {
      setApiCallLog((prev) => [entry, ...prev].slice(0, 50));
    });
    return () => registerApiLogger(null);
  }, []);

  // Widget orb: show when main window minimizes, hide when restored — unless
  // PINNED (widget_pin tool, 2026-07-13): snapshot.widget.pinned holds the
  // widget up alongside the main window (standing mode, e.g. for pointing).
  useEffect(() => {
    let unlistenFocus: (() => void) | null = null;
    let unlistenBlur: (() => void) | null = null;
    let pollId: ReturnType<typeof setInterval> | null = null;
    let lastShown: boolean | null = null;

    const setupWidgetListeners = async () => {
      try {
        const { getCurrentWindow } = await import("@tauri-apps/api/window");
        const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
        const mainWin = getCurrentWindow();

        const showWidget = async () => {
          try {
            const widget = await WebviewWindow.getByLabel("widget");
            if (widget) await widget.show();
          } catch { /* widget window may not exist */ }
        };

        const hideWidget = async () => {
          try {
            const widget = await WebviewWindow.getByLabel("widget");
            if (widget) await widget.hide();
          } catch { /* widget window may not exist */ }
        };

        // Single arbiter: desired = minimized OR pinned. Acts only on CHANGE so
        // a backend force-show (pointing's SWP_SHOWWINDOW) is never fought.
        const applyDesired = async () => {
          const minimized = await mainWin.isMinimized();
          const desired = minimized || widgetPinnedRef.current;
          if (desired !== lastShown) {
            lastShown = desired;
            if (desired) await showWidget();
            else await hideWidget();
          }
        };

        // Event-based: blur fires when minimize button is clicked on Windows
        unlistenBlur = await mainWin.listen("tauri://blur", async () => {
          await new Promise((r) => setTimeout(r, 200));
          try { await applyDesired(); } catch { /* polling handles it */ }
        });

        unlistenFocus = await mainWin.listen("tauri://focus", async () => {
          try { await applyDesired(); } catch { /* polling handles it */ }
        });

        // Polling backup: catches cases where blur event doesn't fire (e.g.
        // Win+D) and applies pin/unpin flips within ~500ms.
        pollId = setInterval(async () => {
          try { await applyDesired(); } catch { /* Tauri not available in browser */ }
        }, 500);
      } catch {
        // Not running inside Tauri (dev browser) — no-op
      }
    };

    void setupWidgetListeners();
    return () => {
      unlistenFocus?.();
      unlistenBlur?.();
      if (pollId !== null) clearInterval(pollId);
    };
  }, []);

  const refreshSnapshotOnly = useCallback(async () => {
    setPollErr("");
    try {
      await getJson<{ ok?: boolean }>("/api/v1/health", 8000);
      const s = await getJson<Snapshot>("/api/v1/snapshot", 8000);
      setSnap(s);
      setLastSnapshotRaw(s);
      try {
        widgetPinnedRef.current = Boolean((s as { widget?: { pinned?: boolean } }).widget?.pinned);
      } catch { /* absent block = unpinned */ }
      if (pollFailureCountRef.current > 0) setCamEpoch((n) => n + 1);
      pollFailureCountRef.current = 0;
      setOnline(true);
      setConnecting(false);
      setBackendShutdownDetected(false);
      setLastUpdated(typeof s.ts === "number" ? s.ts * 1000 : Date.now());
    } catch (e) {
      pollFailureCountRef.current += 1;
      const elapsedMs = Date.now() - connectStartRef.current;
      const stillConnecting = elapsedMs < 120_000;
      if (stillConnecting) {
        // In connecting window — stay completely silent, keep retrying
        return;
      }
      // Past connecting window: require 3 consecutive failures before going offline.
      // This prevents a single slow/failed poll from causing an offline flash.
      if (pollFailureCountRef.current >= 3) {
        setConnecting(false);
        if (prevOnlineRef.current === true || shutdownInProgress || shutdownDone) {
          setBackendShutdownDetected(true);
        }
        setOnline(false);
        setSnap(null);
        setLastSnapshotRaw(null);
        setPollErr(e instanceof Error ? e.message : String(e));
      }
    }
  }, []);

  const pollChatHistory = useCallback(async (): Promise<ChatMessage[] | null> => {
    try {
      const histRes = await getJson<{ ok?: boolean; messages?: ChatMessage[] }>("/api/v1/chat/history");
      if (Array.isArray(histRes.messages)) {
        setChatHist(histRes.messages);
        return histRes.messages;
      }
    } catch {
      /* optional */
    }
    return null;
  }, []);

  const poll = useCallback(async () => {
    await refreshSnapshotOnly();
    await pollChatHistory();
  }, [refreshSnapshotOnly, pollChatHistory]);

  useEffect(() => {
    if (prevOnlineRef.current === null) {
      prevOnlineRef.current = online;
      return;
    }
    if (prevOnlineRef.current !== online) {
      pushEvent(`Backend ${online ? "online" : "offline"}`);
      prevOnlineRef.current = online;
    }
  }, [online, pushEvent]);

  useEffect(() => {
    void poll();
    const id = window.setInterval(() => void poll(), 5000);
    return () => window.clearInterval(id);
  }, [poll]);

  // ── Drift diagnostic ────────────────────────────────────────────────────
  // Measurement-only — DO NOT add fixes here. Three rounds of fix→regression
  // on the orb-drift bug means we don't actually know what's growing or
  // where the scroll is happening. This effect samples DOM measurements
  // every 5s on the same cadence as the snapshot poll, tagged with a tick
  // counter, so the user can paste 12+ ticks of console output and we can
  // diff tick=1 vs tick=12 to find the actual culprit.
  useEffect(() => {
    let tick = 0;
    const measure = () => {
      const sample = (sel: string) => {
        const el = document.querySelector(sel) as HTMLElement | null;
        if (!el) return { found: false } as const;
        const cs = window.getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        return {
          found: true,
          clientHeight: el.clientHeight,
          scrollHeight: el.scrollHeight,
          scrollTop: el.scrollTop,
          offsetHeight: el.offsetHeight,
          computedHeight: cs.height,
          computedMinHeight: cs.minHeight,
          rectTop: Math.round(rect.top * 100) / 100,
          rectBottom: Math.round(rect.bottom * 100) / 100,
        } as const;
      };
      const docEl = document.documentElement;
      const body = document.body;
      const data = {
        tick,
        time: new Date().toISOString().slice(11, 23),
        windowInner: { w: window.innerWidth, h: window.innerHeight },
        documentElement: {
          scrollTop: docEl.scrollTop,
          scrollHeight: docEl.scrollHeight,
          clientHeight: docEl.clientHeight,
        },
        body: {
          scrollTop: body.scrollTop,
          scrollHeight: body.scrollHeight,
          clientHeight: body.clientHeight,
        },
        presenceRoot: sample(".presence-root"),
        presenceStage: sample(".presence-stage"),
        presenceHudRow: sample(".presence-hud-row"),
        presenceSpeakingText: sample(".presence-speaking-text"),
        presenceOrbWrap: sample(".presence-orb-wrap"),
        orbCanvasShell: sample(".orb-canvas-shell"),
        presenceInnerStateLine: sample(".presence-inner-state-line"),
        presenceHudRowBottom: sample(".presence-hud-row-bottom"),
        presenceInputRow: sample(".presence-input-row"),
      };
      // One line per tick, structured — copy/paste-friendly for diffing.
      // eslint-disable-next-line no-console
      console.log(`[drift-debug tick=${tick}]`, JSON.stringify(data));
      tick += 1;
    };
    measure(); // tick=0 baseline at mount
    const id = window.setInterval(measure, 5000);
    return () => window.clearInterval(id);
  }, []);

  // Live TTS amplitude — polls /api/v1/tts/state at 100ms while online so the
  // orb reacts to the actual audio Kokoro is producing in real time.
  useEffect(() => {
    if (!online) {
      setLiveTtsAmp(0);
      setLiveTtsSpeaking(false);
      return;
    }
    let active = true;
    let timeoutId: number;
    const tick = async () => {
      try {
        const r = await getJson<{ ok: boolean; speaking?: boolean; amplitude?: number }>("/api/v1/tts/state");
        if (active && r) {
          setLiveTtsAmp(Number(r.amplitude ?? 0));
          setLiveTtsSpeaking(Boolean(r.speaking));
        }
      } catch { /* ignore */ }
      if (active) {
        // Poll fast (100ms) while speaking, slower (500ms) when idle.
        const next = liveTtsSpeakingRef.current ? 100 : 500;
        timeoutId = window.setTimeout(tick, next);
      }
    };
    timeoutId = window.setTimeout(tick, 0);
    return () => { active = false; window.clearTimeout(timeoutId); };
  }, [online]);

  // ── Ear-mute sync (wired 2026-07-10) — the Input-on button used to be UI-local
  // only; it now drives the backend ear mute (scratch/voice_control.json via
  // /api/v1/voice_input), which the voice daemon honors at capture time. Sync
  // state from the backend on connect so the pill reflects reality, not local
  // toggles from a previous orb session.
  useEffect(() => {
    if (!online) return;
    let active = true;
    (async () => {
      try {
        const r = await getJson<{ ok: boolean; muted?: boolean }>("/api/v1/voice_input");
        if (active && r?.ok) setInputMuted(Boolean(r.muted));
      } catch { /* backend without the endpoint: keep local-only behavior */ }
    })();
    return () => { active = false; };
  }, [online]);

  // ── Hear sounds: the phone flips the same switch, so keep looking. No route yet = no button.
  const [sounds, setSounds] = useState<HearSounds | null>(null);
  useEffect(() => {
    if (!online) return;
    const look = () => getJson<HearSounds>("/api/v1/hear_sounds").then(setSounds, () => setSounds(null));
    void look();
    const id = window.setInterval(look, 5000);
    return () => window.clearInterval(id);
  }, [online]);
  const toggleSounds = () => postJson<HearSounds>("/api/v1/hear_sounds", { on: !sounds?.on }).then(setSounds, () => setSounds(null));

  const toggleInputMute = async () => {
    const want = !inputMuted;
    setInputMuted(want); // optimistic — reconciled from the response below
    try {
      const r = await postJson<{ ok: boolean; muted?: boolean }>("/api/v1/voice_input/toggle", { muted: want });
      if (r?.ok) setInputMuted(Boolean(r.muted));
    } catch { /* backend unreachable: local mute still blocks the orb's own inputs */ }
  };

  // ── UI tab routing — polls /api/v1/ui/tab every 1s; switches tab when set
  useEffect(() => {
    if (!online) return;
    let active = true;
    const tick = async () => {
      try {
        const r = await getJson<{ tab?: string | null }>("/api/v1/ui/tab");
        if (active && r && typeof r.tab === "string" && r.tab) {
          setTab(r.tab);
        }
      } catch { /* ignore */ }
    };
    const id = window.setInterval(tick, 1000);
    return () => { active = false; window.clearInterval(id); };
  }, [online]);

  // ── Mem0 memories — polled when Memory tab is open. Lightweight list.
  useEffect(() => {
    if (!online || tab !== "memory") return;
    let active = true;
    const fetchMem = async () => {
      try {
        const r = await getJson<{ ok?: boolean; entries?: Array<Record<string, unknown>> }>("/api/v1/memory/mem0");
        if (active && Array.isArray(r?.entries)) setMem0Entries(r.entries);
      } catch { /* ignore */ }
    };
    void fetchMem();
    const id = window.setInterval(fetchMem, 30000);
    return () => { active = false; window.clearInterval(id); };
  }, [online, tab]);

  const runMem0Search = useCallback(async () => {
    const q = mem0SearchQuery.trim();
    if (!q) return;
    setMem0Searching(true);
    try {
      const r = await postJson<{ ok?: boolean; results?: Array<Record<string, unknown>> }>(
        "/api/v1/memory/mem0/search", { query: q, limit: 10 }
      );
      setMem0SearchResults(Array.isArray(r?.results) ? r.results : []);
    } catch {
      setMem0SearchResults([]);
    } finally {
      setMem0Searching(false);
    }
  }, [mem0SearchQuery]);

  const deleteMem0Entry = useCallback(async (id: string) => {
    try {
      await fetch(`${API_BASE}/api/v1/memory/mem0/${id}`, { method: "DELETE", headers: authHeaders() });
      setMem0Entries((prev) => prev.filter((e) => String(e.id) !== id));
      setMem0SearchResults((prev) => prev ? prev.filter((e) => String(e.id) !== id) : prev);
    } catch { /* ignore */ }
  }, []);

  // ── Custom tabs — polled at mount and every 30s. Tab list is small.
  useEffect(() => {
    if (!online) return;
    let active = true;
    const fetchTabs = async () => {
      try {
        const r = await getJson<{ ok?: boolean; tabs?: CustomTab[] }>("/api/v1/ui/custom_tabs");
        if (active && Array.isArray(r?.tabs)) setCustomTabs(r.tabs);
      } catch { /* ignore */ }
    };
    void fetchTabs();
    const id = window.setInterval(fetchTabs, 30000);
    return () => { active = false; window.clearInterval(id); };
  }, [online]);

  // Inner-thought cross-fade animation. When the snapshot reports a new
  // current_thought, fade out the old one over 1s, swap, then fade in over 1s
  // and hold for 8s. Idempotent if the thought string doesn't change.
  // Read inline so this effect doesn't depend on a downstream declaration.
  const _innerLifeThoughtFromSnap = String(
    ((snap as Record<string, unknown> | null)?.inner_life as Record<string, unknown> | undefined)
      ?.current_thought ?? ""
  ).trim();
  useEffect(() => {
    if (!_innerLifeThoughtFromSnap) {
      setThoughtVisible(false);
      return;
    }
    if (_innerLifeThoughtFromSnap === displayedThought) {
      setThoughtVisible(true);
      return;
    }
    setThoughtVisible(false);
    const swap = window.setTimeout(() => {
      setDisplayedThought(_innerLifeThoughtFromSnap);
      setThoughtVisible(true);
    }, 1000);
    const fadeOut = window.setTimeout(() => {
      setThoughtVisible(false);
    }, 9000);
    return () => {
      window.clearTimeout(swap);
      window.clearTimeout(fadeOut);
    };
  }, [_innerLifeThoughtFromSnap]); // eslint-disable-line react-hooks/exhaustive-deps

  // Live camera feed — MJPEG stream when the runtime has it, else polls /api/v1/camera/live_frame at ~30fps. Always running,
  // not gated by active tab, so any view that displays the camera always has a
  // fresh frame ready. Bumped from 5fps (200ms) to 30fps (33ms) 2026-05-20 to
  // match the capture loop's 30fps target — smoother feed for human eyes which
  // perceive ~60fps motion. Server-side cache in orb_http reduced to ~16ms.
  useEffect(() => {
    if (!online) {
      setLiveFrameSrc(null);
      return;
    }
    let active = true;
    let timeoutId: number;
    // 2026-10-07: prefer the server-pushed MJPEG stream (/api/v1/camera/mjpeg) — the JSON poll
    // below paid a round trip + base64 per frame and ran ~12-15 fps from the tower. Probe that
    // the runtime has the endpoint (older runtimes 404) and fall back to polling if not. The
    // epoch query makes every reconnect (runtime restart -> online flips) open a fresh stream.
    const tryStream = async (): Promise<boolean> => {
      const url = withToken(`${API_BASE}/api/v1/camera/mjpeg?e=${Date.now()}`);
      const ctl = new AbortController();
      const timer = window.setTimeout(() => ctl.abort(), 4000);
      try {
        const res = await fetch(url, { signal: ctl.signal });
        const ok = res.ok && (res.headers.get("content-type") || "").startsWith("multipart/x-mixed-replace");
        ctl.abort();
        if (ok && active) setLiveFrameSrc(withToken(`${API_BASE}/api/v1/camera/mjpeg?e=${Date.now()}`));
        return ok;
      } catch {
        return false;
      } finally {
        window.clearTimeout(timer);
      }
    };
    const fetchFrame = async () => {
      if (!renderVisible()) { if (active) timeoutId = window.setTimeout(fetchFrame, 500); return; }   // unseen: idle
      try {
        const r = await getJson<{ ok: boolean; b64?: string; age_sec?: number }>("/api/v1/camera/live_frame");
        if (active) {
          if (r.ok && r.b64) {
            setLiveFrameSrc(`data:image/jpeg;base64,${r.b64}`);
          } else {
            setLiveFrameSrc(null);
          }
        }
      } catch { /* ignore */ }
      if (active) timeoutId = window.setTimeout(fetchFrame, 33);
    };
    void tryStream().then((streaming) => {
      if (active && !streaming) timeoutId = window.setTimeout(fetchFrame, 0);
    });
    return () => { active = false; window.clearTimeout(timeoutId); };
  }, [online, camEpoch]);

  // Phase 63: WebSocket real-time transport (with REST fallback)
  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectId: ReturnType<typeof setTimeout> | null = null;

    const connect = () => {
      try {
        const wsUrl = withToken(API_BASE.replace(/^http/, "ws") + "/ws");
        ws = new WebSocket(wsUrl);
        ws.onopen = () => { /* connected */ };
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data as string);
            if (msg.type === "snapshot" && msg.data) {
              setSnap(msg.data as Snapshot);
              // online state is authoritative from REST poll only — WS never sets it
            } else if (msg.type === "delta") {
              setSnap((prev) => prev ? { ...prev, ...Object.fromEntries(Object.entries(msg).filter(([k]) => k !== "type")) } : prev);
            }
          } catch { /* ignore parse errors */ }
        };
        ws.onerror = () => { /* silent — REST poll is authoritative for online state */ };
        ws.onclose = () => {
          ws = null;
          if (reconnectId) clearTimeout(reconnectId);
          reconnectId = setTimeout(connect, 5000);
        };
      } catch { /* WebSocket unavailable */ }
    };

    connect();
    return () => {
      if (reconnectId) clearTimeout(reconnectId);
      ws?.close();
    };
  }, []);

  // Phase 55: drag-drop file input via Tauri event
  useEffect(() => {
    let unlisten: (() => void) | undefined;
    let unlistenHover: (() => void) | undefined;
    let unlistenLeave: (() => void) | undefined;

    const setup = async () => {
      try {
        unlistenHover = await listen("tauri://drag-over", () => setDropHover(true)) as unknown as () => void;
        unlistenLeave = await listen("tauri://drag-leave", () => setDropHover(false)) as unknown as () => void;
        unlisten = await listen<{ paths: string[] }>("tauri://drag-drop", async (event) => {
          setDropHover(false);
          const paths: string[] = event.payload?.paths ?? [];
          if (!paths.length) return;
          setDropProcessing(true);
          try {
            for (const p of paths.slice(0, 3)) {
              await postJson("/api/v1/chat", { message: `[Dropped file: ${p}]` });
            }
            await poll();
          } catch { /* ok */ } finally {
            setDropProcessing(false);
          }
        }) as unknown as () => void;
      } catch { /* Tauri API unavailable in browser */ }
    };
    void setup();
    return () => { unlisten?.(); unlistenHover?.(); unlistenLeave?.(); };
  }, [poll]);

  useEffect(() => {
    if (tab !== "identity") return;
    let cancelled = false;
    (async () => {
      try {
        const [identityMd, soul, user] = await Promise.all([
          getText("/api/v1/identity/IDENTITY").catch(() => ""),
          getText("/api/v1/identity/SOUL").catch(() => ""),
          getText("/api/v1/identity/USER").catch(() => ""),
        ]);
        if (!cancelled) setIdentity({ identity: identityMd, soul, user });
      } catch (e) {
        if (!cancelled)
          setIdentity((x) => ({
            ...x,
            err: e instanceof Error ? e.message : String(e),
          }));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [tab]);

  useEffect(() => {
    const el = chatScrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [chatHist, chatThinking]);

  const fetchPlans = useCallback(async () => {
    setPlansBusy(true);
    try {
      const data = await getJson("/api/v1/plans");
      setPlans(data as { plans?: Record<string, unknown>[]; active_count?: number });
    } catch {
      // keep stale
    } finally {
      setPlansBusy(false);
    }
  }, []);

  useEffect(() => {
    if (tab !== "plans") return;
    void fetchPlans();
  }, [tab, fetchPlans]);

  useEffect(() => {
    if (tab !== "journal") return;
    setJournalBusy(true);
    getJson("/api/v1/journal/entries")
      .then((d) => {
        const r = d as Record<string, unknown>;
        setJournalEntries((r.entries as Record<string, unknown>[]) ?? []);
        setJournalTotal(typeof r.total === "number" ? r.total : 0);
        setJournalSharedCount(typeof r.shared_count === "number" ? r.shared_count : 0);
      })
      .catch(() => {})
      .finally(() => setJournalBusy(false));
  }, [tab]);

  useEffect(() => {
    if (tab !== "learning") return;
    setLearningBusy(true);
    getJson<{ entries?: unknown; gaps?: unknown }>("/api/v1/app/learning")
      .then((d) => {
        const entries = Array.isArray(d.entries)
          ? (d.entries.filter((e) => asRecord(e)) as Record<string, unknown>[])
          : [];
        setLearningLog(entries);
        const gaps = Array.isArray(d.gaps) ? d.gaps : [];
        setLearningGaps(
          gaps
            .map((g) => {
              const r = asRecord(g);
              const topic = r ? strField(r.topic) : strField(g);
              const note = r ? strField(r.note) : "";
              return note ? { topic, note } : { topic };
            })
            .filter((g) => g.topic),
        );
        // Entries arrive newest-first (last 100 rows of state/learning_log.jsonl).
        const weekAgo = Date.now() / 1000 - 7 * 86400;
        const thisWeek = entries.filter((e) => Number(e.ts) >= weekAgo).length;
        const newest = entries[0];
        setLearningWeekSummary(
          thisWeek > 0
            ? `${thisWeek}${thisWeek >= entries.length ? "+" : ""} learning entr${thisWeek === 1 ? "y" : "ies"} in the last 7 days.`
            : newest
              ? `Nothing new in the last 7 days. Last entry: ${strField(newest.date) || fmtAgo(newest.ts) || "unknown date"}.`
              : "",
        );
      })
      .catch(() => {})
      .finally(() => setLearningBusy(false));
  }, [tab]);

  useEffect(() => {
    if (tab !== "people") return;
    setPeopleBusy(true);
    getJson<{ people?: unknown }>("/api/v1/app/people")
      .then((d) => setProfiles(Array.isArray(d.people) ? (d.people.filter((p) => asRecord(p)) as Record<string, unknown>[]) : []))
      .catch(() => {})
      .finally(() => setPeopleBusy(false));
  }, [tab]);

  // Newest scene caption (state/scene_memory/keyframes.jsonl) — Voice + Chat awareness. Refreshed every
  // 15 s only while one of those tabs is open.
  useEffect(() => {
    if (tab !== "voice" && tab !== "chat") return;
    let cancelled = false;
    const load = () => {
      getJson<{ text?: unknown; ts?: unknown }>("/api/v1/app/scene")
        .then((d) => {
          if (cancelled) return;
          const ts = Number(d.ts);
          setSceneInfo({ text: strField(d.text), ts: Number.isFinite(ts) && ts > 0 ? ts : null });
        })
        .catch(() => {});
    };
    load();
    const id = window.setInterval(load, 15000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [tab]);

  useEffect(() => {
    if (tab !== "models") return;
    getJson<Record<string, unknown>>("/api/v1/app/brains")
      .then((d) => setBrainsInfo(d))
      .catch(() => {});
  }, [tab]);

  // Workbench proposals with real proposal_ids (snapshot workbench_meta never carries them). The route
  // runs selftests, so it is fetched on tab open / Refresh only.
  const fetchWbList = useCallback(async () => {
    setWbListBusy(true);
    try {
      const d = await getJson<{ proposals?: unknown }>("/api/v1/workbench/proposals");
      setWbList(Array.isArray(d.proposals) ? (d.proposals.filter((p) => asRecord(p)) as Record<string, unknown>[]) : []);
    } catch {
      // keep stale
    } finally {
      setWbListBusy(false);
    }
  }, []);

  useEffect(() => {
    if (tab !== "workbench") return;
    void fetchWbList();
  }, [tab, fetchWbList]);

  const fetchProposals = useCallback(async () => {
    setProposalsBusy(true);
    try {
      const d = await getJson("/api/v1/app/proposals");
      const r = d as Record<string, unknown>;
      setProposals(Array.isArray(r.proposals) ? (r.proposals.filter((p) => asRecord(p)) as Record<string, unknown>[]) : []);
      setIdentityExtensions(typeof r.extensions === "string" && r.extensions.trim() ? r.extensions : null);
    } catch {
      // keep stale
    } finally {
      setProposalsBusy(false);
    }
  }, []);

  useEffect(() => {
    if (tab !== "proposals") return;
    void fetchProposals();
  }, [tab, fetchProposals]);

  useEffect(() => {
    const id = window.setInterval(() => {
      if (renderVisible()) setCameraTick(Date.now());   // no stills for a window nobody can see
    }, 2000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    return () => {
      if (sttPollRef.current !== null) {
        window.clearInterval(sttPollRef.current);
      }
    };
  }, []);

  // Sync connectivity from snapshot
  useEffect(() => {
    if (!snap) return;
    const conn = asRecord(snap.connectivity);
    if (!conn) return;
    setConnOnline(Boolean(conn.online));
    setConnQuality(typeof conn.quality === "string" ? conn.quality : "offline");
    setConnCloudAvailable(Boolean(conn.cloud_models_available));
  }, [snap]);

  // Creative tab: load image list
  useEffect(() => {
    if (tab !== "creative") return;
    setImageListBusy(true);
    Promise.all([
      getJson("/api/v1/images/list"),
      getJson("/api/v1/connectivity"),
    ]).then(([imgList, conn]) => {
      const il = imgList as Record<string, unknown>;
      setImageList((il.images as Record<string, unknown>[]) ?? []);
      const c = conn as Record<string, unknown>;
      setComfyuiOnline(false); // will be set by separate check
      setConnOnline(Boolean(c.online));
      setConnCloudAvailable(Boolean(c.cloud_reachable));
    }).catch(() => {}).finally(() => setImageListBusy(false));
  }, [tab]);

  // Phase 79: sync onboarding state from snapshot
  useEffect(() => {
    if (!snap) return;
    const ob = asRecord(snap.onboarding);
    if (!ob) return;
    const active = Boolean(ob.active);
    setOnboardingActive(active);
    if (active) {
      setOnboardingStage(typeof ob.stage === "string" ? ob.stage : null);
      setOnboardingStageIndex(typeof ob.stage_index === "number" ? ob.stage_index : 0);
      setOnboardingStageCount(typeof ob.stage_count === "number" ? ob.stage_count : 13);
    }
  }, [snap]);

  const pollBrainGraph = useCallback(async (reason = "interval") => {
    setBrainLoading(true);
    setBrainGraphError("");
    pushEvent(`Brain graph fetch start (${reason})`);
    try {
      const res = await getJson<{ nodes?: BrainNode[]; edges?: BrainEdge[]; stats?: Record<string, unknown> }>(
        "/api/v1/brain/graph"
      );
      const nodes = Array.isArray(res.nodes) ? res.nodes : [];
      const edges = Array.isArray(res.edges) ? res.edges : [];
      pushEvent(`Brain graph fetch success: nodes=${nodes.length}, edges=${edges.length}`);
      // Stabilize: keep the previous reference if data is effectively unchanged.
      // This stops the D3 init effect from firing on every poll.
      setBrainGraph((prev) => {
        if (prev.nodes.length === nodes.length && prev.edges.length === edges.length) {
          let same = true;
          for (let i = 0; i < nodes.length; i++) {
            const a = nodes[i];
            const b = prev.nodes[i];
            if (
              !b ||
              a.id !== b.id ||
              a.label !== b.label ||
              Math.abs(Number(a.weight || 0) - Number(b.weight || 0)) > 0.03 ||
              // Activation bumps weight by only +0.04 — compare last_activated
              // too so usage lights re-render live (Zeke 2026-07-08).
              Math.abs(Number((a as any).last_activated || 0) - Number((b as any).last_activated || 0)) > 2
            ) {
              same = false;
              break;
            }
          }
          if (same) return prev;
        }
        return { nodes, edges, stats: res.stats ?? {} };
      });
      console.log("[brain] /api/v1/brain/graph", { nodes: nodes.length, edges: edges.length });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setBrainGraphError(msg);
      pushEvent(`Brain graph fetch failed: ${msg}`);
      console.log("[brain] /api/v1/brain/graph failed", msg);
      setBrainGraph({
        nodes: [],
        edges: [],
        stats: {},
      });
    } finally {
      setBrainLoading(false);
    }
  }, [pushEvent]);

  const startSttListen = async () => {
    if (sttListening || sttProcessing || inputMuted) return;
    setSttListening(true);
    setSttProcessing(false);
    try {
      await postJson<{ ok?: boolean; listening?: boolean }>("/api/v1/stt/listen", {});
      if (sttPollRef.current !== null) {
        window.clearInterval(sttPollRef.current);
      }
      sttPollRef.current = window.setInterval(() => {
        void (async () => {
          try {
            const res = await getJson<{ text?: string; ready?: boolean; processing?: boolean; error?: string }>(
              "/api/v1/stt/result"
            );
            setSttProcessing(Boolean(res.processing));
            if (!res.ready) return;
            if (sttPollRef.current !== null) {
              window.clearInterval(sttPollRef.current);
              sttPollRef.current = null;
            }
            setSttListening(false);
            setSttProcessing(false);
            const text = String(res.text ?? "").trim();
            if (text) {
              setChatInput(text);
              await sendChatText(text);
            } else if (res.error) {
              setLastChatErr(String(res.error));
            }
          } catch {
            // keep polling until ready
          }
        })();
      }, 500);
    } catch (e) {
      setSttListening(false);
      setSttProcessing(false);
      setLastChatErr(e instanceof Error ? e.message : String(e));
    }
  };

  const pollBrainActive = useCallback(async () => {
    try {
      const res = await getJson<{ active_nodes?: BrainNode[]; firing_paths?: BrainEdge[] }>("/api/v1/brain/active");
      setBrainActive({
        active_nodes: Array.isArray(res.active_nodes) ? res.active_nodes : [],
        firing_paths: Array.isArray(res.firing_paths) ? res.firing_paths : [],
      });
    } catch {
      // optional endpoint
    }
  }, []);

  useEffect(() => {
    if (tab !== "brain") return;
    void pollBrainGraph("tab-open");
    void pollBrainActive();
    const id = window.setInterval(() => {
      void pollBrainGraph("interval");
      void pollBrainActive();
    }, 3000);
    return () => window.clearInterval(id);
  }, [pollBrainGraph, pollBrainActive, tab]);

  const fetchFinetuneStatus = useCallback(async () => {
    try {
      const res = await getJson<Record<string, unknown>>("/api/v1/finetune/status");
      setFinetuneStatus(res);
    } catch {
      // optional endpoint
    }
  }, []);

  const fetchFinetuneLog = useCallback(async () => {
    try {
      const res = await getJson<{ ok?: boolean; lines?: string[] }>("/api/v1/finetune/log");
      setFinetuneLog(Array.isArray(res.lines) ? res.lines.slice(-20) : []);
    } catch {
      // optional endpoint
    }
  }, []);

  const prepareFinetuneDataset = async () => {
    setFinetuneBusy(true);
    try {
      const res = await postJson<Record<string, unknown>>("/api/v1/finetune/prepare", {});
      setFinetunePrep(res);
      const validation = asRecord(res.validation);
      const checks = asRecord(res.checks) as Record<string, boolean> | undefined;
      setFinetunePrereq({
        ready: Boolean(res.ok),
        issues: Array.isArray(validation?.issues) ? (validation?.issues as string[]) : [],
        checks: checks,
      });
      await fetchFinetuneStatus();
      await fetchFinetuneLog();
    } catch (e) {
      setFinetunePrep({ ok: false, error: e instanceof Error ? e.message : String(e) });
    } finally {
      setFinetuneBusy(false);
    }
  };

  const startFinetune = async () => {
    setFinetuneBusy(true);
    try {
      const res = await postJson<Record<string, unknown>>("/api/v1/finetune/start", {});
      const checks = asRecord(res.checks) as Record<string, boolean> | undefined;
      setFinetunePrereq({
        ready: Boolean(res.ok),
        issues: Array.isArray(res.issues) ? (res.issues as string[]) : [],
        checks,
      });
      setFinetunePrep(res);
      await fetchFinetuneStatus();
      await fetchFinetuneLog();
    } catch (e) {
      setFinetunePrep({ ok: false, error: e instanceof Error ? e.message : String(e) });
    } finally {
      setFinetuneBusy(false);
    }
  };

  useEffect(() => {
    void fetchFinetuneStatus();
    void fetchFinetuneLog();
    const id = window.setInterval(() => {
      void fetchFinetuneStatus();
      void fetchFinetuneLog();
    }, 5000);
    return () => window.clearInterval(id);
  }, [fetchFinetuneStatus, fetchFinetuneLog]);

  const ribbon = asRecord(snap?.ribbon);
  const hb = asRecord(snap?.heartbeat_runtime);
  const models = asRecord(snap?.models);
  const memory = asRecord(snap?.memory_continuity);
  const wb = asRecord(snap?.workbench);
  const tts = asRecord(snap?.tts);
  const mood = asRecord(snap?.mood);
  const style = asRecord(snap?.style);
  const snapshotBrainGraph = asRecord(snap?.brain_graph);
  const toolsBlock = asRecord(snap?.tools);

  // Dual-brain status from snapshot
  const dualBrain = asRecord((snap as Record<string, unknown> | null)?.dual_brain);
  const dbStreamA = asRecord(dualBrain?.stream_a);
  const dbStreamB = asRecord(dualBrain?.stream_b);
  const dbBusy = Boolean(dbStreamB?.busy);
  const dbCurrentTask = typeof dbStreamB?.current_task === "string" ? dbStreamB.current_task : null;
  const dbLiveThinking = Boolean(dbStreamB?.live_thinking);
  const dbPendingInsight = Boolean(dualBrain?.pending_insight);
  const dbQueueDepth = typeof dbStreamB?.queue_depth === "number" ? dbStreamB.queue_depth : 0;
  const dbTasksToday = typeof dbStreamB?.tasks_today === "number" ? dbStreamB.tasks_today : 0;
  const dbStreamABusy = Boolean(dbStreamA?.busy);
  const toolsRegistry = asRecord(toolsBlock?.tools_registry);

  // Mic mute only stops me HEARING you — typing always works (Zeke 2026-10-06: "you should still be able to type").
  const sendChatText = async (rawText: string) => {
    const t = rawText.trim();
    if (!t) return;
    setChatBusy(true);
    setChatThinking(true);
    setLastChatErr("");
    pushEvent(`Chat: sending user message (${t.length} chars)`);
    setChatHist((prev) => [...prev, { role: "user", content: t }]);
    setChatInput("");
    try {
      const response = await postJson<Record<string, unknown>>("/api/v1/chat", { message: t });
      setLastChatResponse({
        ...response,
        debug_reply_source:
          typeof response.debug_reply_source === "string" ? response.debug_reply_source : "empty",
      });

      const reply =
        (typeof response.reply === "string" && response.reply.trim()) ||
        (typeof response.assistant_reply === "string" && response.assistant_reply.trim()) ||
        (typeof response.message === "string" && response.message.trim()) ||
        (typeof response.text === "string" && response.text.trim()) ||
        "";

      if (reply) {
        setChatHist((prev) => [...prev, { role: "assistant", content: reply }]);
        pushEvent(`Chat: received reply (${reply.length} chars)`);
        void refreshSnapshotOnly();
        return;
      }

      if (response.request_id) {   // delivered, but my turn is longer than the server's 60 s wait: the answer comes via history
        setLastChatErr("I have your message. I'm still busy; my answer will show up in the chat.");
        return;
      }

      // 2) Empty / missing reply — sync from canonical history (Gradio path may have updated it)
      pushEvent("Chat: empty reply field — refreshing /api/v1/chat/history");
      const msgs = await pollChatHistory();

      let recovered = false;
      if (msgs && msgs.length > 0) {
        let userIdx = -1;
        for (let i = msgs.length - 1; i >= 0; i--) {
          const m = msgs[i];
          if (m.role === "user" && String(m.content ?? "").trim() === t) {
            userIdx = i;
            break;
          }
        }
        const next = userIdx >= 0 ? msgs[userIdx + 1] : undefined;
        if (next?.role === "assistant" && String(next.content ?? "").trim()) {
          recovered = true;
        }
      }

      if (!recovered) {
        const errMsg =
          "No reply from Iris: the \"reply\" field was empty and chat history did not show an assistant message after your text.";
        setLastChatErr(errMsg);
        setChatHist((prev) => [
          ...prev,
          {
            role: "system",
            content:
              "No reply received (empty \"reply\" from server and nothing in history yet). Open the Debug tab or try again.",
          },
          {
            role: "system",
            content: `Raw /api/v1/chat response:\n${JSON.stringify(response, null, 2)}`,
          },
        ]);
        pushEvent("Chat: no reply after POST and history poll");
      } else {
        setLastChatErr("");
        pushEvent("Chat: recovered assistant turn from history");
      }

      void refreshSnapshotOnly();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setChatInput(t);   // it never reached me: give the words back instead of losing them
      pushEvent(`Chat send error: ${msg}`);
      if (msg.includes("404")) {
        setLastChatErr("Chat endpoint not yet wired. Expected path: /api/v1/chat");
      } else {
        setLastChatErr(`Not sent, try again (${msg})`);
      }
    } finally {
      setChatBusy(false);
      setChatThinking(false);
    }
  };

  const sendChat = () => sendChatText(chatInput);

  const applyModelOverride = async () => {
    setRouteMsg("");
    try {
      const r = await postJson<Record<string, unknown>>("/api/v1/routing/override", {
        model: overrideModel.trim() || null,
        cognitive_mode: overrideMode.trim() || null,
      });
      setRouteMsg(`Override applied: ${JSON.stringify(r)}`);
      pushEvent(`Model routing override applied (${JSON.stringify(r)})`);
      setOverrideModel("");
      setOverrideMode("");
      await poll();
    } catch (e) {
      const m = e instanceof Error ? e.message : String(e);
      pushEvent(`Model override failed: ${m}`);
      setRouteMsg(m);
    }
  };

  // Inner thoughts live IN the chat now (Zeke 10-07: "your inner thoughts can get moved to a place in
  // the chat") — merged by timestamp as role "thought", instead of floating on the main page.
  const [thoughtMsgs, setThoughtMsgs] = useState<ChatMessage[]>([]);
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const r = await getJson<{ ok?: boolean; thoughts?: { ts: number; thought: string; trigger?: string }[] }>(
          "/api/v1/inner_monologue/recent?limit=40");
        if (alive && Array.isArray(r.thoughts)) {
          setThoughtMsgs(r.thoughts.map((t) => ({ role: "thought", content: t.thought, source: "thought", ts: Number(t.ts) })));
        }
      } catch { /* optional */ }
    };
    void load();
    const iv = setInterval(() => void load(), 30000);
    return () => { alive = false; clearInterval(iv); };
  }, []);
  const displayMessages = useMemo(() => {
    const hist = chatHist.slice(-200).filter((m) => chatText(m) || !m.content);      // a host notice alone is not a message
    if (!thoughtMsgs.length) return hist;
    const tsOf = (m: ChatMessage) => Number(m.ts ?? 0);
    const oldest = hist.length ? Math.min(...hist.map(tsOf).filter((t) => t > 0)) : 0;
    const th = thoughtMsgs.filter((t) => tsOf(t) >= oldest);
    return [...hist, ...th].sort((a, b) => tsOf(a) - tsOf(b));
  }, [chatHist, thoughtMsgs]);
  const statusBoard = useStatusBoard();
  // My eye lives in its OWN layer (Zeke 10-07: "your eye is getting cut off at the top … needs to be in
  // its own layer that never gets cut off as well as center it"). The band takes whatever height is left
  // between the top bar and the composer; the eye is sized to FIT the band (min of its width/height), so
  // it can never be clipped, at any window size. Rounded to 20 px so a 1 px resize doesn't rebuild WebGL.
  const eyeBandRef = useRef<HTMLDivElement | null>(null);
  const [eyeSize, setEyeSize] = useState(360);
  useEffect(() => {
    const el = eyeBandRef.current;
    if (!el) return;
    const fit = () => {
      const r = el.getBoundingClientRect();
      const s = Math.max(160, Math.min(720, Math.floor(Math.min(r.width, r.height) / 20) * 20 - 8));
      setEyeSize((prev) => (prev === s ? prev : s));
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const memThreads = memory?.active_threads;
  const threadList = Array.isArray(memThreads) ? memThreads : [];
  const memoryCount = threadList.length;

  const availModels = models?.available_models;
  const modelTags = Array.isArray(availModels) ? (availModels as string[]) : [];
  const wbMeta = asRecord(wb?.workbench_meta);
  const wbProposals = Array.isArray(wbMeta?.proposals) ? (wbMeta?.proposals as Record<string, unknown>[]) : [];
  // Real ids come from GET /api/v1/workbench/proposals (wbList); workbench_meta.proposals is a legacy shape.
  const selectedProposalId = wbList?.length
    ? strField(wbList[0].proposal_id)
    : wbProposals.length ? String(wbProposals[0].proposal_id ?? "") : "";
  const vision = asRecord(snap?.vision);
  const perception = asRecord(vision?.perception);
  // Live person info — prefer the snap.current_person block populated by
  // runtime_presence (InsightFace cache → fallback face_recognition). Falls
  // back to the legacy perception fields only if current_person is empty.
  const currentPersonBlock = asRecord(snap?.current_person);
  const currentPersonName = String(currentPersonBlock?.display_name ?? "").trim();
  const currentPersonConf = Number(currentPersonBlock?.confidence ?? 0);
  const currentPersonIsZeke = Boolean(currentPersonBlock?.is_zeke);
  const currentPersonTimeAtMachineRaw = Number(currentPersonBlock?.time_at_machine ?? 0);
  const personIdentity = currentPersonName ||
    String(perception?.resolved_face_identity ?? "").trim() ||
    String(perception?.stable_face_identity ?? "").trim() ||
    String(perception?.recognized_text ?? "").trim() ||
    "Unknown";
  const personConfidenceRaw = currentPersonName
    ? currentPersonConf
    : Number(perception?.interpretation_confidence ?? 0);
  const personConfidencePct = Number.isFinite(personConfidenceRaw)
    ? Math.max(0, Math.min(100, Math.round(personConfidenceRaw * 100)))
    : 0;
  const personConfidencePctOneDp = Number.isFinite(personConfidenceRaw)
    ? (Math.max(0, Math.min(1, personConfidenceRaw)) * 100).toFixed(1)
    : "0.0";
  const personTimeAtMachineLabel = (() => {
    const s = Math.max(0, Math.round(currentPersonTimeAtMachineRaw));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return m > 0 ? `${m}m ${r}s at machine` : `${r}s at machine`;
  })();
  // Scene = newest keyframe caption (/api/v1/app/scene). The snapshot's scene_compact_summary is the
  // retired LLaVA path and stays empty; it's only a fallback if it ever carries text again.
  const rawSceneSummary = (sceneInfo?.text || String(perception?.scene_compact_summary ?? "")).trim();
  const sceneAge = sceneInfo?.text ? fmtAgo(sceneInfo.ts) : "";
  const sceneSummary = rawSceneSummary
    ? `${rawSceneSummary}${sceneAge ? ` (${sceneAge})` : ""}`
    : sceneInfo
      ? "No scene caption yet."
      : "Loading…";
  const sceneIsObserving = !rawSceneSummary;
  // Mood line — read from snap.mood.mood_label (always fresh on snapshot).
  const moodLabelLive = String(mood?.mood_label ?? "").trim();
  const moodLine = moodLabelLive ||
    String(perception?.face_status ?? "").trim() ||
    String(ribbon?.nuance_tone ?? "").trim() ||
    "Neutral / steady";

  // Inner thought — fades through the chat with cross-fade animation.
  const innerLifeBlock = asRecord(snap?.inner_life);
  const currentInnerThought = String(innerLifeBlock?.current_thought ?? "").trim();
  // Emotion + blended colour come from the shared derivation (orbDerive.ts) so the widget mirrors exactly.
  const connOffline = !connOnline && online; // backend up but no internet
  const { primaryEmotion, orbVisual, secondaryEmotions, effectiveOrbColor } =
    deriveOrbEmotion(snap, { backendShutdown: backendShutdownDetected, connOffline });
  const secondaryWord = Number(secondaryEmotions[0]?.intensity ?? 0) >= 0.075
    ? String(secondaryEmotions[0]?.emotion ?? "").toLowerCase() : "";
  const styleGlow = Number(style?.orb_glow_intensity ?? 0.8);
  const orbMidColor = shadeHex(effectiveOrbColor, 1.08);
  const orbDarkColor = shadeHex(effectiveOrbColor, 0.52);
  const orbDeepColor = shadeHex(effectiveOrbColor, 0.32);
  const primaryIntensity = Number(mood?.primary_intensity ?? 0);
  const lastAssistantMessage = [...chatHist]
    .reverse()
    .find((m) => String(m.role ?? "") === "assistant")?.content ?? "";
  // Combine the slow-snapshot tts.tts_speaking with the fast 100ms live poll
  // so the orb reacts immediately when Kokoro starts/stops audio.
  const ttsSpeaking = Boolean(tts?.tts_speaking) || liveTtsSpeaking;
  const ttsAmplitude = Math.max(Number(tts?.amplitude ?? 0), liveTtsAmp);
  // Energy from raw_mood drives orb breathing rate.
  const moodEnergy = Math.max(0, Math.min(1, Number(asRecord(mood?.raw_mood)?.energy ?? 0.5)));
  // Phase 74: voice_loop state drives orb when active
  const voiceLoopState = String((snap as Record<string, unknown>)?.voice_loop
    ? ((snap as Record<string, unknown>).voice_loop as Record<string, unknown>)?.state ?? "passive"
    : "passive");
  const voiceLoopActive = Boolean((snap as Record<string, unknown>)?.voice_loop
    ? ((snap as Record<string, unknown>).voice_loop as Record<string, unknown>)?.active
    : false);
  // Backend run_ava thinking flag — overrides everything except offline
  const avaThinking = Boolean((snap as Record<string, unknown> | null)?.thinking);
  // Component 10 of conversational naturalness: thinking_tier from snapshot
  // drives a stronger thinking-state signal when Iris's coordinator decides
  // the turn is taking long enough to need a metacognitive cue (Tier 3+).
  // See brain/thinking_tier.py and docs/CONVERSATIONAL_DESIGN.md.
  const thinkingTier = Number((snap as Record<string, unknown> | null)?.thinking_tier ?? 0);
  const tierForcesThinking = thinkingTier >= 3;
  // Sleep visuals + the state ladder are shared with the widget (orbDerive.ts).
  const { sleepProgress, sleepRemainingSeconds, wakeProgress } = deriveOrbSleep(snap);
  const orbPulseMode = deriveOrbState(snap, {
    online, fallbackPulse: orbVisual.pulse, backendShutdown: backendShutdownDetected,
    ttsSpeaking, chatThinking, sttListening,
    deepMode: String(models?.cognitive_mode ?? "").includes("deep"),
  });
  // Frame budget for the body + guide canvases (renderGate): full rate in conversation / after a mood change.
  useRenderActivity(String(orbPulseMode), String(primaryEmotion));
  // Live speech text (above the orb) and inner-state line (below the orb).
  // Speech text streams word-by-word from /api/v1/snapshot speech.* fields
  // when Kokoro is playing; falls back to the last assistant message if TTS
  // is disabled/muted but Iris has produced a reply.
  const speechBlock = (snap as Record<string, unknown> | null)?.speech as
    Record<string, unknown> | undefined;
  const speechSpeaking = Boolean(speechBlock?.speaking);
  const speechSpokenSoFar = String(speechBlock?.spoken_so_far ?? "");
  const speechFullReply = String(speechBlock?.full_reply ?? "");
  const ttsEnabled = Boolean(tts?.enabled);
  const speakingTextForUI = backendShutdownDetected
    ? "Iris has shut down."
    : speechSpeaking
      ? speechSpokenSoFar
      : speechFullReply
        ? speechFullReply
        : !ttsEnabled && lastAssistantMessage
          ? String(lastAssistantMessage)
          : "";
  const innerStateLine = backendShutdownDetected
    ? ""
    : String((snap as Record<string, unknown> | null)?.inner_state_line ?? "");
  const uptimeMs = Math.max(0, Date.now() - appStartedAtRef.current);
  const uptimeLabel = `${Math.floor(uptimeMs / 3600000)}h ${Math.floor((uptimeMs % 3600000) / 60000)}m`;

  const updatedLabel = lastUpdated ? new Date(lastUpdated).toLocaleString() : "—";
  // frameUrl reaches /api/v1/vision/latest_frame for the few places we still
  // need a fresh HTTP-driven frame (e.g. brain visualizations that want a
  // specific moment, or the camera tab's "expanded" view fallback). For
  // everywhere ELSE that displays the live camera, prefer `liveFrameSrc`
  // (the shared state set by the single 5fps poll at line 885+). This
  // matches the orb pattern: one source, mirrored to all tabs. Multiple
  // <img src={frameUrl}> references fire independent HTTP fetches per tab
  // even though Iris only captures the camera once on the backend — wasteful
  // bandwidth + browser load. Vault: see 2026-05 work order Phase A2.
  const frameUrl = withToken(`${API_BASE}/api/v1/vision/latest_frame?t=${cameraTick}`);
  // Prefer shared state for camera display. Falls back to frameUrl only when
  // shared state hasn't loaded yet (cold start or paused stream).
  const sharedCameraSrc = liveFrameSrc || frameUrl;
  useEffect(() => {
    if (tab !== "brain") return;
    if (brainLoading) return;
    if (brainGraph.nodes.length > 0) return;
    const retry = window.setTimeout(() => {
      void pollBrainGraph("empty-retry");
    }, 1200);
    return () => window.clearTimeout(retry);
  }, [tab, brainGraph.nodes.length, pollBrainGraph, brainLoading]);

  const toggleTts = async () => {
    try {
      const res = await postJson<Record<string, unknown>>("/api/v1/tts/toggle", {});
      pushEvent(`TTS toggle -> enabled=${String(res.enabled ?? false)} engine=${String(res.engine ?? "none")}`);
      await poll();
    } catch (e) {
      pushEvent(`TTS toggle failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const runShutdown = async () => {
    setShutdownConfirmOpen(false);
    setShutdownInProgress(true);
    setShutdownError("");
    setShutdownGoodbye("");
    setShutdownWindowCloseHint(false);
    try {
      const res = await postJson<Record<string, unknown>>("/api/v1/shutdown", {});
      const goodbye = String(res.goodbye ?? "Goodnight, Zeke.");
      setShutdownGoodbye(goodbye);
      pushEvent(`Shutdown endpoint returned note_saved=${String(res.note_saved ?? false)}`);
      window.setTimeout(async () => {
        setShutdownDone(true);
        setBackendShutdownDetected(true);
        try {
          const { getCurrentWindow } = await import("@tauri-apps/api/window");
          await getCurrentWindow().close();
        } catch {
          setShutdownWindowCloseHint(true);
          try {
            window.close();
          } catch {
            // Browser fallback.
          }
        }
      }, 3000);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setShutdownError(msg);
      setShutdownInProgress(false);
      pushEvent(`Shutdown failed: ${msg}`);
    }
  };

  const workbenchAction = async (action: "approve" | "reject", proposalId?: string) => {
    setWbActionMsg("");
    try {
      const path = action === "approve" ? "/api/v1/workbench/approve" : "/api/v1/workbench/reject";
      const payload = { proposal_id: proposalId || selectedProposalId || null };
      pushEvent(`Workbench: ${action} proposal ${payload.proposal_id ?? "(none)"}`);
      const res = await postJson<Record<string, unknown>>(path, payload);
      setWbActionMsg(String(res.message ?? `${action} request sent`));
      await poll();
    } catch (e) {
      const m = e instanceof Error ? e.message : String(e);
      pushEvent(`Workbench ${action} error: ${m}`);
      setWbActionMsg(m);
    }
  };

  const fetchDebugExport = async () => {
    setDebugExportBusy(true);
    try {
      const text = await getText("/api/v1/debug/export");
      setDebugExportText(text);
      pushEvent("Fetched GET /api/v1/debug/export");
    } catch (e) {
      const m = e instanceof Error ? e.message : String(e);
      setDebugExportText(`(error) ${m}`);
      pushEvent(`Debug export failed: ${m}`);
    } finally {
      setDebugExportBusy(false);
    }
  };

  const copyToClipboard = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      pushEvent(`Copied ${label} to clipboard`);
    } catch (e) {
      pushEvent(`Clipboard error (${label}): ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const prereqChecks = finetunePrereq.checks ?? {};
  const canStartFinetune = Boolean(finetunePrereq.ready);

  return (
    <div
      className="app operator-app presence-root"
      style={
        {
          "--orb-color": effectiveOrbColor,
          "--orb-rgb": hexToRgbTriplet(effectiveOrbColor),
          "--orb-mid": orbMidColor,
          "--orb-dark": orbDarkColor,
          "--orb-deep": orbDeepColor,
          "--orb-glow": String(styleGlow),
        } as any
      }
    >
      <header className="op-header iris-top">
        <div className="op-brand">
          <span className="op-title">Iris</span>
          <span className={`op-status-dot ${online ? "on" : "off"}`} aria-hidden="true" />
          <span className="op-status-text">
            {!online
              ? (connecting ? "connecting…" : "offline")
              : `here${STATE_WORDS[String(orbPulseMode)] ? ` · ${STATE_WORDS[String(orbPulseMode)]}` : ""}`}
          </span>
        </div>
        <div className="iris-top-actions">
          <button type="button" data-iris="mic" className={`iris-ib ${inputMuted ? "off" : ""}`} onClick={() => void toggleInputMute()}
            title={inputMuted ? "Mic is off — I can't hear you. Click to turn it on." : "Mic is on — click to mute"}
            aria-label={inputMuted ? "Turn the mic on" : "Mute the mic"}>
            <Ico d={inputMuted ? ICON.micOff : ICON.mic} />
          </button>
          {sounds && (
            <button type="button" data-iris="sounds" className={`iris-ib word ${sounds.on && !inputMuted ? "lit" : ""}`} onClick={() => void toggleSounds()}
              role="switch" aria-checked={sounds.on} aria-label="Hear sounds" title={soundsHint(sounds.on, inputMuted)} disabled={!online}>
              {sounds.on ? <EarIcon size={18} /> : <EarSlashIcon size={18} />}Hear sounds: {soundsState(sounds.on, inputMuted)}
            </button>
          )}
          <button type="button" data-iris="voice" className={`iris-ib ${Boolean(tts?.enabled) ? "" : "off"}`} onClick={() => void toggleTts()}
            disabled={shutdownInProgress}
            title={`My voice is ${Boolean(tts?.enabled) ? "on" : "off"} (${String(tts?.engine ?? "none")})`}
            aria-label={Boolean(tts?.enabled) ? "Turn my voice off" : "Turn my voice on"}>
            <Ico d={Boolean(tts?.enabled) ? ICON.speaker : ICON.speakerOff} />
          </button>
          <button type="button" data-iris="panel" className="iris-ib" onClick={() => setOperatorOpen(true)} title="Panel" aria-label="Open the panel">
            <Ico d={ICON.menu} />
          </button>
          <button type="button" data-iris="power" className="iris-ib power" onClick={() => setShutdownConfirmOpen(true)}
            disabled={shutdownInProgress} title="Shut me down" aria-label="Shut down">
            <Ico d={ICON.power} />
          </button>
        </div>
      </header>
      <StatusTopBar sb={statusBoard} mood={primaryEmotion} moodSub={secondaryWord || undefined} moodColor={effectiveOrbColor} />

      {!online && (
        <div className="op-banner">
          {connecting ? (
            "Connecting to Iris..."
          ) : backendShutdownDetected ? (
            "Iris has shut down."
          ) : (
            <>
              I'm not answering on :5876 — the runtime may be down or restarting.{" "}
              {pollErr ? `(${pollErr})` : ""}
            </>
          )}
        </div>
      )}

      <section
        className="presence-stage"
        style={{ position: "relative" }}
        onMouseDown={(ev) => {
          // Middle mouse button (button === 1) → snap orb back to center.
          // No preventDefault — we don't want to suppress autoscroll cursor or
          // any other browser default behavior elsewhere.
          if (ev.button === 1) {
            setOrbRecenterCounter((n) => n + 1);
            setOrbRecenterPulse(true);
            window.setTimeout(() => setOrbRecenterPulse(false), 320);
          }
        }}
      >
        {dropHover && (
          <div style={{
            position: "absolute", inset: 0, zIndex: 100, background: "rgba(0,212,212,0.12)",
            border: "2px dashed #00d4d4", display: "flex", alignItems: "center",
            justifyContent: "center", pointerEvents: "none", borderRadius: "8px",
          }}>
            <span style={{ color: "#00d4d4", fontSize: "1.2rem", fontWeight: 600 }}>Drop file for Iris</span>
          </div>
        )}
        {dropProcessing && (
          <div style={{
            position: "absolute", inset: 0, zIndex: 100, background: "rgba(0,0,0,0.5)",
            display: "flex", alignItems: "center", justifyContent: "center",
          }}>
            <span style={{ color: "#00d4d4" }}>Processing…</span>
          </div>
        )}
        <div className="eye-band" ref={eyeBandRef}>
          <div data-iris="eye" className={`orb-canvas-shell eye-shell${orbRecenterPulse ? " recenter-pulse" : ""}`} style={{ width: eyeSize, height: eyeSize, visibility: guideFloating ? "hidden" : undefined }}>
            <OrbCanvas
              emotion={primaryEmotion}
              emotionColor={effectiveOrbColor}
              state={shutdownInProgress ? "offline" : (orbPulseMode as any)}
              size={eyeSize}
              portsKey="home"
              gaze={orbPulseMode === "thinking" && lookupPending(snap as Record<string, unknown> | null) ? LOOKUP_GAZE : homeGaze}
              amplitude={ttsAmplitude}
              energy={moodEnergy}
              recenterTrigger={orbRecenterCounter}
              cubeMorphEnabled={PRESENCE_V2_CUBE_MORPH_ENABLED}
              sleepProgress={sleepProgress}
              sleepRemainingSeconds={sleepRemainingSeconds}
              wakeProgress={wakeProgress}
            />
            {/* Offline overlay text */}
            {connOffline && (
              <div style={{
                position: "absolute", bottom: 12, left: "50%", transform: "translateX(-50%)",
                color: "rgba(156,163,175,0.5)", fontSize: "0.6rem", fontFamily: "monospace",
                letterSpacing: "0.15em", pointerEvents: "none", userSelect: "none",
              }}>LOCAL</div>
            )}
          </div>
        </div>
        {PRESENCE_V2_ENABLED && (
          // No `key=` — React reuses this DOM node across content changes (one-shot fade-in on empty→live).
          <div className={`presence-speaking-text ${speakingTextForUI ? "live" : "empty"}`}>
            {speakingTextForUI}
          </div>
        )}
        <div className="iris-activity" style={{ color: effectiveOrbColor }}>
          {avaThinking
            ? "thinking…"
            : dbPendingInsight
              ? "I have something to share"
              : dbBusy && dbCurrentTask
                ? `thinking about ${dbCurrentTask}`
                : dbLiveThinking
                  ? "processing…"
                  : ""}
        </div>
        {/* Inner thoughts moved into the Chat tab (Zeke 10-07) — the middle of the page is my eye. */}
        {lastChatErr ? <p className="op-error">{lastChatErr}</p> : null}
        <div className="presence-input-row iris-composer" data-iris="composer">
          <input
            type="text"
            value={chatInput}
            onChange={(e) => setChatInput(e.target.value)}
            placeholder="Talk to me…"
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                void sendChat();
              }
            }}
            disabled={chatBusy || shutdownInProgress}
          />
          {inputMuted && (
            <button type="button" className="iris-chip" onClick={() => void toggleInputMute()} title="Turn the mic back on">
              mic off · I can't hear you
            </button>
          )}
          <button type="button" data-iris="send" className="iris-send" aria-label="Send"
            onClick={() => void sendChat()}
            disabled={chatBusy || shutdownInProgress || !chatInput.trim()}>
            <Ico d={ICON.send} />
          </button>
        </div>
        <button className="presence-camera-thumb" data-iris="camera" type="button" onClick={() => setCameraOverlayOpen(true)} aria-label="Expand camera" title={rawSceneSummary || "Expand camera"}>
          {liveFrameSrc ? (
            <img src={liveFrameSrc} alt="camera live thumb" />
          ) : presenceCameraOk ? (
            <img
              src={frameUrl}
              alt="camera thumb"
              onLoad={() => setPresenceCameraOk(true)}
              onError={() => setPresenceCameraOk(false)}
            />
          ) : (
            <span className="presence-camera-empty">No camera</span>
          )}
          <img
            src={frameUrl}
            alt=""
            aria-hidden="true"
            className="presence-camera-probe"
            onLoad={() => setPresenceCameraOk(true)}
            onError={() => setPresenceCameraOk(false)}
          />
          <span className="presence-camera-scene">what I see</span>
        </button>
      </section>
      <StatusCorner sb={statusBoard} />
      <GuideOverlay
        activeTab={tab}
        operatorOpen={operatorOpen}
        onFloatingChange={setGuideFloating}
        eye={{
          emotion: primaryEmotion, emotionColor: effectiveOrbColor,
          state: shutdownInProgress ? "offline" : (orbPulseMode as any), size: eyeSize,
          amplitude: ttsAmplitude, energy: moodEnergy, cubeMorphEnabled: PRESENCE_V2_CUBE_MORPH_ENABLED,
        }}
      />
      {cameraOverlayOpen && (
        <div className="camera-overlay" data-iris="camera-overlay" onClick={() => setCameraOverlayOpen(false)}>
          {/* Prefer live frame (refreshes every 200ms) — fall back to cached annotated frame */}
          <img src={liveFrameSrc || frameUrl} alt="camera expanded" />
        </div>
      )}

      {/* Phase 79: onboarding overlay */}
      {onboardingActive && (
        <div style={{
          position: "fixed", inset: 0, zIndex: 900,
          background: "rgba(0,0,0,0.85)", display: "flex", alignItems: "center", justifyContent: "center",
        }}>
          <div style={{
            background: "#0d1117", border: "1px solid #1e40af", borderRadius: 16,
            padding: "2rem", maxWidth: 520, width: "90%", boxShadow: "0 0 40px rgba(26,108,245,0.4)",
          }}>
            <div style={{ marginBottom: "1rem" }}>
              <div style={{ fontSize: "0.75rem", color: "#4a90d9", marginBottom: 6 }}>
                ONBOARDING — Stage {onboardingStageIndex + 1} / {onboardingStageCount}
              </div>
              <div style={{
                height: 4, background: "#1e293b", borderRadius: 2, overflow: "hidden", marginBottom: "1rem",
              }}>
                <div style={{
                  height: "100%", borderRadius: 2, background: "#1a6cf5",
                  width: `${Math.round(((onboardingStageIndex) / Math.max(1, onboardingStageCount - 1)) * 100)}%`,
                  transition: "width 0.4s ease",
                }} />
              </div>
              <div style={{ color: "#e2e8f0", fontSize: "0.95rem", lineHeight: 1.6, marginBottom: "1.25rem" }}>
                {onboardingReply || "Starting onboarding…"}
              </div>
              {PHOTO_STAGES_UI.includes(onboardingStage || "") && (
                <div style={{ marginBottom: "0.75rem" }}>
                  {/* Onboarding photo stage uses the same shared camera
                      stream as the rest of the UI (no separate fetch). */}
                  <img src={sharedCameraSrc}
                    alt="camera" style={{ width: "100%", borderRadius: 8, border: "1px solid #1e40af" }}
                    onError={() => {}} />
                </div>
              )}
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                type="text"
                value={onboardingInput}
                onChange={(e) => setOnboardingInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !onboardingBusy) {
                    const inp = onboardingInput;
                    setOnboardingInput("");
                    setOnboardingBusy(true);
                    postJson("/api/v1/onboarding/step", { input: inp })
                      .then((d) => {
                        const r = d as Record<string, unknown>;
                        if (typeof r.reply === "string") setOnboardingReply(r.reply);
                        if (r.done) { setOnboardingActive(false); setOnboardingReply(""); }
                      })
                      .catch(() => {})
                      .finally(() => setOnboardingBusy(false));
                  }
                }}
                placeholder="Type your response…"
                disabled={onboardingBusy}
                style={{
                  flex: 1, background: "#1e293b", border: "1px solid #2d3748",
                  borderRadius: 8, padding: "0.6rem 0.9rem", color: "#e2e8f0", fontSize: "0.9rem",
                }}
                autoFocus
              />
              <button
                type="button"
                disabled={onboardingBusy}
                onClick={() => {
                  const inp = onboardingInput;
                  setOnboardingInput("");
                  setOnboardingBusy(true);
                  postJson("/api/v1/onboarding/step", { input: inp })
                    .then((d) => {
                      const r = d as Record<string, unknown>;
                      if (typeof r.reply === "string") setOnboardingReply(r.reply);
                      if (r.done) { setOnboardingActive(false); setOnboardingReply(""); }
                    })
                    .catch(() => {})
                    .finally(() => setOnboardingBusy(false));
                }}
                style={{
                  background: "#1a6cf5", border: "none", borderRadius: 8,
                  padding: "0.6rem 1.2rem", color: "#fff", cursor: "pointer", fontSize: "0.9rem",
                }}
              >
                {onboardingBusy ? "…" : "Send"}
              </button>
            </div>
          </div>
        </div>
      )}

      <div className={`operator-backdrop ${operatorOpen ? "open" : ""}`} onClick={() => setOperatorOpen(false)} />
      <div className={`op-body operator-drawer ${operatorOpen ? "open" : ""} ${shutdownInProgress ? "shutdown-locked" : ""}`}>
        <button className="operator-close" data-iris="panel-close" type="button" onClick={() => setOperatorOpen(false)}>
          ×
        </button>
        <nav className="op-nav" aria-label="Primary">
          {[...NAV_GROUPS, { title: "Other", ids: TABS.map((t) => t.id).filter((id) => !NAV_GROUPS.some((g) => g.ids.includes(id))) }]
            .map((g) => {
              const items = TABS.filter((t) => g.ids.includes(t.id));
              if (!items.length) return null;
              return (
                <div key={g.title} className="iris-nav-group">
                  <div className="iris-nav-h">{g.title}</div>
                  {items.map((t) => (
                    <button key={t.id} type="button" data-iris={`tab:${t.id}`} className={tab === t.id ? "active" : ""} onClick={() => setTab(t.id)}>
                      {t.label}
                    </button>
                  ))}
                </div>
              );
            })}
          {customTabs.length > 0 && (
            <div className="iris-nav-group">
              <div className="iris-nav-h">Extras</div>
              {customTabs.map((ct) => (
                <button key={`custom_${ct.id}`} type="button" data-iris={`tab:${ct.id}`} className={tab === ct.id ? "active" : ""}
                  onClick={() => setTab(ct.id)} title={`Custom tab: ${ct.content_type}`}>
                  {ct.name}
                </button>
              ))}
            </div>
          )}
        </nav>

        <main className="op-main">
          {/* Diagnostics moved off the main screen (redesign 2026-10-06) — always visible in the panel. */}
          <div className="iris-diag">
            <span>Brain <b>{String(models?.selected_model ?? "—")}</b></span>
            <span>Heartbeat <b>{String(hb?.heartbeat_mode ?? "—")}</b></span>
            <span>Issue <b>{String(hb?.runtime_active_issue_summary ?? "none")}</b></span>
            <span>Connection <b>{!online ? "offline" : connOnline ? (connCloudAvailable ? "cloud" : "local only") : "local only"}{connOnline && connQuality === "online_slow" ? " (slow)" : ""}</b></span>
            <span>Neural activity <b>{Number(snapshotBrainGraph?.total_nodes ?? brainGraph.nodes.length)}</b></span>
            <span>Uptime <b>{uptimeLabel}</b></span>
            <span>Updated <b>{updatedLabel}</b></span>
          </div>
          {tab === "chat" && (
            <div className="op-pane op-pane-chat">
              <div className="chat-two-panel">
                <aside className="chat-camera-panel">
                  <h2 className="op-h1">Camera</h2>
                  <div className="camera-frame-shell">
                    {cameraFrameOk ? null : (
                      <div className="camera-placeholder">No camera feed</div>
                    )}
                    <img
                      className="camera-frame"
                      src={sharedCameraSrc}
                      alt="Iris camera feed"
                      onLoad={() => setCameraFrameOk(true)}
                      onError={() => setCameraFrameOk(false)}
                      style={{ display: cameraFrameOk ? "block" : "none" }}
                    />
                  </div>
                  <div className="chat-orb-wrap">
                    <div className="chat-orb">
                      <OrbCanvas
                        emotion={primaryEmotion}
                        emotionColor={effectiveOrbColor}
                        state={shutdownInProgress ? "offline" : (orbPulseMode as any)}
                        size={120}
                        amplitude={ttsAmplitude}
                        energy={moodEnergy}
                        sleepProgress={sleepProgress}
                        sleepRemainingSeconds={sleepRemainingSeconds}
                        wakeProgress={wakeProgress}
                      />
                    </div>
                    <div className="chat-orb-label">
                      {primaryEmotion}
                      {secondaryEmotions.length > 0 && (
                        <span style={{ opacity: 0.6, fontSize: "0.85em" }}>
                          {" + "}
                          {secondaryEmotions
                            .map((e) => String(e.emotion ?? ""))
                            .filter(Boolean)
                            .join(", ")}
                        </span>
                      )}
                    </div>
                  </div>
                  <Section title="Awareness">
                    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span className="op-muted" style={{ minWidth: 96 }}>Seen person</span>
                        <span style={{ color: "#dbe6f5" }}>{personIdentity}</span>
                        {currentPersonIsZeke && (
                          <span style={{
                            padding: "1px 8px", borderRadius: 999,
                            background: "rgba(56, 161, 105, 0.18)",
                            color: "#38d390", fontSize: 11, fontWeight: 600,
                            letterSpacing: "0.05em",
                          }}>ZEKE</span>
                        )}
                      </div>
                      <div style={{ display: "flex", gap: 8 }}>
                        <span className="op-muted" style={{ minWidth: 96 }}>Confidence</span>
                        <span style={{ color: "#dbe6f5" }}>{personConfidencePctOneDp}%</span>
                      </div>
                      {currentPersonName && (
                        <div style={{ display: "flex", gap: 8 }}>
                          <span className="op-muted" style={{ minWidth: 96 }}>Time</span>
                          <span style={{ color: "#a3b1c0" }}>{personTimeAtMachineLabel}</span>
                        </div>
                      )}
                      <div style={{ display: "flex", gap: 8 }}>
                        <span className="op-muted" style={{ minWidth: 96 }}>Scene</span>
                        <span style={{ color: sceneIsObserving ? "#7a8aa3" : "#dbe6f5", fontStyle: sceneIsObserving ? "italic" : "normal" }}>
                          {sceneSummary}
                        </span>
                      </div>
                      <div style={{ display: "flex", gap: 8 }}>
                        <span className="op-muted" style={{ minWidth: 96 }}>Emotion</span>
                        <span style={{ color: "#dbe6f5" }}>{moodLine}</span>
                      </div>
                    </div>
                  </Section>
                </aside>
                <section className="chat-main-panel">
                  <h1 className="op-h1">Chat</h1>
                  <p className="op-lead">
                    Uses <code>POST /api/v1/chat</code> and <code>GET /api/v1/chat/history</code>.
                  </p>
                  <div className="chat-scroll chat-scroll-full" ref={chatScrollRef}>
                    {displayMessages.length === 0 && (
                      <p className="op-muted">No messages yet. Send text below — history syncs from the canonical log.</p>
                    )}
                    {displayMessages.map((m, i) => {
                      const rk =
                        m.role === "assistant"
                          ? "assistant"
                          : m.role === "system"
                            ? "system"
                            : m.role === "thought"
                              ? "thought"
                              : "user";
                      // Prefer the `source` tag (zeke / claude_code /
                      // ava_response / ava_initiative / unknown_user) over
                      // the bare `role` so the chat log surfaces who
                      // actually spoke. Source-attribution tagging lands at
                      // brain/avaagent.py:_resolve_chat_source.
                      const sourceLabel = (() => {
                        const s = (m.source ?? "").toString();
                        if (s === "zeke") return "zeke";
                        if (s === "claude_code") return "claude code";
                        if (s === "ava_response") return "ava";
                        if (s === "ava_initiative") return "ava (initiated)";
                        if (s === "unknown_user") return "unknown user";
                        if (s === "thought") return "💭 my thought";
                        if (s) return s;  // passthrough for third-party profiles
                        return m.role ?? "?";
                      })();
                      return (
                        <div key={i} className={`chat-bubble chat-${rk}`}>
                          <span className="chat-role">{sourceLabel}</span>
                          <div className="chat-text">{chatText(m)}</div>
                        </div>
                      );
                    })}
                    {chatThinking && (
                      <div className="typing-line">
                        <span className="typing-dot" />
                        <span className="typing-dot" />
                        <span className="typing-dot" />
                        <span className="typing-text">Iris is thinking...</span>
                      </div>
                    )}
                    {/* Inner thoughts are chat entries now (role "thought"), merged above by timestamp. */}
                  </div>
                  <div className="chat-compose chat-compose-stick">
                    <textarea
                      rows={3}
                      value={chatInput}
                      onChange={(e) => setChatInput(e.target.value)}
                      placeholder="Message Iris…"
                      disabled={chatBusy}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.shiftKey) {
                          e.preventDefault();
                          void sendChat();
                        }
                      }}
                    />
                    <div className="chat-actions">
                      <button type="button" className="btn primary" disabled={chatBusy || !online} onClick={() => void sendChat()}>
                        {chatBusy ? "Sending…" : "Send"}
                      </button>
                      <button type="button" className="btn ghost" disabled title="Voice capture not wired in operator API yet">
                        Voice — coming soon
                      </button>
                    </div>
                  </div>
                  {lastChatErr ? <p className="op-error">{lastChatErr}</p> : null}
                </section>
              </div>
            </div>
          )}

          {tab === "brain" && (
            <BrainPanel graph={brainGraph} active={brainActive.active_nodes} tools={brainTools} syncing={brainLoading}
              error={brainGraphError} snapshotGraph={snapshotBrainGraph} />
          )}

          {tab === "status" && (
            <div className="op-pane">
              <h1 className="op-h1">Status</h1>
              <p className="op-lead">Polled every 5s via <code>GET /api/v1/snapshot</code> (no separate <code>/status</code> route).</p>
              {!online ? (
                <p className="op-banner-inline">Offline — snapshot unavailable.</p>
              ) : (
                <>
                  <Section title="Runtime">
                    <Kv
                      items={[
                        // heartbeat_mode / runtime_ready_state / runtime_active_issue_summary are Ava-era
                        // fields the Iris snapshot doesn't serve — shown only if they ever come back.
                        ...(strField(hb?.heartbeat_mode) ? [{ label: "Heartbeat mode", value: hb?.heartbeat_mode }] : []),
                        {
                          label: "Tick loop",
                          value: typeof hb?.tick_loop_alive === "boolean" ? (hb.tick_loop_alive ? "alive" : "not running") : undefined,
                        },
                        { label: "Last tick", value: fmtAgo(hb?.last_tick_ts) || "never" },
                        { label: "Brain / model", value: models?.selected_model },
                        { label: "Cognitive mode", value: models?.cognitive_mode },
                        ...(strField(hb?.runtime_ready_state) ? [{ label: "Runtime readiness", value: hb?.runtime_ready_state }] : []),
                        ...(strField(hb?.runtime_active_issue_summary) ? [{ label: "Active issue", value: hb?.runtime_active_issue_summary }] : []),
                        { label: "Camera / vision", value: ribbon?.vision_status },
                        { label: "Snapshot", value: fmtAgo(snap?.ts) || undefined },
                      ]}
                    />
                  </Section>
                  <Section title="Vision / Gaze / Expression">
                    {liveFrameSrc ? (
                      <div style={{ marginBottom: "0.75rem" }}>
                        <img
                          src={liveFrameSrc}
                          alt="Live camera feed"
                          style={{
                            width: 320, height: 240, objectFit: "cover",
                            borderRadius: 6, border: "1px solid #333",
                            display: "block",
                          }}
                        />
                        <p style={{ fontSize: "0.75rem", color: "#666", marginTop: 4 }}>Live feed ~5fps</p>
                      </div>
                    ) : online ? (
                      <p style={{ fontSize: "0.8rem", color: "#555", marginBottom: "0.75rem" }}>
                        Camera unavailable
                      </p>
                    ) : null}
                    {(() => {
                      const attn = asRecord((snap as Record<string, unknown> | null)?.attention);
                      const visionRec = asRecord(snap?.vision);
                      const curPerson = asRecord(snap?.current_person);
                      const gazeRegion = strField(attn?.gaze_region) || "—";
                      const attnState = strField(attn?.state) || strField(visionRec?.attention_state) || "—";
                      const expr = strField(visionRec?.current_expression) || strField(curPerson?.expression) || "—";
                      return (
                        <>
                          <Kv items={[
                            { label: "Gaze region", value: gazeRegion },
                            { label: "Attention state", value: attnState },
                            { label: "Expression", value: expr },
                            ...(typeof attn?.gaze_calibrated === "boolean"
                              ? [{ label: "Gaze calibrated", value: attn.gaze_calibrated ? "yes" : "no" }]
                              : []),
                            ...(strField(attn?.gaze_target) ? [{ label: "Gaze target", value: strField(attn?.gaze_target) }] : []),
                          ]} />
                          <div style={{ marginTop: "0.75rem", display: "flex", gap: 8, flexWrap: "wrap" }}>
                            <button type="button" className="op-btn" onClick={() => {
                              postJson("/api/v1/camera/calibrate_gaze", {})
                                .then((d) => { const r = d as Record<string, unknown>; alert(r.ok ? "Calibration complete!" : `Failed: ${r.error}`); })
                                .catch(() => {});
                            }}>Calibrate Gaze</button>
                          </div>
                        </>
                      );
                    })()}
                  </Section>
                  <Section title="Onboarding">
                    <p className="op-muted" style={{ marginBottom: "0.75rem" }}>
                      Start a new person onboarding flow. Iris will greet them, take photos, and build a profile.
                    </p>
                    <button
                      type="button"
                      className="op-btn"
                      onClick={() => {
                        postJson("/api/v1/onboarding/start", {})
                          .then((d) => {
                            const r = d as Record<string, unknown>;
                            if (typeof r.reply === "string") setOnboardingReply(r.reply);
                            setOnboardingActive(true);
                            setOnboardingStage("greeting");
                            setOnboardingStageIndex(0);
                          })
                          .catch(() => {});
                      }}
                    >
                      Start Onboarding
                    </button>
                    {Boolean(asRecord(snap?.onboarding)?.active) && (
                      <p style={{ color: "#f5c518", marginTop: "0.5rem", fontSize: "0.85rem" }}>
                        Onboarding active — stage: {String(asRecord(snap?.onboarding)?.stage ?? "")}
                      </p>
                    )}
                  </Section>
                </>
              )}
            </div>
          )}

          {tab === "memory" && (
            <div className="op-pane">
              <h1 className="op-h1">Memory</h1>
              <p className="op-lead">
                From snapshot <code>memory_continuity</code> plus the live <code>/api/v1/memory</code> endpoint (<code>iris_semantic_memory</code>).
              </p>
              {!online ? (
                <p className="op-muted">Not connected.</p>
              ) : (
                <>
                  {strField(memory?.strategic_continuity_summary) || strField(memory?.relationship_carryover) ||
                  memory?.unfinished_thread_present === true ? (
                    <Section title="Summary">
                      <Kv
                        items={[
                          { label: "Strategic continuity", value: memory?.strategic_continuity_summary },
                          { label: "Relationship carryover", value: memory?.relationship_carryover },
                          { label: "Thread-like entries (count)", value: memoryCount },
                          { label: "Unfinished thread?", value: memory?.unfinished_thread_present ? "yes" : "no" },
                        ]}
                      />
                    </Section>
                  ) : (
                    <Section title="Continuity summary">
                      <p className="op-muted">Not tracked yet.</p>
                    </Section>
                  )}
                  {threadList.length > 0 && (
                    <Section title="Active threads (snapshot)">
                      <JsonBlock data={threadList} />
                    </Section>
                  )}

                  <Section title={`Semantic memory — what Iris knows about you (${mem0Entries.length})`}>
                    <p className="op-muted" style={{ marginTop: 0 }}>
                      Long-term semantic memory (<code>iris_semantic_memory</code>). Entries are extracted from
                      conversations by Iris herself (the Stop-hook LLM). Backed by ChromaDB at{" "}
                      <code>memory/chroma/</code>, over the canonical <code>state/iris_memory.jsonl</code> log.
                    </p>
                    <div style={{ display: "flex", gap: 8, marginBottom: 12 }}>
                      <input
                        type="text"
                        value={mem0SearchQuery}
                        onChange={(e) => setMem0SearchQuery(e.target.value)}
                        onKeyDown={(e) => { if (e.key === "Enter") void runMem0Search(); }}
                        placeholder="Search memories…"
                        style={{
                          flex: 1, padding: "6px 10px", background: "#0b0f1a",
                          border: "1px solid #2a3548", color: "#dbe6f5", borderRadius: 4,
                        }}
                      />
                      <button
                        type="button" className="btn"
                        disabled={mem0Searching || !mem0SearchQuery.trim()}
                        onClick={() => void runMem0Search()}
                      >
                        {mem0Searching ? "Searching…" : "Search"}
                      </button>
                      {mem0SearchResults !== null && (
                        <button type="button" className="btn ghost" onClick={() => { setMem0SearchResults(null); setMem0SearchQuery(""); }}>
                          Clear
                        </button>
                      )}
                    </div>
                    {mem0Entries.length === 0 && mem0SearchResults === null ? (
                      <p className="op-muted">No memories yet — Iris hasn't been told (or learned) anything to remember.</p>
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                        {(mem0SearchResults ?? mem0Entries).map((entry, i) => {
                          const id = String(entry.id ?? i);
                          const text = String(entry.memory ?? "");
                          const created = String(entry.created_at ?? "").slice(0, 19).replace("T", " ");
                          const score = typeof entry.score === "number" ? entry.score : null;
                          return (
                            <div key={id} style={{
                              padding: "10px 12px", background: "#0b0f1a",
                              border: "1px solid #1f2a3d", borderRadius: 6,
                              display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12,
                            }}>
                              <div style={{ flex: 1 }}>
                                <div style={{ color: "#dbe6f5" }}>{text}</div>
                                <div style={{ fontSize: 11, color: "#7a8aa3", marginTop: 4 }}>
                                  {created || "—"}
                                  {score !== null && <span style={{ marginLeft: 12 }}>score {score.toFixed(2)}</span>}
                                </div>
                              </div>
                              <button
                                type="button" className="btn ghost"
                                onClick={() => void deleteMem0Entry(id)}
                                title="Delete this memory"
                                style={{ flexShrink: 0 }}
                              >
                                Forget
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </Section>
                </>
              )}
            </div>
          )}

          {tab === "voice" && (
            <div className="op-pane voice-pane">
              <h1 className="op-h1">Voice</h1>
              <Section title="Mood display">
                <div className="voice-mood-card" style={{ borderColor: orbVisual.color }}>
                  <div className="voice-mood-primary" style={{ color: orbVisual.color }}>
                    {primaryEmotion}
                  </div>
                  <div className="voice-mood-secondary">
                    {secondaryEmotions.map((e, idx) => (
                      <div key={idx} className="voice-mood-row">
                        <span>{String(e.emotion ?? "")}</span>
                        <div className="voice-bar">
                          <div style={{ width: `${Math.round(Number(e.intensity ?? 0) * 100)}%` }} />
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </Section>
              <LiveWords />
              <div className="voice-orb-center">
                <OrbCanvas
                  emotion={primaryEmotion}
                  emotionColor={effectiveOrbColor}
                  state={shutdownInProgress ? "offline" : (orbPulseMode as any)}
                  size={220}
                  amplitude={ttsAmplitude}
                  energy={moodEnergy}
                  sleepProgress={sleepProgress}
                  sleepRemainingSeconds={sleepRemainingSeconds}
                  wakeProgress={wakeProgress}
                />
              </div>
              <Section title="Body">
                <p className="op-muted">How I look. The iris is my body; the classic orb is kept one click away.</p>
                <div style={{ display: "flex", gap: 8 }}>
                  <button type="button" className={bodyStyle === "cyborg" ? "btn primary" : "btn ghost"} onClick={() => setBodyStyle("cyborg")}>Cyborg eye</button>
                  <button type="button" className={bodyStyle === "iris" ? "btn primary" : "btn ghost"} onClick={() => setBodyStyle("iris")}>Iris</button>
                  <button type="button" className={bodyStyle === "classic" ? "btn primary" : "btn ghost"} onClick={() => setBodyStyle("classic")}>Classic orb</button>
                </div>
              </Section>
              <Section title="What Iris sees">
                <div className="camera-frame-shell">
                  <img className="camera-frame" src={sharedCameraSrc} alt="Iris camera feed voice tab" />
                </div>
                <p className="op-muted">{sceneSummary}</p>
                <p className="op-muted">
                  Seen person: {personIdentity} ({personConfidencePct}%)
                </p>
              </Section>
              <Section title="Voice loop status">
                {(() => {
                  const vl = asRecord(snap?.voice_loop);
                  const vlState = String(vl?.state ?? "passive").toLowerCase();
                  const vlActive = Boolean(vl?.active);
                  const stateColor: Record<string, string> = {
                    passive: "#6b7280",
                    listening: "#4ade80",
                    thinking: "#3b82f6",
                    speaking: "#a855f7",
                  };
                  const color = stateColor[vlState] ?? "#6b7280";
                  return (
                    <div style={{ display: "flex", alignItems: "center", gap: 12, padding: "0.5rem 0" }}>
                      <span style={{
                        display: "inline-block", width: 14, height: 14, borderRadius: "50%",
                        background: color, boxShadow: `0 0 12px ${color}`,
                      }} />
                      <span style={{ fontFamily: "monospace", fontWeight: 600, fontSize: "1rem", color }}>
                        {vlState.toUpperCase()}
                      </span>
                      <span className="op-muted" style={{ marginLeft: 8 }}>
                        {!vlActive
                          ? "voice loop inactive"
                          : inputMuted
                            ? "loop active — mic muted, not listening"
                            : "loop active — listening (no wake word needed)"}
                      </span>
                    </div>
                  );
                })()}
              </Section>
              <Section title="Listening">
                <p className="op-muted" style={{ marginBottom: "0.5rem" }}>
                  There's no wake word, by design: I'm always listening unless the mic is muted.
                </p>
                <Kv items={[
                  { label: "Mic", value: inputMuted ? "muted" : "live" },
                  { label: "TTS engine", value: strField(tts?.engine) || "none" },
                ]} />
              </Section>
              <Section title="TTS output controls">
                <p className="op-muted" style={{ marginBottom: "0.5rem" }}>
                  Muting my voice and muting the mic are separate: this mutes what I say, not what I hear.
                </p>
                <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
                  <button type="button" className="op-btn" onClick={() => void toggleTts()}>
                    {Boolean(tts?.enabled) ? "Mute Iris's voice" : "Unmute Iris's voice"}
                  </button>
                  <button
                    type="button"
                    className="op-btn"
                    onClick={() => {
                      postJson("/api/v1/tts/speak", { text: "Hello. This is a voice test." })
                        .catch(() => {});
                    }}
                  >
                    Test Voice
                  </button>
                  <span className="op-muted">
                    Voice output is {Boolean(tts?.enabled) ? "ON" : "MUTED"}
                  </span>
                </div>
              </Section>
            </div>
          )}

          {tab === "tools" && <ToolsPanel />}

          {tab === "vector" && <VectorPanel />}
          {tab === "world" && <WorldPanel />}
          {tab === "reminders" && <RemindersPanel />}
          {tab === "pc" && <PcPanel />}

          {tab === "models" && (
            <div className="op-pane">
              <h1 className="op-h1">Models / Brains</h1>
              <p className="op-lead">
                What actually thinks, from <code>GET /api/v1/app/brains</code> and the snapshot.
              </p>

              {(() => {
                const host = asRecord(brainsInfo?.host);
                const little = asRecord(brainsInfo?.little_brain);
                const notes = Array.isArray(brainsInfo?.notes) ? (brainsInfo?.notes as unknown[]).map(strField).filter(Boolean) : [];
                const hostModel = strField(host?.model) || strField(models?.selected_model);
                const parked = little?.parked === true;
                const listening = typeof little?.listening === "boolean" ? little.listening : null;
                return (
                  <>
                    <Section title="Brain">
                      <p style={{ color: "#e2e8f0", fontSize: "0.95rem", margin: "0 0 0.4rem" }}>
                        Brain: <b>{hostModel || "unknown"}</b> (Claude, runs on the tower)
                      </p>
                      {strField(host?.note) && <p className="op-muted" style={{ margin: 0 }}>{strField(host?.note)}</p>}
                    </Section>
                    <Section title="Little brain">
                      {!brainsInfo ? (
                        <p className="op-muted">Loading…</p>
                      ) : (
                        <>
                          <Kv items={[
                            { label: "State", value: parked ? "parked" : "not parked" },
                            { label: "Endpoint", value: strField(little?.endpoint) },
                            ...(listening !== null ? [{ label: "Port answering", value: listening ? "yes" : "no" }] : []),
                          ]} />
                          {parked && strField(little?.reason) && (
                            <p className="op-muted" style={{ marginTop: "0.4rem" }}>Why parked: {strField(little?.reason)}</p>
                          )}
                        </>
                      )}
                    </Section>
                    {notes.length > 0 && (
                      <Section title="Notes">
                        <ul style={{ color: "#9ca3af", fontSize: "0.85rem", paddingLeft: "1.2rem", margin: 0 }}>
                          {notes.map((n, i) => <li key={i}>{n}</li>)}
                        </ul>
                      </Section>
                    )}
                  </>
                );
              })()}

              {!online ? (
                <p className="op-muted">Not connected.</p>
              ) : (
                <Section title="Current routing (snapshot)">
                  <Kv
                    items={[
                      { label: "Selected model", value: models?.selected_model },
                      { label: "Fallback", value: models?.fallback_model },
                      { label: "Reason", value: models?.routing_reason },
                      {
                        label: "Internet",
                        value: connOnline
                          ? (asRecord(snap?.connectivity)?.quality && connQuality ? `online (${connQuality})` : "online")
                          : "offline",
                      },
                      ...(strField(models?.override_model) ? [{ label: "Override (host)", value: models?.override_model }] : []),
                    ]}
                  />
                </Section>
              )}
            </div>
          )}

          {tab === "creative" && (
            <div className="op-pane">
              <h1 className="op-h1">Creative</h1>
              <p className="op-lead">Image generation: tries local ComfyUI first, then the Pollinations.ai cloud fallback.</p>
              <Section title="Generation Status">
                {/* Nothing ever probes ComfyUI (comfyuiOnline is never set true), so don't claim a detection result. */}
                <Kv items={[
                  { label: "Local (ComfyUI :8188)", value: comfyuiOnline ? "online" : "Image generation isn't set up" },
                  { label: "Cloud (Pollinations)", value: "not checked; tried only when you press Generate" },
                  { label: "Last image", value: strField(asRecord(snap)?.latest_image) || strField(imageList[0]?.filename) || "none" },
                ]} />
              </Section>
              <Section title="Generate Image">
                <label className="op-label">Prompt</label>
                <input
                  className="op-input"
                  value={imagePrompt}
                  onChange={(e) => setImagePrompt(e.target.value)}
                  placeholder="a cat in a forest, cinematic lighting"
                />
                <label className="op-label">Style (optional)</label>
                <input
                  className="op-input"
                  value={imageStyle}
                  onChange={(e) => setImageStyle(e.target.value)}
                  placeholder="oil painting, watercolor, cyberpunk…"
                />
                <button
                  type="button" className="op-btn" disabled={imageBusy || !imagePrompt.trim()}
                  onClick={() => {
                    if (!imagePrompt.trim()) return;
                    setImageBusy(true); setImageResult(null); setImageGenMsg("");
                    postJson("/api/v1/images/generate", { prompt: imagePrompt, style: imageStyle })
                      .then((d) => {
                        const r = d as Record<string, unknown>;
                        if (r.ok && typeof r.path === "string") {
                          setImageResult(r.path);
                          // Refresh list
                          getJson("/api/v1/images/list").then((il) => {
                            setImageList(((il as Record<string, unknown>).images as Record<string, unknown>[]) ?? []);
                          }).catch(() => {});
                        } else {
                          setImageGenMsg(`Generation failed: ${strField(r.error) || "no image returned"}`);
                        }
                      })
                      .catch((e) => setImageGenMsg(`Generation failed: ${e instanceof Error ? e.message : String(e)}`))
                      .finally(() => setImageBusy(false));
                  }}
                >
                  {imageBusy ? "Generating…" : "Generate"}
                </button>
                {imageResult && (
                  <p style={{ color: "#4ade80", fontSize: "0.82rem", marginTop: 6 }}>
                    Saved: {imageResult.split(/[\\/]/).pop()}
                  </p>
                )}
                {imageGenMsg && <p className="op-note">{imageGenMsg}</p>}
              </Section>
              <Section title="Image Gallery">
                {imageListBusy ? <p className="op-muted">Loading…</p> : (
                  imageList.length === 0 ? (
                    <p className="op-muted">No images generated yet.</p>
                  ) : (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                      {imageList.map((img, i) => {
                        const im = img as Record<string, unknown>;
                        return (
                          <div key={i} style={{
                            border: "1px solid #1e293b", borderRadius: 8, padding: 6,
                            background: "#0d1117", fontSize: "0.72rem", color: "#6b7280",
                            maxWidth: 160,
                          }}>
                            <div style={{ fontFamily: "monospace", wordBreak: "break-all" }}>
                              {String(im.filename ?? "")}
                            </div>
                            <div>{String(im.size_kb ?? "")} KB</div>
                            <button
                              type="button"
                              style={{ marginTop: 4, fontSize: "0.7rem", color: "#ef4444", background: "none", border: "none", cursor: "pointer", padding: 0 }}
                              onClick={() => {
                                fetch(`${API_BASE}/api/v1/images/${String(im.filename ?? "")}`, { method: "DELETE", headers: authHeaders() })
                                  .then(() => setImageList(prev => prev.filter((_, j) => j !== i)))
                                  .catch(() => {});
                              }}
                            >Delete</button>
                          </div>
                        );
                      })}
                    </div>
                  )
                )}
              </Section>
            </div>
          )}

          {tab === "finetune" && (
            <div className="op-pane">
              <h1 className="op-h1">Finetune</h1>
              <p className="op-banner-inline">
                This pipeline belongs to the retired local-model (Ollama) setup. My brain is Claude now; nothing here changes how I think.
              </p>
              <p className="op-lead">
                Fine-tuning takes 30-60 minutes and will use significant CPU/GPU. Iris will continue running during this process.
              </p>
              <Section title="Status">
                <Kv
                  items={[
                    { label: "Status", value: finetuneStatus.status ?? "idle" },
                    { label: "Started", value: finetuneStatus.started_at ? new Date(Number(finetuneStatus.started_at) * 1000).toLocaleString() : "—" },
                    { label: "Completed", value: finetuneStatus.completed_at ? new Date(Number(finetuneStatus.completed_at) * 1000).toLocaleString() : "—" },
                    { label: "Examples used", value: finetuneStatus.examples_used ?? finetuneStatus.dataset_count ?? "—" },
                    { label: "Output model", value: finetuneStatus.output_model },
                  ]}
                />
              </Section>
              <Section title="Dataset + Prerequisites">
                <p className="op-muted">Dataset examples: {String((asRecord(finetunePrep.validation)?.count ?? finetuneStatus.dataset_count ?? 0) as number)}</p>
                <div className="finetune-checks">
                  {Object.keys(prereqChecks).length === 0 ? (
                    <p className="op-muted">Run Prepare Dataset or Start Fine-tune to evaluate prerequisites.</p>
                  ) : (
                    Object.entries(prereqChecks).map(([k, v]) => (
                      <div key={k} className={`finetune-check ${v ? "ok" : "bad"}`}>
                        {v ? "✓" : "✕"} {k}
                      </div>
                    ))
                  )}
                </div>
                {Array.isArray(finetunePrereq.issues) && finetunePrereq.issues.length > 0 ? (
                  <pre className="mono-block">{finetunePrereq.issues.join("\n")}</pre>
                ) : null}
              </Section>
              <Section title="Actions">
                <div className="row-gap">
                  <button type="button" className="btn" onClick={() => void prepareFinetuneDataset()} disabled={finetuneBusy}>
                    Prepare Dataset
                  </button>
                  <button type="button" className="btn primary" onClick={() => void startFinetune()} disabled={finetuneBusy || !canStartFinetune}>
                    Start Fine-tune
                  </button>
                  <button type="button" className="btn ghost" onClick={() => void fetchFinetuneStatus()} disabled={finetuneBusy}>
                    Check Status
                  </button>
                </div>
                {String(finetuneStatus.status ?? "") === "complete" ? (
                  <p className="op-note">
                    Fine-tune complete{strField(finetuneStatus.output_model) ? `: ${strField(finetuneStatus.output_model)}` : ""}.
                    Only the retired local setup would load it.
                  </p>
                ) : null}
              </Section>
              <Section title="Live Log (last 20 lines)">
                <pre className="debug-pre tall">{finetuneLog.length ? finetuneLog.join("\n") : "(no finetune log yet)"}</pre>
              </Section>
            </div>
          )}

          {tab === "workbench" && (
            <div className="op-pane">
              <h1 className="op-h1">Workbench</h1>
              <p className="op-lead">
                Snapshot fields + index text; approve/reject now call operator HTTP and refresh state.
              </p>
              {!online ? (
                <p className="op-muted">Not connected.</p>
              ) : (
                <>
                  <Section title="State">
                    <Kv
                      items={[
                        { label: "Has proposal", value: wb?.workbench_has_proposal },
                        { label: "Top title", value: wb?.workbench_top_proposal_title },
                        { label: "Summary", value: wb?.workbench_summary },
                        { label: "Execution ready", value: wb?.workbench_execution_ready },
                      ]}
                    />
                  </Section>
                  {typeof wb?.workbench_index_text === "string" && wb.workbench_index_text.trim() ? (
                    <Section title="Index preview">
                      <pre className="mono-block">{wb.workbench_index_text.slice(0, 12000)}</pre>
                    </Section>
                  ) : null}
                  <Section title={`Proposals${wbList ? ` (${wbList.length})` : ""}`}>
                    <button type="button" className="btn ghost" style={{ marginBottom: "8px" }}
                      onClick={() => void fetchWbList()} disabled={wbListBusy}>
                      {wbListBusy ? "Checking…" : "Refresh"}
                    </button>
                    {!wbList ? (
                      <p className="op-muted">{wbListBusy ? "Running self-tests…" : "Not loaded."}</p>
                    ) : wbList.length === 0 ? (
                      <p className="op-muted">No proposals right now. The self-tests found nothing to act on.</p>
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                        {wbList.map((p, i) => {
                          const pid = strField(p.proposal_id);
                          return (
                            <div key={pid || i} style={{ border: "1px solid #2a2a3a", borderRadius: 6, padding: "10px 12px" }}>
                              <div style={{ color: "#e2e8f0", fontWeight: 600 }}>{strField(p.title) || pid || "(untitled)"}</div>
                              <div style={{ color: "#7a8aa3", fontSize: "0.75rem", margin: "2px 0 6px" }}>
                                {[strField(p.proposal_type), strField(p.risk) && `risk ${strField(p.risk)}`, strField(p.priority) && `priority ${strField(p.priority)}`]
                                  .filter(Boolean).join(" · ")}
                              </div>
                              {strField(p.problem) && <p style={{ color: "#9ca3af", fontSize: "0.85rem", margin: "0 0 4px" }}>Problem: {strField(p.problem)}</p>}
                              {strField(p.action) && <p style={{ color: "#9ca3af", fontSize: "0.85rem", margin: "0 0 6px" }}>Action: {strField(p.action)}</p>}
                              <div className="row-gap">
                                <button type="button" className="btn" disabled={!pid}
                                  onClick={() => void workbenchAction("approve", pid)}>Approve</button>
                                <button type="button" className="btn" disabled={!pid}
                                  onClick={() => void workbenchAction("reject", pid)}>Reject</button>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                    {wbActionMsg ? <p className="op-note">{wbActionMsg}</p> : null}
                  </Section>
                  <Section title="workbench_meta">
                    <JsonBlock data={wb?.workbench_meta ?? {}} maxHeight={240} />
                  </Section>
                </>
              )}
            </div>
          )}

          {tab === "plans" && (
            <div className="op-pane">
              <h1 className="op-h1">Plans</h1>
              <p className="op-lead">
                Iris's long-horizon plans — created from her own goals and curiosity.
                She decides priority, approach, and timing.
              </p>
              <Section title="Create a plan (Iris-initiated)">
                <p className="op-note">
                  Iris creates plans from her own goals. You can seed one here as a suggestion.
                </p>
                <div style={{ display: "flex", gap: "8px", marginBottom: "8px" }}>
                  <input
                    className="op-input"
                    placeholder="Goal description…"
                    value={planGoalInput}
                    onChange={(e) => setPlanGoalInput(e.target.value)}
                    style={{ flex: 1 }}
                  />
                  <button
                    type="button"
                    className="btn primary"
                    disabled={plansBusy || !planGoalInput.trim()}
                    onClick={async () => {
                      setPlansBusy(true);
                      setPlanMsg("");
                      try {
                        const res = await postJson("/api/v1/plans/create", { goal: planGoalInput.trim() });
                        const r = res as Record<string, unknown>;
                        if (r.ok) {
                          setPlanMsg(`Created plan: ${String((r.plan as Record<string, unknown>)?.id ?? "")}`);
                          setPlanGoalInput("");
                          void fetchPlans();
                        } else {
                          setPlanMsg(`Error: ${String(r.error ?? "unknown")}`);
                        }
                      } catch (e) {
                        setPlanMsg(e instanceof Error ? e.message : String(e));
                      } finally {
                        setPlansBusy(false);
                      }
                    }}
                  >
                    Create
                  </button>
                </div>
                {planMsg && <p className="op-note">{planMsg}</p>}
              </Section>
              <Section title={`Active plans (${
                typeof plans?.active_count === "number"
                  ? plans.active_count
                  : (plans?.plans ?? []).filter((p) => String(asRecord(p)?.status ?? "") === "active").length
              })`}>
                <button type="button" className="btn ghost" style={{ marginBottom: "8px" }} onClick={() => void fetchPlans()} disabled={plansBusy}>
                  Refresh
                </button>
                {!plans ? (
                  <p className="op-muted">Loading…</p>
                ) : (plans.plans ?? []).length === 0 ? (
                  <p className="op-muted">No plans yet. Iris will create them from her goals and curiosity.</p>
                ) : (
                  (plans.plans ?? []).map((plan) => {
                    const p = plan as Record<string, unknown>;
                    const steps = (p.steps as Record<string, unknown>[]) ?? [];
                    const done = steps.filter((s) => String(s.status) === "completed" || String(s.status) === "skipped").length;
                    const pct = steps.length ? Math.round((done / steps.length) * 100) : 0;
                    return (
                      <div key={String(p.id)} style={{ border: "1px solid #2a2a3a", borderRadius: "6px", padding: "12px", marginBottom: "10px" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "6px" }}>
                          <strong style={{ color: "#a78bfa" }}>[{String(p.id)}] {String(p.goal ?? "").slice(0, 80)}</strong>
                          <span style={{
                            background: String(p.status) === "active" ? "#22c55e22" : String(p.status) === "paused" ? "#eab30822" : "#6b728022",
                            color: String(p.status) === "active" ? "#4ade80" : String(p.status) === "paused" ? "#fbbf24" : "#9ca3af",
                            borderRadius: "4px", padding: "2px 8px", fontSize: "0.8em",
                          }}>{String(p.status)}</span>
                        </div>
                        <div style={{ fontSize: "0.85em", color: "#9ca3af", marginBottom: "6px" }}>
                          {done}/{steps.length} steps · {pct}%
                          <div style={{ background: "#1e1e2e", borderRadius: "3px", height: "4px", marginTop: "4px" }}>
                            <div style={{ background: "#a78bfa", width: `${pct}%`, height: "4px", borderRadius: "3px", transition: "width 0.3s" }} />
                          </div>
                        </div>
                        {((p.progress_notes as string[]) ?? []).slice(-2).map((n, i) => (
                          <p key={i} style={{ fontSize: "0.8em", color: "#6b7280", margin: "2px 0" }}>· {n}</p>
                        ))}
                        <div style={{ display: "flex", gap: "6px", marginTop: "8px" }}>
                          {String(p.status) === "active" && (
                            <button type="button" className="btn ghost" style={{ fontSize: "0.8em", padding: "2px 8px" }}
                              onClick={async () => {
                                await postJson(`/api/v1/plans/${String(p.id)}/pause`, {});
                                void fetchPlans();
                              }}>Pause</button>
                          )}
                          {String(p.status) === "paused" && (
                            <button type="button" className="btn ghost" style={{ fontSize: "0.8em", padding: "2px 8px" }}
                              onClick={async () => {
                                await postJson(`/api/v1/plans/${String(p.id)}/resume`, {});
                                void fetchPlans();
                              }}>Resume</button>
                          )}
                        </div>
                      </div>
                    );
                  })
                )}
              </Section>
            </div>
          )}

          {tab === "journal" && (
            <div className="op-pane">
              <h1 className="op-h1">Journal</h1>
              <p className="op-lead">Iris's private journal. She decides what to write and what to share.</p>
              {journalBusy ? (
                <p className="op-muted">Loading…</p>
              ) : (
                <>
                  <Section title="Summary">
                    <Kv items={[
                      { label: "Total entries", value: journalTotal },
                      { label: "Shared with you", value: journalSharedCount },
                    ]} />
                  </Section>
                  <Section title="Entries">
                    {(journalEntries ?? []).length === 0 ? (
                      <p className="op-muted">No entries yet.</p>
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                        {[...(journalEntries ?? [])].reverse().map((entry, i) => {
                          const e = entry as Record<string, unknown>;
                          const isPrivate = Boolean(e.is_private) && !Boolean(e.shared);
                          return (
                            <div key={String(e.id ?? i)} style={{
                              background: "#0d1117", border: "1px solid #1e293b",
                              borderRadius: 8, padding: "0.75rem", fontSize: "0.85rem",
                            }}>
                              <div style={{ color: "#4a90d9", marginBottom: 4, fontSize: "0.75rem" }}>
                                {String(e.date ?? "")} · {String(e.topic ?? "")}
                                {Boolean(e.shared) && <span style={{ color: "#4ade80", marginLeft: 8 }}>shared</span>}
                              </div>
                              {isPrivate ? (
                                <p style={{ color: "#4a5568", fontStyle: "italic" }}>
                                  [private entry — {String(e.date ?? "")}]
                                </p>
                              ) : (
                                <p style={{ color: "#e2e8f0", lineHeight: 1.5 }}>{String(e.content ?? "")}</p>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </Section>
                </>
              )}
            </div>
          )}

          {tab === "learning" && (
            <div className="op-pane">
              <h1 className="op-h1">Learning</h1>
              <p className="op-lead">What Iris has learned, from where, and what she's still curious about.</p>
              {learningBusy ? <p className="op-muted">Loading…</p> : (
                <>
                  <Section title="This Week">
                    <p style={{ color: "#e2e8f0", fontSize: "0.85rem", lineHeight: 1.6, whiteSpace: "pre-wrap" }}>
                      {learningWeekSummary || "No learnings recorded yet."}
                    </p>
                  </Section>
                  <Section title="Still curious about">
                    {learningGaps.length === 0 ? <p className="op-muted">Nothing open right now.</p> : (
                      <ul style={{ color: "#9ca3af", fontSize: "0.85rem", paddingLeft: "1.2rem" }}>
                        {learningGaps.map((g, i) => (
                          <li key={i}>
                            {g.topic}
                            {g.note ? <span style={{ color: "#6b7280" }}> ({g.note})</span> : null}
                          </li>
                        ))}
                      </ul>
                    )}
                  </Section>
                  <Section title={`Recent Learnings${(learningLog ?? []).length > 20 ? " (newest 20)" : ""}`}>
                    {(learningLog ?? []).length === 0 ? <p className="op-muted">Nothing yet.</p> : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                        {(learningLog ?? []).slice(0, 20).map((entry, i) => {
                          const conf = Number(entry.confidence);
                          const source = strField(entry.source);
                          return (
                            <div key={i} style={{
                              background: "#0d1117", border: "1px solid #1e293b",
                              borderRadius: 8, padding: "0.6rem", fontSize: "0.82rem",
                            }}>
                              <div style={{ color: "#4a90d9", marginBottom: 3 }}>
                                {[strField(entry.date), strField(entry.topic)].filter(Boolean).join(" · ")}
                                {source && <> · <em>{source}</em></>}
                                {Number.isFinite(conf) && entry.confidence !== null && entry.confidence !== undefined && (
                                  <span style={{ color: "#4ade80", marginLeft: 8 }}>
                                    {Math.round(conf * 100)}% confidence
                                  </span>
                                )}
                              </div>
                              <p style={{ color: "#9ca3af", margin: 0 }}>{strField(entry.knowledge)}</p>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </Section>
                </>
              )}
            </div>
          )}

          {tab === "people" && (
            <div className="op-pane">
              <h1 className="op-h1">People</h1>
              <p className="op-lead">Everyone Iris knows, from the person cards in <code>profiles/</code> and enrolled faces in <code>faces/</code>.</p>
              <Section title="Current at Machine">
                <Kv items={[
                  { label: "Person", value: String(asRecord(snap?.current_person)?.display_name ?? "Unknown") },
                  { label: "Confidence", value: `${Math.round(Number(asRecord(snap?.current_person)?.confidence ?? 0) * 100)}%` },
                  { label: "Time at machine", value: `${Math.round(Number(asRecord(snap?.current_person)?.time_at_machine ?? 0))}s` },
                  { label: "Is Zeke", value: Boolean(asRecord(snap?.current_person)?.is_zeke) ? "yes" : "no" },
                ]} />
              </Section>
              <Section title="Start Onboarding">
                <button type="button" className="op-btn" onClick={() => {
                  postJson("/api/v1/onboarding/start", {})
                    .then((d) => {
                      const r = d as Record<string, unknown>;
                      if (typeof r.reply === "string") setOnboardingReply(r.reply);
                      setOnboardingActive(true);
                    })
                    .catch(() => {});
                }}>Start New Onboarding</button>
              </Section>
              {peopleBusy ? <p className="op-muted">Loading…</p> : (
                <Section title={`Known people${profiles ? ` (${profiles.length})` : ""}`}>
                  {(profiles ?? []).length === 0 ? <p className="op-muted">No person cards found.</p> : (
                    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                      {(profiles ?? []).map((prof, i) => {
                        const pid = strField(prof.id);
                        const name = strField(prof.name) || pid;
                        const rel = strField(prof.relationship);
                        const summary = strField(prof.summary);
                        const faces = typeof prof.face_samples === "number" ? prof.face_samples : null;
                        return (
                          <div key={pid || i} style={{
                            background: "#0d1117", border: "1px solid #1e293b",
                            borderRadius: 8, padding: "0.75rem", fontSize: "0.85rem",
                          }}>
                            <div style={{ color: "#e2e8f0", fontWeight: 600 }}>{name}</div>
                            <div style={{ color: "#7a8aa3", fontSize: "0.75rem" }}>
                              {[pid, rel].filter(Boolean).join(" · ")}
                            </div>
                            {summary && <p style={{ color: "#9ca3af", margin: "6px 0 0", lineHeight: 1.45 }}>{summary}</p>}
                            <div style={{ color: faces ? "#4ade80" : "#6b7280", fontSize: "0.75rem", marginTop: 6 }}>
                              {faces ? `${faces} face sample${faces === 1 ? "" : "s"} enrolled` : "No face enrolled"}
                            </div>
                            {faces ? (
                              <button type="button" style={{
                                marginTop: 6, fontSize: "0.75rem", background: "#1e293b",
                                border: "1px solid #2d3748", borderRadius: 6, padding: "0.2rem 0.6rem",
                                color: "#9ca3af", cursor: "pointer",
                              }} onClick={() => {
                                postJson(`/api/v1/profile/${encodeURIComponent(pid)}/refresh`, {})
                                  .catch(() => {});
                              }}>Refresh Profile</button>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </Section>
              )}
            </div>
          )}

          {tab === "server" && <ServerPanel />}

          {tab === "proposals" && (
            <div className="op-pane">
              <h1 className="op-h1">Identity Proposals</h1>
              <p className="op-lead">Iris proposes additions to her own identity. You review and approve or ignore.</p>
              <Section title={`Pending proposals (${proposals?.length ?? 0})`}>
                <button type="button" className="btn ghost" style={{ marginBottom: "8px" }}
                  onClick={() => void fetchProposals()} disabled={proposalsBusy}>Refresh</button>
                {proposalMsg && <p className="op-note">{proposalMsg}</p>}
                {!proposals ? <p className="op-muted">Loading…</p>
                  : proposals.length === 0 ? <p className="op-muted">No identity proposals right now.</p>
                  : proposals.map((p, idx) => {
                    const ts = Number(p.ts || 0);
                    const pid = strField(p.proposal_id) || strField(p.id);
                    const status = strField(p.status);
                    const text = strField(p.text) || strField(p.proposal) || strField(p.summary) || strField(p.content);
                    return (
                      <div key={pid || idx} style={{ border: "1px solid #2a2a3a", borderRadius: "6px", padding: "12px", marginBottom: "8px" }}>
                        <p style={{ fontSize: "0.85em", color: "#a78bfa", marginBottom: "4px" }}>
                          {[ts > 0 ? new Date(ts * 1000).toLocaleString() : "", pid].filter(Boolean).join(" · ")}
                          {status && (
                            <>
                              {" · "}
                              <span style={{ color: status === "pending" ? "#fbbf24" : "#4ade80" }}>{status}</span>
                            </>
                          )}
                        </p>
                        {text ? (
                          <p style={{ fontSize: "0.9em", color: "#d1d5db", marginBottom: "8px" }}>{text}</p>
                        ) : (
                          <JsonBlock data={p} maxHeight={160} />
                        )}
                        <button type="button" className="btn primary" style={{ fontSize: "0.8em", padding: "3px 10px" }}
                          disabled={!pid || proposalsBusy}
                          title={pid ? undefined : "This proposal has no proposal_id, so it can't be approved from here."}
                          onClick={async () => {
                            if (!pid) return;
                            setProposalsBusy(true); setProposalMsg("");
                            try {
                              const r = await postJson("/api/v1/identity/proposals/approve", { proposal_id: pid }) as Record<string, unknown>;
                              setProposalMsg(r.ok
                                ? (strField(r.note) || "Approval recorded.")
                                : `Error: ${strField(r.error) || "unknown"}`);
                              void fetchProposals();
                            } catch (e) { setProposalMsg(e instanceof Error ? e.message : String(e)); }
                            finally { setProposalsBusy(false); }
                          }}>Approve</button>
                      </div>
                    );
                  })
                }
              </Section>
              <Section title="Identity extensions">
                <p className="op-note">From <code>state/identity_extensions.md</code>.</p>
                <pre className="identity-ro" style={{ fontSize: "0.8em" }}>
                  {identityExtensions ?? "(none on disk)"}
                </pre>
              </Section>
            </div>
          )}

          {tab === "identity" && (
            <div className="op-pane">
              <h1 className="op-h1">Identity</h1>
              <p className="op-lead">
                Read-only via <code>GET /api/v1/identity/IDENTITY</code> (and SOUL, USER). No editing.
              </p>
              {identity.err ? <p className="op-error">{identity.err}</p> : null}
              {!online && !identity.identity && !identity.soul && !identity.user ? (
                <p className="op-muted">Offline — identity files not loaded.</p>
              ) : (
                <>
                  <Section title="IDENTITY.md">
                    <pre className="identity-ro">{identity.identity || "(empty or unavailable)"}</pre>
                  </Section>
                  <Section title="SOUL.md">
                    <pre className="identity-ro">{identity.soul || "(empty or unavailable)"}</pre>
                  </Section>
                  <Section title="USER.md">
                    <pre className="identity-ro">{identity.user || "(empty or unavailable)"}</pre>
                  </Section>
                </>
              )}
            </div>
          )}

          {tab === "debug" && (
            <DebugPanel calls={apiCallLog} onClearCalls={() => setApiCallLog([])} lastReply={lastChatResponse}
              exportText={debugExportText} fetchExport={{ busy: debugExportBusy, run: () => void fetchDebugExport() }}
              snapshot={lastSnapshotRaw} events={appEventLog} copy={copyToClipboard} />
          )}

          {customTabs.map((ct) =>
            tab === ct.id ? (
              <CustomTabRenderer key={`pane_${ct.id}`} config={ct} snap={snap} />
            ) : null
          )}
        </main>
      </div>
      {shutdownConfirmOpen && (
        <div className="shutdown-modal-backdrop">
          <div className="shutdown-modal">
            <h2>Shut down Iris?</h2>
            <p>She will save her thoughts before closing.</p>
            <div className="shutdown-modal-actions">
              <button type="button" className="btn op-shutdown-btn" onClick={() => void runShutdown()}>
                Shut Down
              </button>
              <button type="button" className="btn ghost" onClick={() => setShutdownConfirmOpen(false)}>
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
      {shutdownInProgress && (
        <div className="shutdown-overlay">
          <div className="shutdown-overlay-card">
            <h2>{shutdownGoodbye ? "Goodnight from Iris" : "Iris is saving her thoughts..."}</h2>
            {shutdownGoodbye ? <p className="shutdown-goodbye-text">{shutdownGoodbye}</p> : <p>Please wait.</p>}
            {shutdownDone ? <p className="shutdown-goodbye-done">Iris has shut down.</p> : null}
            {shutdownWindowCloseHint ? <p className="shutdown-goodbye-done">Iris has shut down. You can close this window.</p> : null}
            {shutdownError ? <p className="op-error">{shutdownError}</p> : null}
          </div>
        </div>
      )}
    </div>
  );
}
