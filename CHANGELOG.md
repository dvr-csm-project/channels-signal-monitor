# Changelog

## 1.2.8 - 2026-12-22
- Extend the channel-change request timeout to 15 seconds.
- Independently verify fallback playback.
- Add bounded stop-and-retune recovery after unsuccessful switching.
- Process client failovers independently.
- Protect against duplicate recovery attempts.
- Preserve direct HDHomeRun signal verification.
- Preserve all existing recording protection safeguards.
- Add 25 failover regression tests.
- Pass all 101 automated tests.
- Confirm nine successful live failovers during severe reception interference.
- Automatic recovery from an actual client error dialog remains pending live validation.

## 1.2.7 - private release candidate
- Remove relaxed signal-quality and transport-error exceptions.
- Require reception and error checks to pass in all protection modes.
- Preserve padding-aware primary duration tolerance up to 15 seconds.
- Require integer recording sample counts.
- Update dashboard descriptions and confirmation messages.
- Add 12 reception safety regression tests, bringing the suite to 76 tests.
- Preserve backup scheduling, recording ownership and automatic Trash safeguards.

## 1.2.6 — private release candidate
- Start new backups 60 seconds earlier and extend their duration by 60 seconds; preserve primary schedule and legacy pair identities.
- Skip overlapping fallback jobs and late scheduling attempts.
- Optional padding-aware primary duration exception up to 15 seconds; strict and backup tolerance remain 5 seconds. Do not combine relaxed exceptions.
- Report specific duration failures and update dashboard descriptions.
- Release packaging: neutral RF labels and network defaults, optional empty channel mappings, 2-minute minimum scheduling lead with migration of saved one-minute settings.
- Preserve and extend unittest coverage and existing CI workflow.

## 1.2.5
- Add opt-in relaxed recording protection with bounded aggregate SNQ and transport-error checks and creation-time permission. These reception exceptions were subsequently removed in v1.2.7.
- Improve recording decision explanations.

## 1.2.4
- Verify fresh matching HDHomeRun signal quality before live failover; suppress uncertain or conflicting readings.

## Private baseline (based on 1.2.3)
- Remove installation-specific addresses, default fallback mappings and RF labels.
- Add configurable LAN-bound Compose example, environment template, ignore files and fresh-install instructions.
- Anonymize test fixtures; retain regression coverage. No changes to recording-protection rules or live-switch decision logic.
- Public release and licensing pending review.

## 1.2.3
- Display RF-only tuner entries and preserve zero-quality samples.
- Optional one-second diagnostic logger supports RF-only entries.

## 1.2.2
- Remove obsolete Home Assistant dashboard warning and confirmation.

## 1.2.1
- Correct false client ineligibility when the DVR reports disconnected despite active verified playback.

## 1.2
- Add independent simultaneous backup recording protection and conservative cleanup.
