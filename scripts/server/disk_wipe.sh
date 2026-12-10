#!/bin/bash
# disk_wipe.sh — wipe a whole disk attached to THIS VM without ever mounting or reading its contents (Zeke 12-06: second-hand drives,
# "don't look, wipe everything"). Refuses unless the disk is EXACTLY the expected size, is not mounted (nor any partition), and is not
# one of this VM's own disks (scsi0/scsi1). Steps: TRIM → zero every block → cmp every block against /dev/zero.
#   disk_wipe.sh <by-id path or /dev/sdX> <expected-bytes>        e.g. disk_wipe.sh /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi6 1000204886016
# Run it detached: scripts/server/bgjob.sh wipe_X /home/iris/IRIS/scripts/server/disk_wipe.sh <dev> <bytes>
set -u
DEV=${1:?device}; WANT=${2:?expected size in bytes}
R=$(readlink -f "$DEV"); SZ=$(sudo -n blockdev --getsize64 "$R") || { echo "ABORT: cannot read size of $R"; exit 1; }
[ "$SZ" = "$WANT" ] || { echo "ABORT: size $SZ ≠ expected $WANT"; exit 1; }
for own in /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi0 /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1; do
  [ "$(readlink -f $own)" = "$R" ] && { echo "ABORT: $R is one of my own disks ($own)"; exit 1; }; done
for p in "$R" "$R"[0-9]*; do [ -e "$p" ] && findmnt -rn -S "$p" >/dev/null && { echo "ABORT: $p is mounted"; exit 1; }; done
echo "target $R ($DEV) $SZ bytes — $(date '+%F %H:%M')"
echo "== 1 TRIM"; sudo -n blkdiscard -f "$R" && echo "trim ok $(date +%H:%M)" || echo "trim not supported (continuing)"
echo "== 2 ZERO every block"; sudo -n dd if=/dev/zero of="$R" bs=16M oflag=direct 2>&1 | grep -E 'copied|No space' | tail -2
sudo -n blockdev --flushbufs "$R"; echo "zero done $(date +%H:%M)"
echo "== 3 VERIFY"; if sudo -n cmp -n "$SZ" "$R" /dev/zero; then echo "VERIFY OK: all $SZ bytes are zero $(date '+%F %H:%M')"; else echo "VERIFY FAILED"; exit 2; fi
