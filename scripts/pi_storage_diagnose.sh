#!/usr/bin/env bash
# Read-only Phase 1 diagnostic block for the Orange Pi.
# Every command in this file only reads; it changes nothing and writes no file.
# Paste this whole block into an SSH session on the Pi (sudo may ask for the Pi password).
set -u
echo "===== lsblk -f ====="
lsblk -f
echo
echo "===== findmnt: drive mounts ====="
findmnt -t ext2,ext3,ext4,vfat,exfat,ntfs,ntfs3,xfs,btrfs,f2fs -o TARGET,SOURCE,FSTYPE,OPTIONS
echo
echo "===== findmnt: CHILLDRIVE target ====="
findmnt --target /mnt/aurora/drives/CHILLDRIVE -o TARGET,SOURCE,FSTYPE,OPTIONS 2>&1 || true
echo
echo "===== df -hT ====="
df -hT
echo
echo "===== kernel log: USB, block, filesystem (this boot) ====="
sudo journalctl -k -b --no-pager | grep -Ei 'usb|mmc|ext4|vfat|exfat|ntfs|i/o error|read-only|remount|over-current|under-voltage|disconnect' | tail -n 60 || true
echo
echo "===== Aurora service user and units ====="
id aurora 2>&1 || true
systemctl show -p User,Group,ExecStart,ActiveState,SubState aurora-api.service
systemctl show -p User,Group,ExecStart,ActiveState,SubState aurora-helper.service
echo
echo "===== permissions ====="
stat -c '%U %G %a %n' /opt/aurora /opt/aurora/backend /var/lib/aurora /mnt/aurora /mnt/aurora/drives 2>&1 || true
stat -c '%U %G %a %n' /mnt/aurora/drives/CHILLDRIVE 2>&1 || true
ls -la /mnt/aurora/drives 2>&1 || true
echo
echo "===== helper self-test (read-only) ====="
sudo /usr/lib/aurora/aurora-helper self-test 2>&1 || true
echo
echo "===== Aurora API log (last 30 storage lines) ====="
sudo journalctl -u aurora-api.service -n 200 --no-pager | grep -Ei 'storage|mount|permission|error|denied' | tail -n 30 || true
echo
echo "===== read-only decisions ====="
findmnt -no OPTIONS /mnt/aurora/drives/CHILLDRIVE 2>/dev/null | grep -qE '(^|,)ro(,|$)' && echo "CHILLDRIVE mount options contain ro" || echo "CHILLDRIVE mount options are not ro (or not mounted)"
echo "Note: this block is read-only. It does not write a test file."
