# Google Drive Backup Setup

## One-time setup (do these yourself, then ping me)

1. **Install rclone** (needs sudo — Telegram session can't):
   ```
   sudo apt install -y rclone
   ```

2. **Auth to Google Drive** (interactive — open browser):
   ```
   rclone config
   ```
   - `n` (new remote)
   - name: `gdrive`
   - storage: `drive` (Google Drive)
   - client_id / secret: leave blank (uses rclone's default — fine for personal)
   - scope: `1` (full access) or `2` (file-only access — safer)
   - service_account_file: blank
   - Edit advanced: `n`
   - Use auto config: `n` (since this is headless)
   - It'll print a URL — open on your laptop, authorize, paste token back
   - Configure as team drive: `n`
   - Confirm: `y`

3. **Test it**:
   ```
   rclone mkdir gdrive:HomeMaster-Backup
   rclone lsd gdrive:
   ```

4. **Make script executable**:
   ```
   chmod +x ~/.openclaw/workspace/scripts/backup-to-drive.sh
   ```

5. **Test backup run**:
   ```
   ~/.openclaw/workspace/scripts/backup-to-drive.sh
   ```

6. Tell me it works — I'll wire up the systemd timer for daily 03:00 runs.

## What gets backed up

- `~/.openclaw/` — config, workspace, sessions, memory files
- Qdrant snapshot — all mem0 vector memories
- Selected `/etc/` configs — ssh/ufw/apt/systemd/fstab/hostname/hosts

## Retention

14 daily backups, older auto-pruned.

## Sudo note

Step 3 in the script (`sudo tar /etc/...`) needs passwordless sudo for tar, OR
remove that step and back up /etc manually. For now leaving it; we can drop it
if you don't want to add a sudoers rule.
