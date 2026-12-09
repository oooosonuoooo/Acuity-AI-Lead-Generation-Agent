# Backup and Recovery Guide

## Creating Verified Backups
Run:
```bash
acuity-backup
```
or trigger **Create Consistent SQLite Backup** in **15. System Health**.
- Uses SQLite Online Backup API (`sqlite3.Connection.backup`) so active WAL transactions remain 100% consistent.
- Runs `PRAGMA integrity_check` immediately on the backup `.db` file.
- Packages `acuity_leads_*.db`, `config/localities.json`, `config/services.yaml`, `config/settings.yaml`, and `.env` into `backups/acuity_backup_YYYYMMDD_HHMMSS.tar.gz` (`chmod 600`).
- Automatically prunes old backups beyond `ACUITY_BACKUP_RETENTION_COUNT` (default 14).

## Restoring from Backup
```bash
./scripts/restore.sh backups/acuity_leads_scheduled_YYYYMMDD_HHMMSS.db
```
1. Verifies backup SQLite integrity before making changes.
2. Stops `acuity-web` and `acuity-scheduler`.
3. Snapshots the current database (`pre_restore`).
4. Restores the backup cleanly, removes stale `-wal`/`-shm` sidecars, runs `init-db`, and restarts services.

**Security Note**: Backups contain live commercial lead data and `.env` secrets; never upload `backups/` to GitHub.
