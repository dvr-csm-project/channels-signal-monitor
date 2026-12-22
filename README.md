# Channels Signal Monitor

Unofficial companion for Channels DVR and HDHomeRun: OTA signal monitoring, automatic live-channel fallback and optional backup recordings.

**Version 1.2.8** Not affiliated with Channels DVR or SiliconDust. Requires a working Channels DVR server, an HDHomeRun with a reachable status endpoint, and separately configured legal fallback sources. No TV streams or credentials are supplied. This tool uses undocumented DVR APIs; compatibility can change. Live switching is limited to verified supported TV playback clients (tvOS, AndroidTV, FireTV); iPhone/iPad are not supported by this implementation. The software does not retune HDHomeRun tuners or reserve one for diagnostics.

## Installation (Docker Compose)

Use a fresh directory and fresh persistent volume for testing. Do not replace an existing deployment with this candidate until compatibility and integration tests pass. Use a separate container name, host port and volume if testing alongside production (the supplied Compose file uses a fixed container name and port).

1. Extract or clone the repository.
2. Copy `.env.example` to `.env`. Replace every example address with your actual private LAN IPv4 address: Docker host (`BIND_IP`), DVR (`DVR_URL`, typically port 8089), and HDHomeRun (`TUNER_URL`). Generate a unique admin token locally (for example `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`) and set `ADMIN_TOKEN` in `.env`. Never commit `.env`. Leave it blank for read-only monitoring without settings changes.
3. Run `docker compose config --quiet` and `docker compose up -d --build`.
4. Open `http://YOUR_DOCKER_HOST:5055` in your browser. Enter the admin token in Settings. Add one primary=fallback channel mapping per line, using your own Channels DVR channel numbers. No mappings are supplied by default.
5. Confirm readings and fallback availability in monitor-only mode. Enable live failover only after verifying mappings and client compatibility. Default threshold is 60%, confirmation delay 3 seconds. Before switching, the monitor verifies fresh DVR playback and direct HDHomeRun status: all matching active virtual-channel tuners targeting the configured DVR must report quality at or below the threshold. Missing or conflicting readings suppress switching. There is no automatic return to OTA.
6. Test recording protection separately, with automatic Trash off initially (see below).

For Portainer, build the supplied Dockerfile from the source directory, then deploy a stack using the locally built image and the same environment variables, LAN binding and persistent volume. Remove the `build:` entry if deploying an already-built image. Do not pull this local image from a registry; no public image is published yet.

## Security and privacy

LAN only. The dashboard and status API are not authenticated for reading; they can expose client names, addresses, viewing and recording information. The admin token protects settings writes but HTTP does not encrypt it. Do not port-forward the dashboard or expose it publicly. Restrict access to trusted hosts with firewall rules. Docker runs as a non-root user with dropped capabilities; the persistent volume must be writable by UID 10001. Back up the SQLite database with an online backup before any upgrade; preserve the volume and token separately. No production database, recording, log or actual token is included in this package.

## Signal monitoring

RF-only tuners are displayed by frequency unless explicitly labeled in `RF_LABELS` in `app.py` (a frequency in Hz mapped to a `(channel, name)` tuple). The optional read-only `all_tuners_logger.py` also supports a local `RF_LABELS` dictionary; set `TUNER_URL` in its environment before running it. These labels are diagnostic only, not evidence of a decoded program or an active viewer. Actual virtual-channel reports take precedence. The application does not acquire or renew tuner locks. Signal history is sampled approximately every ten seconds; DVR status is polled separately. The logger is optional and not required for automatic failover.

## First recording test

In the Settings form, enable **Automatically schedule backup recordings**, leave **Automatically move unnecessary backups to Trash** unchecked, set recording quality to 60 and lead time to 5 minutes. Enter your configured admin token and save. Recording settings persist independently of live switching. If you want to schedule the test immediately, temporarily set the lead time to 60 minutes, but note that all eligible jobs within that window will be protected, not just one. Revert to 5 minutes after testing. Check that the original is scheduled on one of the configured primary channels, not its fallback, with only one scheduled channel. The Recording protection section lists eligible upcoming recordings, active pairs and final decisions. Jobs with multiple candidate channels are not automatically protected in this initial version. Jobs less than 75 seconds before the primary start or already running are not newly protected. The scheduling lead is 2–60 minutes (default 5); saved one-minute settings are migrated to two minutes on startup.

