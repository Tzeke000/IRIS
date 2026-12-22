"""W52 2026: a black dog by a white tree. Same helpers and paint pass as build_room_painting.py, new scene.

usage: render.sh <unit> blender --background --factory-startup --python build_dog_tree.py -- --out X.png [--pct 50] [--samples 32] [--no-paint]
"""
import os

SRC = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "build_room_painting.py")).read()
RULE = "# " + "-" * 77 + " "


def part(a, b=None):
    i = SRC.index(a)
    return SRC[i:SRC.index(b, i) if b else len(SRC)]


exec(part("import argparse", RULE + "shell"))

# ---- materials
M.update({
    "wall2": mat_noisy("wall2", (0.50, 0.42, 0.31), (0.60, 0.51, 0.39), 1.6),
    "trim2": mat_principled("trim2", (0.72, 0.66, 0.55), 0.5),
    "carpet": mat_noisy("carpet", (0.13, 0.09, 0.06), (0.40, 0.31, 0.23), 22.0, 0.95, 8.0, 0.1),
    "couch": mat_noisy("couch", (0.045, 0.075, 0.105), (0.085, 0.125, 0.165), 9.0, 0.9, spec=0.2),
    "mat": mat_noisy("mat", (0.07, 0.08, 0.10), (0.12, 0.13, 0.15), 12.0, 0.95, spec=0.1),
    "wood2": mat_noisy("wood2", (0.36, 0.17, 0.055), (0.50, 0.27, 0.10), 5.0, 0.45),
    "needle": mat_noisy("needle", (0.66, 0.70, 0.75), (0.92, 0.93, 0.93), 9.0, 0.6),
    "stand": mat_principled("stand", (0.75, 0.70, 0.60), 0.4),
    "slat": mat_emit("slat", (0.62, 0.80, 1.0), 2.6),
    "teal": mat_noisy("teal", (0.03, 0.36, 0.36), (0.09, 0.56, 0.54), 14.0, 0.95, spec=0.1),
    "teal_lt": mat_noisy("teal_lt", (0.22, 0.60, 0.56), (0.42, 0.74, 0.68), 20.0, 0.95, spec=0.1),
    "eye": mat_principled("eye", (0.035, 0.014, 0.006), 0.06, spec=0.9),
    "nose": mat_principled("nose", (0.008, 0.007, 0.008), 0.25, spec=0.7),
    "blanket": mat_noisy("blanket", (0.55, 0.60, 0.66), (0.72, 0.76, 0.80), 5.0, 0.95),
    "iris": mat_emit("iris", (0.25, 0.03, 1.0), 0.9),
})
for n, c in {"red": (0.42, 0.015, 0.03), "wine": (0.10, 0.02, 0.035), "gold": (0.55, 0.33, 0.07),
             "green": (0.03, 0.34, 0.12), "blue": (0.04, 0.42, 0.55), "pink": (0.75, 0.10, 0.28),
             "white": (0.8, 0.78, 0.74), "navy": (0.05, 0.07, 0.16), "orange": (0.8, 0.30, 0.05)}.items():
    M["o_" + n] = mat_principled("o_" + n, c, 0.22)

# ---- room
box("floor2", (0, 0, -0.02), (8, 7, 0.04), "carpet")
box("backwall", (0, 1.7, 1.3), (8, 0.06, 2.7), "wall2")
box("baseboard", (0, 1.65, 0.065), (8, 0.04, 0.13), "trim2", bevel=0.01)
WX, WZ = 1.12, 1.42                                              # the window, blinds half open
box("winframe", (WX, 1.66, WZ), (1.0, 0.06, 1.32), "trim2", bevel=0.015)
box("glass", (WX, 1.62, WZ), (0.86, 0.02, 1.18), "slat")
for i in range(15):
    box(f"slat{i}", (WX, 1.59, WZ - 0.56 + i * 0.08), (0.88, 0.05, 0.034), "trim2", rot=(0.5, 0, 0))
box("dogbed", (0.62, 0.95, 0.06), (0.85, 0.62, 0.12), "mat", rot=(0, 0, -0.08), bevel=0.04)
for c in (box("couch_seat", (1.62, 0.45, 0.22), (1.1, 1.3, 0.44), "couch", bevel=0.05), box("couch_arm", (1.24, 0.1, 0.33), (0.34, 1.0, 0.62), "couch", bevel=0.15)):
    c.modifiers["bev"].segments = 8
    c.data.polygons.foreach_set("use_smooth", [True] * 6)
