# Storage, Durability, and Backup Guide

Thirdhand AI uses two storage layers:

1. **Session / Task / Reminder Storage**:
   - **Production (recommended)**: DataStax Astra DB (`USE_LOCAL_MEMORY_FALLBACK=false`, `ASTRA_DB_API_ENDPOINT`, `ASTRA_DB_APPLICATION_TOKEN`). Astra DB's free tier is durable across container restarts and free-tier hosts like Render.
   - **Local / Development**: SQLite adjacent to `LOCAL_MEMORY_PATH` / `SIMULATOR_PATH` (e.g. `data/local_sessions.sqlite3` or `data/simulator/sessions.sqlite3`).
2. **Webhook Inbox & Job Queue**:
   - **SQLite** at `INBOX_PATH` (default `data/inbox.sqlite3`, or `/app/data/inbox.sqlite3` in Docker/Render).

---

## Avoiding Ephemeral Data Loss on Free-Tier Hosts (Render)

Render's `free` web service plan uses an **ephemeral filesystem**—anything written to `/app/data` is wiped on every deploy, restart, or idle spin-down.

- **On Render `plan: free`**: Always set `USE_LOCAL_MEMORY_FALLBACK=false` and configure **Astra DB** (free tier) so user sessions, tasks, and reminders are stored durably outside the container. Note that `INBOX_PATH=/app/data/inbox.sqlite3` on a free plan is still ephemeral across restarts.
- **On Render `plan: starter` (or higher)**: Attach a **Render Persistent Disk** mounted at `/app/data` (see the commented `disk:` block in `render.yaml`) so `inbox.sqlite3` and any local SQLite state survive deploys.
- **External SQLite (libSQL / Turso)**: If you need durable queue/inbox storage on a stateless free tier without a persistent disk, you can adapt `database/inbox.py` to target a remote libSQL/Turso endpoint; out-of-the-box `database/inbox.py` uses local Python `sqlite3` with WAL mode.

---

## Backing Up SQLite (`inbox.sqlite3` & Local Sessions)

Never copy a live SQLite database with `cp` while the worker is writing—use SQLite's online `.backup` API so WAL frames are included consistently.

### Online Backup (Safe While Running)

From `thirdhand-ai-agent/` using the workspace `.venv`:

```powershell
..\.venv\Scripts\python.exe -c "import sqlite3; src=sqlite3.connect('data/inbox.sqlite3'); dst=sqlite3.connect('data/inbox.backup.sqlite3'); src.backup(dst); dst.close(); src.close()"
```

On Linux/macOS or inside Docker:

```bash
python -c "import sqlite3; src=sqlite3.connect('/app/data/inbox.sqlite3'); dst=sqlite3.connect('/app/data/inbox.backup.sqlite3'); src.backup(dst); dst.close(); src.close()"
```

Store backups outside the container/cloud-synced folder with restricted file permissions (they may contain operational metadata).

### Restoring SQLite

1. **Stop the owning worker** before replacing any SQLite file.
2. Move the current file aside (do not overwrite without a copy):
   ```powershell
   Move-Item data/inbox.sqlite3 data/inbox.sqlite3.broken
   ```
   Remove any stale `-wal` and `-shm` sidecar files (`data/inbox.sqlite3-wal`, `data/inbox.sqlite3-shm`) if present.
3. Copy the verified backup into place:
   ```powershell
   Copy-Item data/inbox.backup.sqlite3 data/inbox.sqlite3
   ```
4. Verify integrity before starting the worker:
   ```powershell
   ..\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('data/inbox.sqlite3'); print(c.execute('PRAGMA integrity_check;').fetchone()); c.close()"
   ```
5. Start the worker and check `/ready`.

---

## Backing Up & Restoring Astra DB

Astra DB provides managed durability on DataStax's cloud. For operator-level exports and restores:

1. **Export**: Use the DataStax Astra Portal or Astra Data API (`astrapy`) to export documents from `ASTRA_DB_COLLECTION` (default `thirdhand_sessions`) in `ASTRA_DB_KEYSPACE` (default `default_keyspace`) to an encrypted JSON archive.
2. **Restore**: Create/verify the target keyspace and collection in Astra Portal, then re-import the exported JSON documents via `astrapy` `insert_many` / `replace_one`.
3. **Keep `SESSION_HASH_KEY` stable**: Session document IDs are HMAC-derived from `SESSION_HASH_KEY`. If you rotate `SESSION_HASH_KEY`, existing Astra DB session documents will no longer match returning users.

---

## Retention & User Privacy Commands

- **User-initiated**: Users can run `export my data` or `delete my data` (and `stop` / `start` for opt-out) directly in chat.
- **Automated / operator pruning**:
  - `database/inbox.py` supports `prune_completed(retention_days=7)` to clear old completed/failed inbox items.
  - `services/audit_logger.py` supports `prune_old_logs(retention_days=14)` and `delete_user_audit_logs(user_id)`.
