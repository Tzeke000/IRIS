// "Why is Iris silent?" (Zeke 12-16, before the room move): "mechanical … it checks for me, that way I don't have to
// do so much work just in case you happen to be down and silent, I can figure out why".
// Two independent sources, so it still works when I can't answer:
//   * this PC (Rust server_reach): does the PC have internet? can it reach the server / the diag service?
//   * the server's iris-diag service (:5880, its own unit, NOT my runtime): network, internet, Discord, brain.
// Honesty: an unanswered check is GREY with the reason, never green.
import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { BACKENDS } from "../api";

type Reach = { iris_home_ssh: boolean; iris_home_runtime: boolean; pc_internet?: boolean; diag?: boolean };
type Diag = {
  ts: number; has_ip: boolean; gateway: boolean; dns: boolean; internet: boolean; discord: boolean;
  tailscale: string; units: Record<string, string>; brain_proc: boolean; uptime_s: number; verdict: string;
};
const DIAG = BACKENDS.server ? BACKENDS.server.replace(/:\d+\/?$/, ":5880") : "";
const LOGS: [string, string][] = [["network", "Network repair"], ["networkd", "Network (system)"], ["brain", "Brain"],
  ["voice", "Voice"], ["ears", "Ears"], ["postoffice", "Post office"], ["new_room", "New-room check"]];

const Dot = ({ ok }: { ok: boolean | null | undefined }) => (
  <span className="sb-dot" style={{ background: ok === true ? "#3ee68f" : ok === false ? "#e5534b" : "#556" }} />
);

/** One plain sentence, PC-side facts first: if the server can't be reached the server's own report is unknown. */
function explain(r: Reach | null, d: Diag | null): string {
  if (!r) return "Checking…";
  if (r.pc_internet === false && !r.iris_home_ssh) return "This PC has no internet AND can't see the server: the eero or the wall internet (Boingo) is down. Check the eero app first.";
  if (!r.iris_home_ssh) return "The server isn't answering at all. It's off, unplugged, or not on the network. Check its power, the network cable, and the front screen.";
  if (!d) return "The server is up, but the diagnostics service isn't answering. Look at the server's front screen.";
  if (d.verdict === "OK") return r.iris_home_runtime ? "Everything checks out. If I'm still quiet, I'm probably just busy." : "Network is fine. My app link (:5876) isn't up yet; I may still be starting.";
  return d.verdict.replace(" - ", ": ");
}

export function DiagPanel({ reach }: { reach: Reach | null }) {
  const [d, setD] = useState<Diag | null>(null);
  const [err, setErr] = useState("");
  const [log, setLog] = useState<{ name: string; text: string } | null>(null);
  const [note, setNote] = useState("");
  const load = async (fresh = false) => {
    if (!DIAG) { setErr("no server address in this build"); return; }
    try {
      const r = await fetch(`${DIAG}/diag${fresh ? "?fresh=1" : ""}`, { signal: AbortSignal.timeout(fresh ? 30000 : 6000) });
      setD(await r.json()); setErr("");
    } catch (e) { setD(null); setErr(String(e).slice(0, 80)); }
  };
  useEffect(() => { void load(); const iv = setInterval(() => void load(), 15000); return () => clearInterval(iv); }, []);
  const openLog = async (name: string, label: string) => {
    setLog({ name: label, text: "loading…" }); setNote("");
    try { setLog({ name: label, text: await (await fetch(`${DIAG}/log?name=${name}`, { signal: AbortSignal.timeout(45000) })).text() }); }
    catch (e) { setLog({ name: label, text: `couldn't fetch: ${e}` }); }
  };
  const age = d ? Math.max(0, Math.round(Date.now() / 1000 - d.ts)) : null;
  const row = (ok: boolean | null | undefined, label: string, why?: string) => (
    <div className="sb-row" title={why}><Dot ok={ok} />{label}</div>
  );
  const verdictOk = reach ? reach.iris_home_ssh && d?.verdict === "OK" : null;
  return (
    <>
      <div className="sb-corner-h">Why is Iris silent?</div>
      <div className="sb-row" style={{ whiteSpace: "normal" }}><Dot ok={verdictOk} />{explain(reach, d)}</div>
      {row(reach?.pc_internet, "This PC has internet", "TCP 443 to 1.1.1.1 / 8.8.8.8 from this PC")}
      {row(d ? d.has_ip && d.gateway : null, "Server on the network", d ? "has an address and reaches the eero" : err)}
      {row(d ? d.dns && d.internet : null, "Server has internet", d ? "DNS + HTTPS to my brain's API" : err)}
      {row(d ? d.discord : null, "Server reaches Discord", err || undefined)}
      {row(d ? d.units["iris-stack"] === "active" && d.brain_proc : null, "My brain is running",
        d ? Object.entries(d.units).map(([k, v]) => `${k}: ${v}`).join("\n") : err)}
      {d && <div className="sb-row sb-muted">checked {age}s ago · server up {Math.round(d.uptime_s / 3600)} h · tailscale {d.tailscale || "?"}</div>}
      <div className="sb-row" style={{ flexWrap: "wrap", gap: 4, whiteSpace: "normal" }}>
        <button type="button" className="btn" onClick={() => void load(true)}>Check now</button>
        {LOGS.map(([k, l]) => <button key={k} type="button" className="btn" onClick={() => void openLog(k, l)}>{l}</button>)}
      </div>
      {log && (
        <div className="diag-log"
          style={{ position: "fixed", inset: "8% 10%", zIndex: 50, background: "#0b1020ee", border: "1px solid #345", borderRadius: 8, padding: 12, overflow: "auto" }}>
          {/* 12-16 (Zeke): copy it / open it in its own window to hand to another AI */}
          <div className="sb-row" style={{ gap: 6, marginBottom: 6 }}>
            <span className="sb-corner-h" style={{ flex: 1 }}>{log.name} log</span>
            <button type="button" className="btn" onClick={() => void navigator.clipboard.writeText(log.text).then(() => setNote("copied"), (e) => setNote(String(e)))}>Copy</button>
            <button type="button" className="btn" onClick={() => void invoke<string>("open_text", { name: `iris_${log.name.replace(/\W+/g, "_")}_log`, text: log.text }).then(() => setNote("opened in Notepad"), (e) => setNote(String(e)))}>Open in window</button>
            <button type="button" className="btn" onClick={() => setLog(null)}>Close</button>
          </div>
          {note && <div className="sb-msg">{note}</div>}
          <pre style={{ fontSize: "0.72rem", whiteSpace: "pre-wrap", margin: 0, userSelect: "text" }}>{log.text}</pre>
        </div>
      )}
    </>
  );
}
