# Recovery, backup and uninstall

Aurora never rewrites boot media or the base OS. Recovery is therefore a
matter of restoring Aurora data, not reinstalling Armbian.

## What to keep

| Item | Default location | Why |
| --- | --- | --- |
| SQLite database | `/var/lib/aurora/aurora.db` | Users, settings, approvals, jobs, audit, notifications |
| Vault library | `/var/lib/aurora/library` | User files stored locally |
| Backup archives | `/var/lib/aurora/backups` (and chosen destinations) | Restorable copies |
| Wallpapers | `/var/lib/aurora/wallpapers` | Uploaded appearance assets |
| Configuration export | downloaded JSON | Settings, policy, automation and backup metadata |
| Logs | `/var/lib/aurora/logs/aurora.log` | Diagnosis (redacted) |

Keep at least one verified archive on a **different disk** from the library.
A backup on the same failing disk is not disaster protection.

## Create a backup

Use **Backup Centre → New archive**, or a scheduled **Automation** rule. Each
job records label, roots, destination, timestamps, file count, size and result.
Verify archives from the list; verification recomputes SHA-256, checks the
manifest and counts readable entries.

The archive is a gzip-compressed tar with a JSON manifest. Excluded by default:
the trash, temporary upload files, Aurora's own archives, `node_modules`,
caches, and configured exclusions.

## Restore files

1. Open **Backup Centre** and choose **Restore** on a verified archive.
2. Review the preview: it lists intended paths, destination and any conflict.
   The server issues a short-lived confirmation token.
3. Confirm. Aurora verifies the checksum again, validates archive members, and
   extracts into `library/Restores/<label>-<timestamp>`. It does not overwrite
   your current files.
4. Move what you need from the restore folder using the Vault.

If the preview reports a missing archive, the file was deleted or the
destination is offline. Restore from another copy.

## Recover the whole instance

On a replacement or repaired installation:

```bash
# 1. Stop Aurora
sudo systemctl stop aurora-api

# 2. Preserve the existing data directory
sudo mv /var/lib/aurora /var/lib/aurora.before-restore

# 3. Recreate the directory and restore the DB and library
sudo install -d -o aurora -g aurora -m 0750 /var/lib/aurora
sudo install -d -o aurora -g aurora -m 0750 /var/lib/aurora/library
sudo cp /path/to/recovered/aurora.db /var/lib/aurora/aurora.db
sudo cp -a /path/to/recovered/library/. /var/lib/aurora/library/
sudo cp -a /path/to/recovered/wallpapers /var/lib/aurora/ 2>/dev/null || true
sudo chown -R aurora:aurora /var/lib/aurora

# 4. Start and open the dashboard
sudo systemctl start aurora-api
```

If the database is lost but files survive, install Aurora fresh, copy the
library files into the new library and re-approve volumes using the exported
policy. There is no login to restore: the config export contains no
credentials, because the build has none.

## Recover a single volume

If an external volume is missing:

1. Reconnect the drive physically. Aurora refreshes discovery on the Storage
   page (and every few seconds).
2. Confirm the stable identity matches the approval. If it does not, the
   device is treated as unknown and stays unmounted.
3. Mount manually. Aurora does not force-mount a busy or damaged filesystem.
4. If the filesystem itself is damaged, Aurora will not repair it. Use a
   separate, explicit recovery procedure on a copy; destructive `fsck` is not
   exposed by Aurora.

## A drive will not mount

Aurora refuses a mount point that already contains something, and that refusal
is deliberate: it never mounts over data and never deletes anything to make
room. Read the message in Storage first, then look at the mount point it names:

```bash
ls -la /mnt/aurora/drives/
findmnt --recursive /mnt/aurora/drives
```

A drive left behind by an older build may still be mounted under
`/var/lib/aurora/mnt` instead. Unmount it once (`sudo umount /var/lib/aurora/mnt/*`)
and mount it again from Storage so it lands in the current root.

- **`findmnt` shows the drive mounted there while Storage says it is
  unmounted.** The helper is running inside its own mount namespace, so its
  mounts are real but private to it and nothing else can use the drive. The
  unit must not carry `ProtectSystem=`, `ProtectHome=`, `PrivateTmp=`,
  `ProtectKernelTunables=` or `ProtectControlGroups=`. One command says which
  it is:

  ```bash
  sudo /usr/lib/aurora/aurora-helper self-test
  ```

  It ends with `mount namespace: host (shared with PID 1)` when all is well, and
  `PRIVATE` when not. Then compare
  `systemctl cat aurora-helper` with `deploy/aurora-helper.service`, reinstall
  with `sudo deploy/install.sh`, and then `sudo systemctl restart
  aurora-helper`. The restart is what clears it: the namespace disappears with
  the process, taking the stale mount with it.
- **The directory holds ordinary files.** They were written while the drive was
  not mounted — for example by a copy that ran with no volume attached. Move
  them to a place you choose, then mount again. Aurora will not remove them for
  you.

## Database integrity

SQLite runs in WAL mode with foreign keys enabled. To check integrity while
Aurora is stopped:

```bash
sqlite3 /var/lib/aurora/aurora.db 'PRAGMA integrity_check;'
```

A backup of the database can be taken consistently while the service is running:

```bash
sqlite3 /var/lib/aurora/aurora.db ".backup '/var/lib/aurora/aurora-backup.db'"
```

Do not copy the live `.db` file alone while writes are in progress; include the
`-wal` and `-shm` files or use `.backup`.

## No account to reset

This build has no login, so there is no password or session to recover. Open
`http://<device-ip>:8788/` and continue. Access is limited by the network, not
by an account: see [security.md](security.md).

## Roll back an application update

Aurora does not advertise automatic rollback. Keep the previous checkout or a
tagged copy, then reinstall it with `deploy/install.sh`. Data in
`/var/lib/aurora` is preserved. If a migration has already run, restoring an
older database copy may be required; migrations are forward-only by design.

## Uninstall

```bash
sudo systemctl disable --now aurora-api aurora-helper
sudo rm -rf /opt/aurora /usr/lib/aurora
sudo rm -f /etc/systemd/system/aurora-api.service /etc/systemd/system/aurora-helper.service
sudo systemctl daemon-reload
```

**Do not delete `/var/lib/aurora` unless you intend to lose your files,
backups, settings and audit history.** Move it to a safe location first. Remove
the `aurora` user only after confirming nothing you need is owned by it:

```bash
sudo userdel aurora   # optional; leaves /var/lib/aurora ownership orphaned
```

Aurora never modified partitions or boot configuration, so no boot repair is
needed after uninstall.