The monitor checks the schedule every 30 seconds, creates an independent manual backup starting 60 seconds before the original padded start and extending its scheduled duration by 60 seconds to preserve the same scheduled end, the `_backup` title suffix, a separate library group and a unique ownership marker in its summary. It never changes the original or tunes a client for recording protection. Overlapping jobs on the same fallback channel are skipped conservatively; this can leave consecutive programs without a backup. Earlier backup startup gives internet authentication extra time but does not guarantee independent startup if authentication takes longer. Existing pairs retain their saved times and IDs. It stores original and backup job/file IDs. After both files finish and are processed, it evaluates DVR recording-specific statistics. Test mode produces **Would trash (test; kept)** or **Backup retained** without deleting files. Verify both recordings play independently and contain the same program; the software does not inspect video or guarantee identical programming on the fallback source. Once a successful test has been verified, automatic Trash can be enabled separately. Test-mode backups are never automatically deleted retroactively. Remove those manually if desired.

## Trash rules and conservative failure behavior

Trash requires both completed and processed files, nonzero sizes/checksums, duration no more than 5 seconds short of schedule, distinct paths/groups/IDs, matching persisted job/channel/time/ownership metadata, positive DVR Trash retention, neither job active, minimum quality above the configured threshold in all modes, minimum symbol quality 100%, sufficient DVR samples (at least 95% of expected two-second samples), zero bad samples and errors including transport, network, stream timeout and buffer drops in all modes. Missing data means retain. Wait up to two hours after scheduled completion for metadata/processing. Only app-owned backups eligible at creation and still enabled at deletion can be trashed; the original is never deleted. Before DELETE, verify files and job state again. Ambiguous POST/DELETE outcomes are not retried automatically; the monitor reconciles the outcome or marks it for review. Existing jobs that collide are not overwritten. If the DVR IP changes, earlier recording pairs stay associated with the previous address; no mutation on the new DVR for an old pair. If protection is disabled, no backup scheduling or Trash occurs. Existing DVR jobs are not canceled. If the monitor misses file ID assignment during an extended outage, it retains the backup. Final processing or signal statistics may be different on other DVR releases; conservative rules may retain more backups than necessary.

### Optional relaxed duration protection

Disabled by default. Both the saved creation setting and the current setting must allow relaxed protection.

The only permitted exception is a primary duration shortfall greater than 5 seconds and no more than 15 seconds, when the scheduled airing lies within the padded recording window and CreatedAt plus media duration indicate at least 5 seconds of estimated coverage before and after the program.

Estimated coverage does not guarantee that every second of program content was captured. Backup duration tolerance remains 5 seconds.

All reception checks must pass in both modes. Signal quality at or below the configured threshold, transport errors, symbol errors, network errors, buffer drops and insufficient statistics require retaining the backup.

Earlier relaxed signal-quality and transport-error exceptions were removed in v1.2.7 because aggregate statistics cannot reliably establish that reception errors were harmless.

Recording ownership, completion, sample coverage and automatic Trash safeguards remain required. Previously evaluated terminal decisions are not revisited.

The recording API is undocumented; manually verify the first real test. The checks reduce risk but cannot guarantee atomicity against changes made concurrently in the DVR UI. Keep the monitor on a trusted LAN; do not expose HTTP or the admin token to the internet. The app handles no video; the DVR consumes additional stream capacity and temporary storage while backups record. Ensure the fallback source has enough tuner/stream capacity for the concurrent recordings. Trash retention is controlled by Channels DVR.

## Tests and limitations

Run `python3 -m unittest discover -v` in the source directory. The 76 automated tests use simulated DVR responses and temporary databases. GitHub Actions targets Python 3.12 and verifies the Docker build.

The previous v1.2.6 candidate passed an independent Docker installation, fresh named-volume initialization, safe-default checks and container restart testing. Production v1.2.6 has been tested on one installation.

Version 1.2.8 preserves conservative recording protection and improves live failover reliability. All 101 automated tests passed. Broader client, tuner and DVR compatibility remains unverified. Recording statistics do not guarantee flawless playback. Do not enable automatic Trash until both original and backup recordings have been manually validated.

Public distribution and licensing remain pending review.



## License

MIT License. See [LICENSE](LICENSE).
