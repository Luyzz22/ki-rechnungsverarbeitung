# Deployment — SBS Nexus

The current production procedure is documented in
[the Nexus rollout runbook](docs/NEXUS_PRODUCTION_ROLLOUT.md).

Production host: `207.154.200.239`; repository: `/var/www/invoice-app`;
systemd unit: `invoice-app.service`; entry point: `web.app:app` with one worker.

Before publishing, reconcile server-only commits, verify the merged commit,
back up both configured database stores and preserve the old Python environment.
The host contains separate legacy SQLite and modular PostgreSQL schemas.
Do not substitute one identity schema for the other or run a generic migration
without verifying the target.

`deploy.sh` is a legacy convenience script: it resets tracked server files and
contains permissive dependency-install fallbacks. Use the explicit staged
procedure in the runbook for this production rollout. All dependencies must
install successfully and pass `pip check` before switching environments.

The protected application configuration must include the independent
`NEXUS_AUTH_SIGNING_KEY` described in
[the authentication contract](docs/NEXUS_AUTH_BOUNDARY.md). Never print secrets.

Release acceptance checks include local and HTTPS health, a working login page,
401 responses for unauthenticated or unsigned Nexus sessions, and a 303 login
redirect for the protected MBR download. Record the exact deployed commit and
keep a tested rollback route.
