// The Debug tab. Desktop app and phone; a section whose data the caller doesn't have is left out.
import type { ApiLogEntry } from "../api";
import { Section } from "./Ui";

type Rec = Record<string, unknown>;

/** What went wrong, in the caller's own log and in mine. `copy` gets the text and what to call it. */
export default function DebugPanel({ calls, onClearCalls, lastReply, exportText, fetchExport, snapshot, events, copy }: {
  calls?: ApiLogEntry[]; onClearCalls?: () => void; lastReply?: Rec | null; exportText: string;
  fetchExport?: { busy: boolean; run: () => void }; snapshot: Rec | null; events: { ts: string; message: string }[];
  copy: (text: string, label: string) => Promise<void>;
}) {
  const Copy = ({ text, label }: { text: string; label: string }) => (
    <button type="button" className="btn ghost" disabled={!text} onClick={() => void copy(text, label)}>Copy to clipboard</button>
  );
  const replied = ["reply", "assistant_reply", "message", "text"].some((k) => typeof lastReply?.[k] === "string" && String(lastReply[k]).trim());
  const snapshotText = snapshot ? JSON.stringify(snapshot, null, 2) : "";
  const eventText = events.map((r) => `[${r.ts}] ${r.message}`).join("\n");
  return (
    <div className="op-pane op-pane-debug">
      <h1 className="op-h1">Debug</h1>
      <p className="op-lead">When something breaks, copy the <strong>backend debug export</strong> and send it to Iris.</p>

      <Section title="Backend debug export">
        <div className="debug-toolbar">
          {fetchExport && (
            <button type="button" className="btn primary" disabled={fetchExport.busy} onClick={fetchExport.run}>
              {fetchExport.busy ? "Fetching…" : "Fetch debug export"}
            </button>
          )}
          <Copy text={exportText} label="debug export" />
        </div>
        <pre className="debug-pre tall">{exportText || "(not fetched)"}</pre>
      </Section>

      <Section title="App event log">
        <div className="debug-toolbar"><Copy text={eventText} label="event log" /></div>
        <pre className="debug-pre tall">{eventText || "(no events)"}</pre>
      </Section>

      <Section title="Snapshot raw (last poll)">
        <div className="debug-toolbar"><Copy text={snapshotText} label="snapshot JSON" /></div>
        <pre className="debug-pre tall">{snapshotText || "(no snapshot yet)"}</pre>
      </Section>

      {calls && (
        <Section title="Live API response log">
          <div className="debug-toolbar">
            <button type="button" className="btn ghost" onClick={onClearCalls}>Clear log</button>
            <span className="op-muted">{calls.length}/50 entries · newest first</span>
          </div>
          <div className="debug-log-scroll">
            {calls.length === 0 && <p className="op-muted">No API calls recorded yet.</p>}
            {calls.map((e, i) => (
              <div key={`${e.timestamp}-${e.endpoint}-${i}`} className="debug-api-entry">
                <div className="debug-api-meta">
                  <span className="debug-ts">{e.timestamp}</span>
                  <span className={`debug-status ${e.status >= 400 ? "bad" : ""}`}>{e.status}</span>
                  <span className="debug-endpoint">{e.endpoint}</span>
                </div>
                <pre className="debug-pre">{e.responseBody}</pre>
              </div>
            ))}
          </div>
        </Section>
      )}

      {lastReply !== undefined && (
        <Section title="Last chat response (POST /api/v1/chat)">
          {lastReply === null ? <p className="op-muted">No chat POST completed in this session yet.</p> : (
            <>
              <p className="debug-reply-flag">reply field: <strong className={replied ? "debug-ok" : "debug-bad"}>{replied ? "present (non-empty)" : "missing or empty"}</strong></p>
              <p className="debug-reply-flag">debug_reply_source: <strong>{String(lastReply.debug_reply_source || "empty")}</strong></p>
              <pre className="debug-pre">{JSON.stringify(lastReply, null, 2)}</pre>
            </>
          )}
        </Section>
      )}
    </div>
  );
}
