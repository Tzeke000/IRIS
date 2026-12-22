// The Brain tab: my concept graph in 3D, shaped like a brain (brainRegions.ts). Desktop app and phone; whoever shows it
// fetches the data. The scene is built once per mount and only gets new data after that, so it never "loads in" again.
import { useEffect, useMemo, useRef, useState } from "react";
import ForceGraph3D from "3d-force-graph";
import { REGIONS, regionOf, nodeColorFor, brainForce, brainCore, systemGraph, isJunkTopic } from "../brainRegions";
import { useRenderVisible } from "../renderGate";

export type BrainNode = {
  id: string; label: string; type: string; weight: number; last_activated: number; activation_count: number; color: string; notes: string;
};
export type BrainEdge = { source: string; target: string; relationship: string; strength: number; last_fired: number };

// 2026-07-08 (Zeke): "literally every single memory ... should all be in here to some capacity, whether you're using it
// or not." Liveness drives SIZE, not presence; the seat-picker below only engages when the graph outgrows the cap.
const MAX_NODES = 1000;
const MAX_EDGES = 2500;
const ANCHOR_RADIUS = 80;
const TOUCH = matchMedia("(pointer: coarse)").matches;
const OVERVIEW: [object, object] = [{ x: 0, y: -90, z: TOUCH ? 880 : 1150 }, { x: 0, y: -90, z: 0 }];     // whole brain + spine + body

/** 1 = just used, 0 = ancient (10-day decay). */
const recency = (n: any) => (n?.last_activated ? Math.exp(-Math.max(0, Date.now() / 1000 - n.last_activated) / 864000) : 0);
/** The self-model node is me from the inside: tier 0 violet, distinct from iris-the-person (Zeke 2026-07-08). */
const isSelf = (n: any) => ["ava-self", "ava_self", "iris-self", "iris_self"].includes(String(n.id)) || String(n.type).toLowerCase() === "self";

function pickNodes(all: BrainNode[], max: number): BrainNode[] {
  if (all.length <= max) return all;
  // recent use (48 h half-life) + how often + weight; rare types get up to 50 seats each before the memory flood
  const score = (n: BrainNode) => 2 * Math.exp(-Math.max(0, Date.now() / 1000 - Number(n.last_activated || 0)) / 172800)
    + Math.log1p(Number(n.activation_count || 0)) + Number(n.weight || 0);
  const ranked = [...all].sort((a, b) => score(b) - score(a));
  const rare: Record<string, number> = { person: 0, self: 0, curiosity: 0, event: 0, emotion: 0, opinion: 0 };
  const kept = new Set(ranked.filter((n) => n.type in rare && ++rare[n.type] <= 50));
  for (const n of ranked) { if (kept.size >= max) break; kept.add(n); }
  return [...kept];
}

