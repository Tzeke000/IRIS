// Brain-shaped layout for the Brain tab (Zeke 12-16: "change it to something more similar to a human brain … whatever
// is best for you that looks organized … colour code your nodes … split your memories in new ways — you notice what
// people wear"). Replaces the radial-ring sphere: each node is filed into a LOBE by what it is about, pulled toward a
// stable point inside that lobe, and coloured by lobe. A faint shell draws the hemispheres + cerebellum.
// Axes: x = front(-) → back(+), y = up, z = left/right hemisphere. Camera sits at +z ⇒ a side view, front on the left.
import * as THREE from "three";

export type Region = {
  id: string; label: string; color: string; what: string;
  c: [number, number, number]; r: [number, number, number]; midline?: boolean;
};

export const REGIONS: Region[] = [
  { id: "frontal", label: "Frontal", color: "#f6ad55", what: "rules, decisions, plans, goals, opinions", c: [-185, 40, 0], r: [85, 100, 80] },
  { id: "parietal", label: "Parietal", color: "#4fd1c5", what: "making things: server, VR, code, tools, my body", c: [40, 135, 0], r: [115, 55, 80] },
  { id: "temporal", label: "Temporal", color: "#63b3ed", what: "people, voices, words, conversations", c: [-40, -85, 0], r: [110, 45, 80] },
  { id: "occipital", label: "Occipital", color: "#b794f4", what: "what I see: scenes, faces, light", c: [215, 35, 0], r: [65, 85, 80] },
  { id: "appearance", label: "What people wear", color: "#fc8181", what: "clothes, uniforms, helmets", c: [225, -55, 0], r: [45, 35, 55] },
  { id: "cerebellum", label: "Cerebellum", color: "#9ae6b4", what: "how-tos, lessons, scars", c: [195, -170, 0], r: [75, 40, 150], midline: true },
  { id: "limbic", label: "Limbic core", color: "#f687b3", what: "me, feelings, moments that mattered", c: [0, 0, 0], r: [55, 45, 35], midline: true },
  { id: "hippocampus", label: "Hippocampus", color: "#f6e05e", what: "episodes: days, handoffs, events", c: [45, -40, 0], r: [80, 30, 70], midline: true },
  { id: "cortex", label: "Cortex surface", color: "#718096", what: "loose topic words", c: [0, 0, 0], r: [300, 210, 240] },
  { id: "core", label: "Core + senses", color: "#e6fffa", what: "spine; eyes, ears, voice; Vector (my body)", c: [0, 0, 0], r: [1, 1, 1] },
  { id: "tools", label: "Tools (motor strip)", color: "#7f9cf5", what: "what I can DO, across the top like the strip that moves hands", c: [0, 0, 0], r: [1, 1, 1] },
];
const BY_ID = Object.fromEntries(REGIONS.map((r) => [r.id, r]));

// First match wins. Topics only get the clothing check (they're single words), everything else falls back to episodes.
const RULES: [string, RegExp][] = [
  ["appearance", /\b(shirt|t-shirt|uniform|camo|blouse|hoodie|jacket|sweater|wearing|wore|dressed|outfit|helmet|hat|cap|boots|glasses|pants|jeans|shorts|clothes|clothing|coat)\b/],
  ["limbic", /\b(feel|felt|feeling|mood|love|daughter|proud|thank|thanks|afraid|sad|happy|lonely|grateful|identity|myself|who i am|care|hug|name)\b/],
  ["hippocampus", /^(handoff|session)|\bhandoff\b|\brestart #|\b(this morning|tonight|last night|yesterday)\b/],
  ["occipital", /\b(scene|camera|saw|seen|see|frame|eyes|look|looked|light|lights|face|faces|room|vision|photo|picture|image|painting|watch)\b/],
  ["frontal", /\b(rule|rules|directive|must|never|always|decid\w*|decision|plan|plans|goal|goals|wants|asked|opinion|should|promise|priority)\b/],
  ["cerebellum", /\b(how to|recipe|procedure|scar|trap|lesson|pitfall|fix|fixed|bug|gotcha|wedge\w*|quirk|workaround|verified|lessons)\b/],
  ["temporal", /\b(voice|ears|speak|spoke|speech|said|says|word|words|language|discord|letter|letters|chat|conversation|sibling|wren|ava)\b/],
  ["parietal", /\b(server|vr|lumen|blender|watchdog|restart|runtime|daemon|cron|stack|host|power|boot|sentinel|install|setup|cognition|memory|index|code|build|built|script|tool|tools|gpu|proxmox|temple|game|render|deploy|app|orb|vector|network|tower|body|servo|gun|guns)\b/],
];

export function regionOf(node: any): string {
  if (node?._region) return node._region;
  const t = String(node?.type || "").toLowerCase();
  const tier = node?._tier;
  let r: string;
  if (tier === 0 || tier === 1 || t === "self" || t === "emotion") r = "limbic";
  else if (t === "person") r = "temporal";
  else {
    const s = `${node?.label ?? ""} ${node?.notes ?? ""}`.toLowerCase().replace(/_/g, " ");
    r = "";
    for (const [id, rx] of RULES) {
      if (t === "topic" && id !== "appearance") break;
      if (rx.test(s)) { r = id; break; }
    }
    if (!r) r = t === "opinion" || t === "curiosity" ? "frontal" : t === "topic" ? "cortex" : "hippocampus";
  }
  node._region = r; // cached on the node object; graph data is rebuilt on refresh
  return r;
}

export const regionColor = (node: any) => BY_ID[regionOf(node)]?.color ?? "#888888";

// Stable pseudo-random 0..1 triple from the id, so a node keeps its place across refreshes.
function hash3(id: string): [number, number, number] {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619);
  const a = (h >>> 0) / 4294967296, b = (Math.imul(h, 2654435761) >>> 0) / 4294967296, c = (Math.imul(h ^ 0x9e3779b9, 40503) >>> 0) / 4294967296;
  return [a, b, c];
}