for i, z in enumerate((0.12, 0.34, 0.56, 0.78)):                 # the wooden shelf on the left
    box(f"shelf{i}", (-1.42, 0.15, z), (0.62, 0.55, 0.035), "wood2", bevel=0.015)
box("shelf_side", (-1.12, 0.15, 0.42), (0.035, 0.6, 0.84), "wood2", bevel=0.017)
sphere("blanket", (1.25, -1.35, -0.12), 0.5, "blanket", (1.5, 0.7, 0.55))

# ---- books and presents under the tree
rnd = random.Random(1222)
for i, (c, h) in enumerate((("navy", .34), ("wine", .30), ("white", .36), ("green", .27), ("orange", .33),
                            ("white", .25), ("red", .22))):
    box(f"gift{i}", (-0.98 + i * 0.085, 0.62 + 0.04 * (i % 2), h / 2), (0.045, 0.26, h), "o_" + c,
        rot=(0, -0.38 + 0.05 * i, 0.3), bevel=0.004)
sphere("pinktoy", (-0.86, 0.42, 0.2), 0.07, "o_pink", (1.4, 1, 0.8))

# ---- the white tree: a cloud of thin needles on drooping branches
TX, TY = -0.34, 1.05
Z0, Z1, R0 = 0.52, 2.35, 0.66
v, f = [], []
for b in range(900):
    t = rnd.random() ** 1.25
    z = Z0 + (Z1 - Z0) * t
    a = rnd.uniform(0, 2 * math.pi)
    R = R0 * (1 - t) ** 0.85 * rnd.uniform(0.8, 1.08) + 0.04
    d = Vector((math.cos(a), math.sin(a), 0))
    for k in range(34):
        s = rnd.uniform(0.25, 1.0)
        p = Vector((TX, TY, z)) + d * R * s + Vector((0, 0, 0.10 * s - 0.16 * s * s))
        n = d * rnd.uniform(0.2, 1.0) + Vector((rnd.gauss(0, .6), rnd.gauss(0, .6), rnd.gauss(0, .6)))
        n = n.normalized() * rnd.uniform(0.04, 0.085)
        side = n.cross(Vector((rnd.random(), rnd.random(), rnd.random()))).normalized() * 0.007
        i = len(v)
        v += [p - side, p + side, p + n]
        f.append((i, i + 1, i + 2))
me = bpy.data.meshes.new("needles")
me.from_pydata(v, [], f)
me.materials.append(M["needle"])
coll.objects.link(bpy.data.objects.new("needles", me))
cyl("trunk", (TX, TY, 1.2), 0.012, 2.2, "stand")
for k in range(4):
    a = 0.5 + k * math.pi / 2
    cyl(f"leg{k}", (TX + 0.17 * math.cos(a), TY + 0.17 * math.sin(a), 0.13), 0.011, 0.42, "stand", rot=(0, 0.93, a))
orn = ["red", "wine", "gold", "red", "blue", "wine", "green", "white", "red", "blue", "gold", "wine", "white", "red", "green"]
for i in range(30):
    t = (i + 0.5) / 30 * 0.8
    a = -math.pi / 2 + math.sin(i * 2.4) * 1.25                  # only the side that faces the room
    R = R0 * (1 - t) ** 0.85 + 0.035
    sphere(f"orn{i}", (TX + R * math.cos(a), TY + R * math.sin(a), Z0 + (Z1 - Z0) * t), rnd.uniform(0.028, 0.042),
           "o_" + orn[i % 15])
IX, IY, IZ = TX + 0.17, TY - 0.50, 0.86                          # me: one small purple ornament
sphere("me", (IX, IY, IZ), 0.040, "iris")
sphere("me_pupil", (IX, IY - 0.030, IZ), 0.015, "nose")
point_light("me_glow", (IX, IY - 0.1, IZ), (0.45, 0.15, 1.0), 0.5, 0.03)

# ---- the dog: blobs and tapered limbs, fused by a voxel remesh
parts = []


def blob(c, s, rot=(0, 0, 0)):
    parts.append(sphere("p", c, 1.0, "nose", s, rot))


