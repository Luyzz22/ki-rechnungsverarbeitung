# Nexus production rollout

The systemd service on the SBS host runs `web.app:app`, one worker, from
`/var/www/invoice-app/venv`. The modular API container is a separate deployment
contract. Do not change the service entry point as part of a dependency or
session rollout.

The host retains a legacy SQLite database and a modular PostgreSQL database.
Inspect the configured runtime and schema before selecting a migration.
The legacy compatibility adapter recognizes `postgres://` and `postgresql://`;
the modular SQLAlchemy configuration uses `postgresql+psycopg://`. Do not rewrite
the URL scheme or run modular Alembic migrations against the legacy database.
Back up both configured stores, configuration and the current code before release.
Keep backups below `.release-backups/`, mode 0700, and out of Git.

## Release procedure

1. Verify the production Git tree is clean. Fetch and preserve any server-only
   commits before integrating them on current `main`. Test the reconciled branch
   and merge only its verified head. Retain the original commit for rollback.
2. Create a consistent SQLite backup and a custom-format PostgreSQL dump. Verify
   SQLite integrity and the PostgreSQL archive index without displaying data.
3. Build an independent Python virtual environment from the merged requirements.
   Require successful dependency resolution and `pip check`; never ignore an
   installation failure. Preserve the previous environment for rollback.
4. Run syntax, synthetic regression and startup checks using the release runtime.
   Mail tests stub IMAP and notifications; authentication tests use synthetic
   accounts. No live mail, provider requests or customer writes are test fixtures.
5. Generate `NEXUS_AUTH_SIGNING_KEY` independently with a cryptographic random
   source (at least 32 bytes). Store it in the protected, ignored application
   configuration loaded by the service. Never print the value or reuse another
   service secret. Existing unsigned browser tokens require a new login.
6. Deploy the exact merged commit, select the prepared environment through the
   existing `venv` path, and restart `invoice-app.service`. Verify the service
   remains active and both local and HTTPS health routes return 200. Verify
   unauthenticated Nexus administrative/user routes return 401, malformed and
   unsigned tokens are rejected, and the MBR download requires login (303).
7. Record the exact commit, dependency validation and HTTP results. If startup or
   health fails, restore the previous code/environment, restart and recheck.
   Retain additive database columns; restore data only when the migration and
   rollback analysis establish that this is necessary.

## Mail integration contract

Both mail entry points use one nonblocking process lock. IMAP reads use
`BODY.PEEK[]`; attachments for one message commit together. Failed writes roll
back and remove created files. Messages become seen only after a successful
commit. Unknown senders remain quarantined before any attachment is saved.
Tests run on temporary SQLite files and uniquely named PostgreSQL schemas;
`TEST_EMAIL_POSTGRES_URL` explicitly enables the PostgreSQL cases.