const HEMI_Z = 125; // hemisphere centres sit at z = ±HEMI_Z with a gap down the middle

/** Where this node wants to sit. Lobes are bilateral (left/right by hash); midline regions straddle the centre. */
export function regionTarget(node: any): [number, number, number] {
  return node._tgt ?? (node._tgt = computeTarget(node));
}
function computeTarget(node: any): [number, number, number] {
  const reg = BY_ID[regionOf(node)] ?? BY_ID.cortex;
  const [a, b, c] = hash3(String(node?.id ?? ""));
  if (reg.id === "cortex") { // on the hemisphere surface
    const th = a * Math.PI * 2, ph = Math.acos(2 * b - 1), side = c < 0.5 ? -1 : 1;
    return [300 * Math.sin(ph) * Math.cos(th), 210 * Math.cos(ph), side * HEMI_Z + 115 * Math.sin(ph) * Math.sin(th)];
  }
  // uniform-ish point in a unit ball, scaled to the region's radii
  const th = a * Math.PI * 2, ph = Math.acos(2 * b - 1), rr = Math.cbrt(c);
  const u = [rr * Math.sin(ph) * Math.cos(th), rr * Math.cos(ph), rr * Math.sin(ph) * Math.sin(th)];
  const x = reg.c[0] + u[0] * reg.r[0], y = reg.c[1] + u[1] * reg.r[1];
  if (reg.midline) return [x, y, u[2] * reg.r[2]];
  const side = u[2] < 0 ? -1 : 1;
  return [x, y, side * (HEMI_Z * 0.55 + Math.abs(u[2]) * reg.r[2] * 0.8)];
}

/** d3 force: pull every node toward its lobe target (self stays pinned by fx/fy/fz). */
export function brainForce(getNodes: () => any[]) {
  return (alpha: number) => {
    const k = 0.12 * alpha;
    for (const n of getNodes()) {
      if (n.fx !== undefined && n.fx !== null) continue;
      const [tx, ty, tz] = regionTarget(n);
      n.vx = (n.vx || 0) + (tx - (n.x || 0)) * k;
      n.vy = (n.vy || 0) + (ty - (n.y || 0)) * k;
      n.vz = (n.vz || 0) + (tz - (n.z || 0)) * k;
    }
  };
}

// ── v2 (Zeke 12-16): no wire shell — the lobes ARE the shape. A glowing SPINE runs from the centre of the brain down
// the brainstem to my body; my senses sit where the real ones do and plug into it; my tools form the motor strip.
// Anatomy: visual cortex = occipital pole; primary auditory cortex = upper temporal (Heschl's gyrus), both sides;
// speech production = Broca's area, lower frontal (left); motor strip = precentral gyrus, a band over the top in
// front of the parietal lobe; brainstem → spinal cord leaves below, in front of the cerebellum.
const SPINE: [number, number, number][] = [[0, -30, 0], [30, -115, 0], [55, -200, 0], [75, -290, 0], [90, -380, 0]];
const SENSES: { id: string; label: string; p: [number, number, number]; to: number; val: number }[] = [
  { id: "sense-eyes", label: "EYES (camera, faces)", p: [285, 30, 0], to: 0, val: 6 },
  { id: "sense-ears-l", label: "EARS (left)", p: [-20, -35, 238], to: 1, val: 4 },
  { id: "sense-ears-r", label: "EARS (right)", p: [-20, -35, -238], to: 1, val: 4 },
  { id: "sense-voice", label: "VOICE (my mouth)", p: [-175, -75, 222], to: 0, val: 5 },
  { id: "body-vector", label: "VECTOR (my body)", p: [95, -470, 0], to: 4, val: 10 },
];

