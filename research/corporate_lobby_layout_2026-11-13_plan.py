import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Circle, FancyArrowPatch
fig, ax = plt.subplots(figsize=(9, 9), dpi=100)
ax.set_xlim(-40, 40); ax.set_ylim(-40, 44); ax.set_aspect("equal"); ax.axis("off")
# flip so the street (+Z) is at the bottom
ax.invert_yaxis()
def R(x0, z0, x1, z1, fc, ec="#333", lw=1, a=1.0, label=None, fs=7, tc="#111"):
    ax.add_patch(Rectangle((x0, z0), x1 - x0, z1 - z0, fc=fc, ec=ec, lw=lw, alpha=a))
    if label: ax.text((x0+x1)/2, (z0+z1)/2, label, ha="center", va="center", fontsize=fs, color=tc)
R(-37.5, -37.5, 37.5, 37.5, "#f4f1ea", lw=2)                       # the 75 m base
R(-12.5, -12.5, 12.5, 12.5, "#d9d4c7", lw=2)                       # tower footprint = secure lift hall
ax.text(-2, -3, "SECURE LIFT HALL\n(today's 25 m lobby,\nre-used)", ha="center", fontsize=7)
R(8, -2.2, 12.5, 2.2, "#555", label="EXPRESS\nLIFT", fs=6, tc="w")
R(-4, -11.5, 4, -9.8, "#777", label="office lifts", fs=6, tc="w")
# wings
R(-37.5, -37.5, 37.5, -12.5, "#ece8f3", label="DEMO THEATER (behind the gates)\nStage & Shows · Light & Holo · Sound demos\nclients see the real product here", fs=7)
R(-37.5, -37.5, 37.5, -33, "#e6e2d8", label="back of house: staff entry, loading, security office", fs=6)
R(-37.5, -12.5, -12.5, 12.5, "#e8eef6", label="WEST WING\nSKY DECK entry + queue\n+ café", fs=7)
R(-37.5, -12.5, -31, 12.5, "#cfdcec")
ax.text(-34.2, 0, "SKY DECK\nlift", ha="center", fontsize=6, rotation=90)
R(12.5, -12.5, 37.5, 12.5, "#efe3e3", label="DEFENSE WING\nown door + escort desk\n+ private lounge\n+ secure lift", fs=7)
R(33, -6, 37.5, -1, "#a33", label="DEF\nlift", fs=6, tc="w")
# public hall
R(-37.5, 12.5, 37.5, 37.5, "#fbf8f0", lw=1.5)
ax.text(-33, 34.5, "PUBLIC HALL (24 m tall)\nmezzanine at +8 m above", fontsize=6.5, color="#555")
# vestibule (compression)
R(-6, 33, 6, 37.5, "#ddd", label="vestibule (low 4.5 m)", fs=6)
ax.annotate("", xy=(0, 33), xytext=(0, 42), arrowprops=dict(arrowstyle="->", lw=2, color="k"))
ax.text(0, 43.3, "MAIN ENTRANCE (street) — 'AURELION' flush on the facade above, canopy BELOW it", ha="center", fontsize=7, weight="bold")
ax.annotate("", xy=(37.5, -3.5), xytext=(41.5, -3.5), arrowprops=dict(arrowstyle="->", lw=1.5, color="#a33"))
ax.annotate("", xy=(-37.5, 0), xytext=(-41.5, 0), arrowprops=dict(arrowstyle="->", lw=1.5, color="#36c"))
# centerpiece
ax.add_patch(Circle((0, 25), 5.0, fc="none", ec="#c9a227", lw=2, ls="--"))
ax.add_patch(Circle((0, 25), 3.2, fc="#fff3c4", ec="#c9a227", lw=2))
ax.text(0, 25, "SONIC-1\nin light beam\n+ rings", ha="center", va="center", fontsize=6.5)
# reception desk (U, base facing street)
ax.plot([-5, -5, 5, 5], [13.2, 16.6, 16.6, 13.2], lw=5, color="#6b5b3e", solid_capstyle="round")
for x in (-3.3, 0, 3.3): ax.plot(x, 17.4, "s", color="#29b", ms=6)
ax.text(0, 18.9, "RECEPTION (3 crystal stations)", ha="center", fontsize=6.5)
R(-11, 12.5, 11, 12.9, "#c9a227")
ax.text(0, 11.7, "BRAND WALL: AURELION in gold, 6–10 m up", ha="center", fontsize=6.5, color="#7a5c00")
# gates
for gx in (-9.5, 9.5):
    for k in range(4): R(gx - 2 + k*1.3, 12.6, gx - 1.8 + k*1.3, 14.0, "#888", ec="#888")
ax.text(-9.5, 15.0, "gates", ha="center", fontsize=6); ax.text(9.5, 15.0, "gates", ha="center", fontsize=6)
# divisions gallery (west wall of hall)
for i in range(5): R(-37.5, 13.5 + i*4.6, -35.5, 17.3 + i*4.6, ["#e55","#c9a227","#2a9","#36c","#a5c"][i])
ax.text(-33, 25, "DIVISIONS\nGALLERY", fontsize=7, rotation=90, va="center")
# client lounge (east side)
R(18, 16, 30, 26, "#f0e6d6", label="CLIENT LOUNGE\nsectional + armchairs", fs=6.5)
R(31, 18, 35.5, 22, "#bfe3f0", label="CASE", fs=6)
R(18, 28, 30, 33, "#f0e6d6", label="coffee bar (stools)", fs=6)
# kiosks
for (x, z, t) in [(-8, 31, "K1"), (8, 31, "K1"), (-15, 15.5, "K2"), (15, 15.5, "K2"), (-24, 22, "K3")]:
    ax.add_patch(Circle((x, z), 0.9, fc="#29b", ec="k")); ax.text(x, z, t, ha="center", va="center", fontsize=5, color="w")
# flow arrows
for path, c in [([(0, 33), (-6, 25), (-3, 18)], "#2a7"), ([(0, 33), (6, 25), (3, 18)], "#2a7")]:
    xs, zs = zip(*path); ax.plot(xs, zs, color=c, lw=1.2, ls=":")
ax.text(-36.5, 39.8, "Top-down, street at the bottom.  K1 directory  K2 gate kiosk  K3 gallery kiosk.  Green dots = client walk.",
        fontsize=6.5, color="#333")
ax.text(-36.5, -39.2, "AURELION TOWER — 75 m base lobby plan (proposal, 11-13).  Grid: metres, tower-local.", fontsize=8, weight="bold")
plt.tight_layout(); plt.savefig("/home/iris/IRIS/research/corporate_lobby_layout_2026-11-13.png", dpi=100)
