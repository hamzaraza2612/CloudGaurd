# Backup & restore

```bash
scripts/backup.sh /srv/cloudguard-backups      # pg_dump (custom format) + log store tar + SHA256SUMS; keeps 14 newest
scripts/restore.sh /srv/cloudguard-backups/cloudguard-20261204T094532Z   # verifies checksums, asks for "RESTORE"
```
Schedule daily with cron, e.g. `15 2 * * * cd /opt/cloudguard && scripts/backup.sh /srv/cloudguard-backups`,
and copy backups off the host. With S3 log storage, back up the bucket with your provider's tooling instead
(the tar step will be empty). After a restore, logs older than 7 days are purged on the next retention run.
Tested: backup → restore → sessions, servers and logs intact.