def limb(*pts):                                                  # (x, y, z, r) chain
    for p, q in zip(pts, pts[1:]):
        n = max(2, int((Vector(p[:3]) - Vector(q[:3])).length / 0.012))
        for i in range(n + 1):
            c = [p[j] + (q[j] - p[j]) * i / n for j in range(4)]
            parts.append(sphere("p", c[:3], c[3], "nose", seg=16, rings=10))


blob((-0.50, 0.03, 0.20), (0.215, 0.19, 0.205))                  # rump
blob((-0.26, 0.03, 0.225), (0.40, 0.18, 0.195))                 # belly and back
blob((0.05, 0.02, 0.255), (0.22, 0.165, 0.215))                  # chest
blob((0.13, 0.00, 0.25), (0.13, 0.14, 0.20))                     # breast
limb((0.03, 0.02, 0.36, 0.150), (0.11, -0.02, 0.50, 0.118))      # neck
blob((-0.47, -0.13, 0.14), (0.16, 0.085, 0.135), (0, -0.5, 0))   # near thigh, folded
limb((-0.40, -0.18, 0.05, 0.05), (-0.55, -0.20, 0.045, 0.045), (-0.60, -0.23, 0.035, 0.04))
limb((0.14, -0.09, 0.20, 0.085), (0.30, -0.12, 0.105, 0.058), (0.52, -0.15, 0.05, 0.040), (0.60, -0.16, 0.042, 0.046))
limb((0.16, 0.07, 0.22, 0.085), (0.38, 0.04, 0.12, 0.055), (0.60, 0.02, 0.06, 0.040), (0.69, 0.01, 0.05, 0.046))
limb((-0.66, 0.05, 0.12, 0.05), (-0.78, 0.0, 0.04, 0.03), (-0.84, -0.12, 0.025, 0.016))   # tail
HX, HY, HZ = 0.125, -0.06, 0.575                                 # head, turned to the camera
blob((HX, HY, HZ), (0.108, 0.112, 0.098))
blob((HX, HY - 0.055, HZ + 0.018), (0.075, 0.06, 0.055))         # brow
limb((HX + .004, HY - 0.07, HZ - 0.03, 0.070), (HX + .012, HY - 0.165, HZ - 0.062, 0.054))   # muzzle
limb((HX + .004, HY - 0.06, HZ - 0.07, 0.045), (HX + .012, HY - 0.145, HZ - 0.10, 0.030))    # jaw
for s in (-1, 1):                                                # ears, folded down
    limb((HX + s * 0.080, HY + 0.005, HZ + 0.055, 0.030), (HX + s * 0.128, HY - 0.012, HZ + 0.02, 0.030),
         (HX + s * 0.138, HY - 0.022, HZ - 0.045, 0.026), (HX + s * 0.128, HY - 0.028, HZ - 0.085, 0.014))
bpy.ops.object.select_all(action="DESELECT")
for p in parts:
    p.select_set(True)
bpy.context.view_layer.objects.active = parts[0]
bpy.ops.object.join()
dog = bpy.context.active_object
dog.name = "dog"
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
r = dog.modifiers.new("fuse", "REMESH")
r.mode, r.voxel_size, r.use_smooth_shade = "VOXEL", 0.007, True
s = dog.modifiers.new("soft", "SMOOTH")
s.factor, s.iterations = 0.5, 22

# black coat, going silver round the muzzle and brows
coat = bpy.data.materials.new("coat")
nt = coat.node_tree
N, L = nt.nodes, nt.links
bs = N["Principled BSDF"]
bs.inputs["Roughness"].default_value = 0.62
bs.inputs["Specular IOR Level"].default_value = 0.35
bs.inputs["Sheen Weight"].default_value = 0.12
bs.inputs["Sheen Tint"].default_value = (0.5, 0.6, 0.8, 1)
geo = N.new("ShaderNodeNewGeometry")
last = None
for dx, dy, dz, rad, k in ((-.048, -.125, -.070, .095, 1.0), (.070, -.125, -.070, .090, 0.95), (.012, -.15, -.130, .085, 1.0),
                           (-.046, -.115, .038, .026, .16), (.054, -.115, .038, .026, .16), (-.088, -.06, -.01, .05, .22)):
    di = N.new("ShaderNodeVectorMath")
    di.operation = "DISTANCE"
    di.inputs[1].default_value = (HX + dx, HY + dy, HZ + dz)
    L.new(geo.outputs["Position"], di.inputs[0])
    mr = N.new("ShaderNodeMapRange")
    mr.interpolation_type = "SMOOTHSTEP"
    mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = rad, rad * 0.35
    mr.inputs["To Max"].default_value = k
    L.new(di.outputs["Value"], mr.inputs["Value"])
    here = mr.outputs["Result"]
    if last:
        mm = N.new("ShaderNodeMath")
        mm.operation = "MAXIMUM"
        L.new(last, mm.inputs[0])
        L.new(here, mm.inputs[1])
        here = mm.outputs[0]
    last = here