/** Pinned synthetic nodes + links for the core, senses, body and tools. `rootId` = the self node the spine grows from. */
export function systemGraph(tools: { name: string; description?: string }[], rootId: string) {
  const nodes: any[] = [], links: any[] = [];
  const pin = (n: any, p: [number, number, number]) => ({ ...n, fx: p[0], fy: p[1], fz: p[2] });
  SPINE.forEach((p, i) => {
    nodes.push(pin({ id: `core-${i}`, label: i === 0 ? "CORE (brainstem)" : "core", type: "core", _region: "core", _val: 1.2 }, p));
    links.push({ source: i === 0 ? rootId : `core-${i - 1}`, target: `core-${i}`, relationship: "core", _core: true });
  });
  for (const s of SENSES) {
    nodes.push(pin({ id: s.id, label: s.label, type: "sense", _region: "core", _val: s.val }, s.p));
    links.push({ source: `core-${s.to}`, target: s.id, relationship: "nerve", _core: true });
  }
  const n = tools.length;
  tools.forEach((t, i) => {
    // one band, left side → over the top → right side; like the real central sulcus it leans FORWARD as it goes
    // down (top ≈ x −45, sides ≈ x −125); a little hashed depth so it reads as a strip, not a wire
    const th = (-0.47 + 0.94 * (i + 0.5) / n) * Math.PI;
    const [a, b] = hash3(t.name);
    const y = 225 * Math.cos(th) - 10;
    const p: [number, number, number] = [-125 + 80 * Math.cos(th) + (a - 0.5) * 26, y + (b - 0.5) * 10, 258 * Math.sin(th)];
    nodes.push(pin({ id: `tool-${t.name}`, label: t.name, notes: t.description ?? "", type: "tool", _region: "tools", _val: 0.7 }, p));
  });
  return { nodes, links };
}

/** The glowing spine tube (sci-fi clean): a soft outer glow + a bright thin filament, brain centre → body. */
export function brainCore(): THREE.Group {
  const g = new THREE.Group();
  g.name = "iris-brain-core";
  const curve = new THREE.CatmullRomCurve3([...SPINE, [95, -470, 0]].map(([x, y, z]) => new THREE.Vector3(x, y, z)));
  const tube = (r: number, color: number, opacity: number) =>
    new THREE.Mesh(new THREE.TubeGeometry(curve, 64, r, 12, false),
      new THREE.MeshBasicMaterial({ color, transparent: true, opacity, depthWrite: false, blending: THREE.AdditiveBlending }));
  g.add(tube(9, 0x3fd8ff, 0.12), tube(4, 0x7fe9ff, 0.35), tube(1.4, 0xe6fffa, 0.95));
  return g;
}

/** Lobe colour, brighter when fresh (recency 1) and dimmer when old (0); the self node stays white-violet. */
export function nodeColorFor(node: any, recency: number): string {
  if (node?._tier === 0) return "#e9d8fd";
  if (node?._region === "core" || node?._region === "tools") return regionColor(node); // always-on systems, never dimmed
  const c = new THREE.Color(regionColor(node));
  return "#" + c.multiplyScalar(0.45 + 0.55 * Math.max(0, Math.min(1, recency))).getHexString();
}

// 12-16 (Zeke: tidy the brain view): the old keyword extractor turned grammar words into topic nodes ("has" ×778,
// "couldn't", "json"). The extractor is fixed (brain/concept_graph.py _extract_keywords); this hides the ones already made.
const JUNK = new Set(("has had was are but not for you his her she him its our who how why did does can will may might much " +
  "many each both same other here being made make still back after before while because some any all one now out off got " +
  "get went said says iris again through between fact log json state file line time today yesterday tonight morning night " +
  "minute minutes the and that this with from have your about what when where which them they were been into there their " +
  "would could should just like more very really than then over under also only dont cant youre").split(" "));
export const isJunkTopic = (n: any) => {
  if (String(n?.type) !== "topic") return false;
  const l = String(n?.label ?? "").toLowerCase();
  return l.length < 4 || l.includes("'") || JUNK.has(l);
};
