# ASUS TUF A15 FA506QM — Linux live-USB freeze: ranked causes + cheap tests (2026-12-19)

Helper laptopfreeze_1219, research only. Facts I was given (all Zeke's observations): Zorin 17.3 live via Ventoy froze 4×
(default, NVIDIA, nomodeset, on a cooling pad), before network came up; MemTest86+ 9.20 one full pass, 0 errors, never froze
(CPU 90–93 °C); BIOS reset (clock 2021/01/01), Secure Boot + Fast Boot OFF. Planned: pull both SSDs and retry.

**No source found describes this exact model + symptom.** Everything below is from sibling models / same chips, and is ranked
by how well it fits the facts. Treat each as a hypothesis until a test below confirms it.

## Step 0 — make the freeze TELL you where it stops (do this on every test below)
At the boot menu press `e`, find the `linux ... quiet splash ---` line, **delete `quiet splash`**, then Ctrl-X / F10.
The screen now scrolls kernel messages; the **last lines before the freeze name the culprit** (e.g. `mt7921e`, `nvme`,
`amdgpu`, `nouveau`, `ACPI`). A phone photo of the frozen screen is the single most useful artefact.
(With Ventoy: pick the ISO, then if the kernel line isn't editable, use Ventoy's GRUB2 mode — Ctrl-R — which shows the ISO's own GRUB.)

What memtest NOT freezing tells us: memtest runs from firmware with no OS drivers — it never touches the Wi-Fi card, NVMe
drives, NVIDIA/AMD GPU drivers, ACPI tables, or the CPU's deep idle states. So a clean memtest **rules out RAM** (one pass is decent
evidence, not proof) and leaves exactly the things a Linux kernel touches that memtest doesn't. All causes below are consistent with it.
nomodeset ALSO freezing makes the GPU drivers (amdgpu/nouveau) less likely, because nomodeset stops both from taking over the display.

## Ranked causes

### 1. MediaTek MT7921 Wi-Fi card (mt7921e driver) hanging the PCIe bus — most likely
- Evidence: the FA506QM / TUF A15 ships the **MediaTek MT7921** (owners of this model list it and replace it):
  [Intel community — replace MT7921 in TUF A15](https://community.intel.com/t5/Wireless/Want-to-replace-MediaTek-MT7921-WLAN-card-with-Intel-AX210/td-p/1623383),
  [AX210 in TUF A15 with MT7921](https://community.intel.com/t5/Wireless/Compatability-AX210-Asus-TUF-A15-MediaTek-mt7921/td-p/1647140),
  [ROG forum — MT7921 issue on TUF](https://rog-forum.asus.com/t5/tuf-asus-gaming-notebooks/issue-with-mediatek-wi-fi-6-mt7921-wireless-lan-card-on-asus-tuf/td-p/1078115).
  Linux: ASUS TUF owners report whole-system freezes/panics tied to mt7921e, firmware timeouts before the freeze; replies suggest ASPM off
  ([Arch forum thread](https://bbs.archlinux.org/viewtopic.php?id=314198)); [Ubuntu 24.04 kernel 6.8 + MT7921 bug](https://bugs.launchpad.net/bugs/2059744)
  (Zorin 17.3 is Ubuntu-22.04-based on the 6.8 HWE kernel — same kernel family); [kernel bug 217506 "hardware init failed"](https://bugzilla.kernel.org/show_bug.cgi?id=217506);
  [Red Hat bug: MediaTek Wi-Fi hang → reboot on ASUS](https://bugzilla.redhat.com/show_bug.cgi?id=2411854).
- **Fits "froze BEFORE network came up"** — the Wi-Fi driver loads and initialises firmware in exactly that window.
- Cheap test (free): add at the `e` screen: `modprobe.blacklist=mt7921e`  (Wi-Fi gone in the live session; use a phone USB-tether if net is needed).
  Softer variant: `mt7921e.disable_aspm=Y pcie_aspm=off`.
- Pass/fail: boots to desktop and stays up 15+ min ⇒ Wi-Fi card/driver. Still freezes ⇒ not it. With quiet removed, a last line mentioning
  `mt7921e`/`mt76` before the freeze is direct evidence.
- Physical version: unplug the Wi-Fi card's M.2 slot (2 antenna leads + 1 screw) — same answer without software.
- If confirmed: a replacement card (Intel AX200/AX210 is what owners use) costs money — **that purchase is Zeke's call**; first try a newer kernel
  (e.g. a current Fedora/Ubuntu 25.x live ISO), which is free.

### 2. NVMe drive / NVMe power-saving (APST) — the WD SN770 has a known Linux record
- Evidence: [linux-nvme: "WD SN770 nvme controller is down"](https://lists.infradead.org/pipermail/linux-nvme/2023-April/039382.html),
  [linux-nvme: "Western Digital SSD freezes on power saving" (2024)](https://lists.infradead.org/pipermail/linux-nvme/2024-January/044720.html),
  [Arch FS#80163 SN770 controller crash on a Ryzen system](https://bugs.archlinux.org/task/80163) (there `pcie_aspm=off` + APST off did NOT help; a different drive did),
  [Launchpad 1678184 — the long-running APST thread](https://launchpad.net/ubuntu/+source/linux/+bug/1678184/comments/103).
  The old TEAM SSD in slot 2 is an unknown — a dying drive can also stall the kernel's probe.
- Fits: the live ISO probes both drives early in boot (before network). Memtest never touches them.
- Cheap test (free): `nvme_core.default_ps_max_latency_us=0 pcie_aspm=off`. Zeke's planned **pull-both-SSDs** test is the clean version; if it
  then boots, put back ONE drive at a time to name which one.
- Pass/fail: boots with drives out ⇒ a drive (or its power-saving). Freezes with drives out ⇒ not the drives (go to #1/#3).
- Note: pulling both SSDs and booting also removes nothing else, so it cleanly separates #2 from #1 — do the Wi-Fi blacklist on the same boot only
  AFTER the plain no-SSD boot, so the two results don't mix.

### 3. ACPI / firmware after the BIOS reset (and an old BIOS)
- Evidence: other ASUS laptops freeze on live boot unless `acpi=off`
  ([Ubuntu Discourse — Vivobook live freeze](https://discourse.ubuntu.com/t/boot-problem-on-asus-vivobook-15-laptop/80756));
  an ASUS (ROG Strix) whose live sessions crashed across 22.04/24.04/25.10 was fixed by a BIOS update
  ([Ubuntu Discourse](https://discourse.ubuntu.com/t/asus-rog-strix-crash-on-install-dec-2025-asus-laptop-bios-update-github-acpi-sys-dpc-latency-fixed-for-asus-laptops/74992));
  sibling FA706QM shows firmware/EC black-screen-on-boot needing a full power drain
  ([ROG forum FA706QM](https://rog-forum.asus.com/t5/tuf-asus-gaming-notebooks/asus-tuf-a17-fa706qm-random-black-screen-on-boot-windows-amp/td-p/1138352)).
- **Current FA506QM BIOS: version 314 (2023/03/10)**, previous 313 (2022/11/16), per the [ASUS FA506QM BIOS page](https://www.asus.com/supportonly/FA506QM/HelpDesk_BIOS/)
  as summarised by search — I did not open the page itself; check it. Free download.
- Cheap tests (free):
  a) Check the BIOS version on the BIOS main screen; if below 314, flash 314 with **EZ Flash** (BIOS → Advanced → ASUS EZ Flash, file on a FAT32 USB). On AC power only.
  b) EC reset / power drain: charger out, hold power 40 s, charger in, boot.
  c) Set the BIOS clock to today's date (a 2021 clock is harmless for booting, but fixes TLS/certs later).
  d) Diagnostic only: `acpi=off` (laptop will run badly — fans/battery/1 CPU — it's a yes/no probe, not a fix).
- Pass/fail: boots after (a)/(b) ⇒ firmware state. Boots ONLY with `acpi=off` ⇒ ACPI/firmware, BIOS update is the fix.

### 4. CPU deep idle states / IOMMU on Ryzen 5000 (low-medium)
- Evidence: general Ryzen idle-freeze workarounds; I found **no** source tying these to the 5900HX/FA506QM — weak.
- Fits memtest: memtest keeps the CPU busy and never enters the OS idle path.
- Cheap test (free): `idle=nomwait processor.max_cstate=1` ; separately `amd_iommu=off`  (or `iommu=soft`).
- Pass/fail: boots only with these ⇒ power-state/firmware issue (BIOS 314 is the real fix to try next).

### 5. GPU drivers (amdgpu PSR / nouveau on the RTX 3060) (low — nomodeset also froze)
- Evidence: amdgpu PSR/display freezes on Ryzen laptops, worked around with `amdgpu.dcdebugmask=0x10`
  ([Framework forum](https://community.frame.work/t/solved-fedora-ryzen-persistent-infrequent-video-input-freezing/78160));
  [TUF Linux guide suggests nomodeset for graphics hangs](https://asus-tuf-linux.gitbook.io/introduction/troubleshooting/troubleshooting) — already tried, still froze.
- Cheap test: `modprobe.blacklist=nouveau amdgpu.dcdebugmask=0x10` (keep `quiet splash` removed).
- Pass/fail: boots only with this ⇒ display driver. Given nomodeset failed, I expect fail.

### 6. Ventoy itself (low, but free to rule out)
- Evidence: Ventoy boot freezes on laptops fixed by GRUB2 mode (Ctrl-R in Ventoy's menu) or a Ventoy update
  ([Ventoy issue 1515](https://github.com/ventoy/Ventoy/issues/1515), [Ventoy issue 2825](https://github.com/ventoy/Ventoy/issues/2825)).
- Cheap test: Ctrl-R (GRUB2 mode) on the Zorin ISO; or write the ISO directly to a stick with balenaEtcher/Rufus (dd mode); or try a
  different distro ISO (e.g. a current Fedora Workstation live, newer kernel).
- Pass/fail: a plain-written stick boots ⇒ Ventoy. Freezes too ⇒ not Ventoy (and a newer-kernel ISO booting points back at #1/#2 being kernel-fixed).

### 7. Hardware fault on the board / overheating (residual)
- 90–93 °C under memtest is hot for a 5900HX (it throttles ~95 °C) — suggests old thermal paste/dusty fans, but a thermal problem would usually
  show in memtest too, which never froze. If ALL of the above fail — including with both SSDs AND the Wi-Fi card out, `acpi=off`, a plain-written
  stick — the board (or a component the shop's "RAM issue" was really pointing at) is left. Repaste/repair costs are **Zeke's call**.

## Suggested order (cheapest + most informative first)
1. Remove `quiet splash`, boot, photograph the last lines when it freezes. (Often names the cause outright.)
2. Same, plus `modprobe.blacklist=mt7921e nvme_core.default_ps_max_latency_us=0` — one boot tests #1+#2 software-side.
   Boots ⇒ then drop one parameter at a time to see which.
3. Zeke's planned no-SSD boot (then one drive at a time).
4. BIOS version check → EZ Flash 314 if older; EC power drain.
5. `acpi=off` / `idle=nomwait` probes; plain-written stick / newer distro.

Parameters are typed at the GRUB `e` screen on the line starting `linux`, before the `---`; they last for that boot only — nothing is changed permanently.

Sources: links inline above. Search engine summaries were used for some pages; claims marked "per search" were not opened directly.