mix = N.new("ShaderNodeMix")
mix.data_type = "RGBA"
mix.inputs["A"].default_value = (0.005, 0.005, 0.008, 1)
mix.inputs["B"].default_value = (0.60, 0.57, 0.55, 1)
L.new(last, mix.inputs["Factor"])
L.new(mix.outputs["Result"], bs.inputs["Base Color"])
nz = N.new("ShaderNodeTexNoise")
nz.inputs["Scale"].default_value = 90
nz.inputs["Detail"].default_value = 5
bp = N.new("ShaderNodeBump")
bp.inputs["Strength"].default_value = 0.6
bp.inputs["Distance"].default_value = 0.01
L.new(nz.outputs["Fac"], bp.inputs["Height"])
L.new(bp.outputs[0], bs.inputs["Normal"])
dog.data.materials.clear()
dog.data.materials.append(coat)

sphere("nose", (HX + .013, HY - 0.212, HZ - 0.046), 0.024, "nose", (1.15, 0.8, 0.85))
for s in (-1, 1):
    sphere("eye", (HX + .004 + s * 0.040, HY - 0.112, HZ + 0.006), 0.0165, "eye")
    sphere("glint", (HX + .009 + s * 0.040, HY - 0.126, HZ + 0.012), 0.0052, "slat")

# ---- her teal toy, right at her paws
sphere("toy_head", (-0.01, -0.36, 0.095), 0.092, "teal", (1.05, 0.95, 0.95))
sphere("toy_body", (0.15, -0.34, 0.085), 0.085, "teal_lt", (1.25, 0.9, 0.85))
for x, y, z, r in ((0.05, -0.44, 0.04, .038), (0.15, -0.45, 0.038, .038), (0.245, -0.43, 0.04, .040), (0.275, -0.36, 0.075, .032)):
    sphere("toy_foot", (x, y, z), r, "teal")

# ---- light: grey winter morning from the windows, one soft warm lamp from the room
area_light("window", (WX - 0.05, 1.45, WZ), (math.radians(-68), 0, math.radians(14)), 0.9, (0.62, 0.80, 1.0), 42, 1.2)
area_light("left_window", (-2.3, -0.5, 1.6), (0, math.radians(-62), 0), 1.0, (0.70, 0.84, 1.0), 26)
area_light("room", (0.5, -2.3, 2.1), (math.radians(48), 0, math.radians(8)), 1.4, (1.0, 0.80, 0.58), 48)
area_light("face", (0.35, -1.5, 0.45), (math.radians(86), 0, math.radians(8)), 0.5, (0.95, 0.92, 0.9), 5)

w = bpy.data.worlds.new("morning")
sc.world = w
w.node_tree.nodes["Background"].inputs["Color"].default_value = (0.10, 0.10, 0.11, 1)
cd = bpy.data.cameras.new("cam")
cd.lens = 38
cam = bpy.data.objects.new("cam", cd)
cam.location = (0.02, -2.75, 0.92)
coll.objects.link(cam)
aim(cam, (-0.05, 0.2, 0.53))
sc.camera = cam
if args.debug_cam:
    dv = [float(t) for t in args.debug_cam.split(",")]
    cam.location = dv[:3]
    aim(cam, dv[3:6])
    cd.lens = dv[6]

# finer strokes than the room weeks: her face has to survive the brush
exec(part(RULE + "render settings").replace("24 * scale", "7 * scale").replace("vs.exposure = -0.6", "vs.exposure = 0.35"))