export default function BrainPanel({ graph, active, tools, snapshotGraph, syncing, error, maxNodes = MAX_NODES }: {
  graph: { nodes: BrainNode[]; edges: BrainEdge[] }; active: BrainNode[]; tools: { name: string; description?: string }[];
  snapshotGraph?: Record<string, unknown>; syncing?: boolean; error?: string; maxNodes?: number;
}) {
  const mount = useRef<HTMLDivElement>(null);
  const scene = useRef<any>(null);
  const [selected, setSelected] = useState<BrainNode | null>(null);
  const visible = useRenderVisible();

  useEffect(() => {
    const box = mount.current!;
    const fg = (ForceGraph3D as any)()(box).showNavInfo(!TOUCH)       // the typings miss the documented ForceGraph3D()(element) call
      .backgroundColor("rgba(0,0,0,0)")
      .width(box.clientWidth || 800)
      .height(box.clientHeight || 620)
      .nodeLabel((node: any) => {
        const lbl = String(node.label || node.id || "");
        if (node._tier === 0) return `Iris — center of mind`;
        if (node._tier === 1) return `Identity anchor: ${lbl}`;
        if (node.type === "tool") return `tool: ${lbl} — ${String(node.notes || "").slice(0, 140)}`;
        if (node.type === "sense" || node.type === "core") return lbl;
        return `${node.type || "node"}: ${lbl} (w=${Number(node.weight || 0).toFixed(2)}) · ${REGIONS.find((r) => r.id === regionOf(node))?.label ?? ""}`;
      })
      .nodeVal((node: any) => {
        if (node._tier === 0) return 24;            // self — biggest
        if (node._tier === 1) return 9;             // anchors — large
        if (node._val) return node._val;            // core / senses / body / tools set their own size
        if (regionOf(node) === "cortex") return 0.35;  // loose topic words = a faint surface dusting, not the show
        return 0.5 + Number(node.weight || 0) * 2 + recency(node) * 5;    // used lately = swollen, untouched = small but present
      })
      .linkColor((l: any) => (l._core ? "rgba(127,233,255,0.9)" : "rgba(255,255,255,0.18)"))
      .linkWidth((l: any) => (l._core ? 1.6 : 0.5))
      .linkDirectionalParticles((l: any) => (l._core ? 4 : 1))
      .linkDirectionalParticleSpeed(0.005)
      .linkOpacity(TOUCH ? 0.7 : 0.4)
      .onNodeClick((node: any) => setSelected(node as BrainNode));
    // every node is pulled to a stable point in its lobe; links weak, so cross-lobe links don't drag the lobes together
    fg.d3Force("avaRadial", brainForce(() => fg.graphData()?.nodes || []));
    fg.d3Force("link")?.strength?.(0.015);
    fg.d3Force("charge")?.strength?.(-6);
    fg.d3Force("center", null);
    fg.scene().add(brainCore());
    fg.cameraPosition(...OVERVIEW, 0);
    scene.current = fg;
    (window as any).__irisBrainGraph = fg;         // the guide spins/zooms it on the tour
    const ro = new ResizeObserver(([e]) => { if (e.contentRect.width && e.contentRect.height) fg.width(e.contentRect.width).height(e.contentRect.height); });
    ro.observe(box);
    return () => {
      ro.disconnect();
      delete (window as any).__irisBrainGraph;
      fg._destructor();
      fg.renderer().dispose();
      box.replaceChildren();
    };
  }, []);

  useEffect(() => {
    const nodes = pickNodes(graph.nodes.filter((n) => !isJunkTopic(n)), maxNodes);
    const ids = new Set(nodes.map((n) => n.id));
    const edges = graph.edges.filter((e) => ids.has(e.source) && ids.has(e.target))
      .sort((a, b) => Number(b.strength || 0) - Number(a.strength || 0)).slice(0, MAX_EDGES);
    const pinned = (id: string, label: string, type: string, tier: number, deg = 0) => ({ id, label, type, weight: 1, _tier: tier,
      fx: tier * ANCHOR_RADIUS * Math.cos(deg * Math.PI / 180), fy: tier * ANCHOR_RADIUS * Math.sin(deg * Math.PI / 180), fz: 0 });
    const sys = systemGraph(tools, "ava-self");     // spine, senses, Vector, tools
    scene.current.graphData({
      nodes: [pinned("ava-self", "IRIS", "ava-self", 0), pinned("identity-anchor", "IDENTITY", "identity_anchor", 1),
        pinned("soul-anchor", "SOUL", "identity_anchor", 1, 120), pinned("user-anchor", "USER", "identity_anchor", 1, 240),
        ...nodes.map((n) => ({ ...n, ...(isSelf(n) ? { _tier: 0 } : {}) })), ...sys.nodes],
      links: [...edges.map((e) => ({ ...e })), ...sys.links],
    });
  }, [graph, tools, maxNodes]);

  useEffect(() => { if (visible) scene.current.resumeAnimation(); else scene.current.pauseAnimation(); }, [visible]);

  useEffect(() => {
    const now = new Set(active.map((n) => String(n.id)));
    scene.current.nodeColor((n: any) => (now.has(String(n.id)) ? "#ffffff" : nodeColorFor(n, recency(n))));
  }, [active]);

  const stats = useMemo(() => {
    const degree = new Map<string, number>(), region: Record<string, number> = { tools: tools.length };
    for (const e of graph.edges) for (const id of [e.source, e.target]) degree.set(id, (degree.get(id) ?? 0) + 1);
    for (const n of graph.nodes) if (!isJunkTopic(n)) region[regionOf(n)] = (region[regionOf(n)] ?? 0) + 1;
    const top = graph.nodes.reduce<BrainNode | null>((a, n) => ((degree.get(n.id) ?? 0) > (a ? degree.get(a.id) ?? 0 : -1) ? n : a), null);
    return { region, top: top ? top.label || top.id : "—" };
  }, [graph, tools]);
  const neighbours = useMemo(() => {
    if (!selected) return "";
    const linked = new Set(graph.edges.flatMap((e) => (e.source === selected.id ? [e.target] : e.target === selected.id ? [e.source] : [])));
    return graph.nodes.filter((n) => linked.has(n.id)).slice(0, 20).map((n) => n.label).join(", ");
  }, [selected, graph]);
  const byType = Object.entries((snapshotGraph?.nodes_by_type ?? {}) as Record<string, number>);
  const when = (ts: unknown) => (Number(ts) > 0 ? new Date(Number(ts) * 1000).toLocaleString() : "—");

  return (
    <div className="op-pane op-pane-brain">
      <div className="brain-layout">
        <div className="brain-canvas-wrap">
          <div className="brain-stats-bar">
            <span>NODES: {graph.nodes.length}</span> <span>EDGES: {graph.edges.length}</span> <span>ACTIVE: {active.length}</span>{" "}
            <span>MOST CONNECTED: {stats.top}</span>
          </div>
          {syncing && <div className="brain-note brain-syncing">Syncing…</div>}
          {error && graph.nodes.length === 0 && <div className="brain-note">Graph fetch failed: {error}</div>}
          {/* drag = rotate, right-drag = pan, scroll/pinch = zoom, middle-click = back to the overview */}
          <div ref={mount} className="brain-canvas" onMouseDown={(ev) => {
            if (ev.button !== 1) return;
            ev.preventDefault();
            scene.current.cameraPosition(...OVERVIEW, 600);
          }} />
          <div className="brain-legend">
            <h4>BRAIN REGIONS</h4>
            {REGIONS.map((r) => (
              <div key={r.id} className="brain-legend-row" title={r.what}>
                <span className="brain-legend-dot" style={{ backgroundColor: r.color, color: r.color }} />
                <span className="brain-legend-type">{r.label}{r.id === "core" ? "" : ` · ${stats.region[r.id] ?? 0}`}</span>
                <span className="brain-legend-desc">{r.what}</span>
              </div>
            ))}
          </div>
        </div>
        <aside className="brain-side-panel">
          <h3>Selected Node</h3>
          {selected ? (
            <div className="brain-node-details">
              <p>{selected.label}</p>
              <p>Type: {selected.type}</p>
              <p>Weight: {Number(selected.weight || 0).toFixed(2)}</p>
              <p>Activations: {selected.activation_count ?? "—"}</p>
              <p>Last: {when(selected.last_activated)}</p>
              <p>{selected.notes || "No notes"}</p>
              <p>Connected: {neighbours || "None"}</p>
            </div>
          ) : <p className="op-muted">{TOUCH ? "Tap" : "Click"} a node to inspect details.</p>}
          <h3>Active in the last 30 s</h3>
          <div className="brain-active-list">
            {active.length === 0 && <p className="op-muted">Nothing right now.</p>}
            {active.slice(0, 12).map((n) => <div key={n.id} className="brain-active-item"><span style={{ color: n.color }}>{n.label}</span></div>)}
          </div>
          <h3>Stats</h3>
          <p>Most activated: {String(snapshotGraph?.most_activated ?? "—")}</p>
          <p>Last bootstrap: {when(snapshotGraph?.last_bootstrap)}</p>
          <p>Types: {byType.map(([t, n]) => `${t} ${n}`).join(", ") || "—"}</p>
        </aside>
      </div>
    </div>
  );
}
