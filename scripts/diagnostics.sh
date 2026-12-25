#!/usr/bin/env bash
# Read-only Aurora compatibility inventory.
#
# This script changes nothing: no mounts, no package installs, no partition or
# boot changes. It collects what Aurora needs to know before installation.
set -uo pipefail

section() { printf '\n=== %s ===\n' "$*"; }

section "Operating system"
cat /etc/os-release 2>/dev/null || echo "os-release unavailable"
uname -a
printf 'Architecture: '; dpkg --print-architecture 2>/dev/null || uname -m

section "Memory and CPU"
grep -E 'MemTotal|MemAvailable|SwapTotal' /proc/meminfo 2>/dev/null || true
nproc 2>/dev/null || true
printf 'Model: '; tr -d '\0' </proc/device-tree/model 2>/dev/null || echo "not exposed"

section "Storage utilities"
for tool in lsblk blkid findmnt mount umount udisksctl eject smartctl; do
  if command -v "$tool" >/dev/null 2>&1; then
    printf '%-12s %s\n' "$tool" "$(command -v "$tool")"
  else
    printf '%-12s MISSING\n' "$tool"
  fi
done

section "Block devices (read-only)"
if command -v lsblk >/dev/null 2>&1; then
  lsblk -o NAME,PATH,TYPE,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS,TRAN 2>/dev/null || true
else
  echo "lsblk unavailable"
fi

section "Filesystem support"
grep -E 'ext4|btrfs|xfs|vfat|exfat|ntfs|f2fs|squashfs|iso9660' /proc/filesystems 2>/dev/null || true

section "Sensors"
for zone in /sys/class/thermal/thermal_zone*; do
  [ -d "$zone" ] || continue
  printf '%s: ' "$zone"
  cat "$zone/type" 2>/dev/null | tr -d '\n'
  printf ' = '
  awk '{printf "%.1f C\n", $1/1000}' "$zone/temp" 2>/dev/null || echo "unavailable"
done

section "Services and tools"
for tool in systemctl journalctl apt-get dpkg-query tar python3 node npm curl; do
  if command -v "$tool" >/dev/null 2>&1; then
    printf '%-12s %s\n' "$tool" "$(command -v "$tool")"
  else
    printf '%-12s MISSING\n' "$tool"
  fi
done
python3 --version 2>/dev/null || true
node --version 2>/dev/null || true

section "Network (read-only)"
ip -brief address 2>/dev/null || true
hostname -I 2>/dev/null || true
if command -v ss >/dev/null 2>&1; then
  ss -lntp 2>/dev/null | head -30 || true
fi

section "Existing Aurora installation"
systemctl is-active aurora-api.service 2>/dev/null || echo "aurora-api not active"
systemctl is-active aurora-helper.service 2>/dev/null || echo "aurora-helper not active"
ls -la /var/lib/aurora 2>/dev/null | head -20 || echo "/var/lib/aurora not present"

printf '\nInventory complete. No changes were made.\n'
