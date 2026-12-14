# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

The maintainer keeps the current state, next steps and known issues outside this repository. Decisions, conventions and key files are below.

## Git, commits and pull requests

These rules apply to every session, also to Claude Code on the web.

- **Author:** commits and PRs must look as if the maintainer made them alone. Before the first commit run `git config user.name "dktzde"` and `git config user.email "dktzde@users.noreply.github.com"`. No `Co-Authored-By`, no "Generated with Claude" in commits, PR texts, issues, changelog or README.
- **Branches:** no `claude/` prefix where the environment allows it (Claude Code on the web may force `claude/…`; that is accepted).
- **One topic = one branch = one PR.** One commit per sub-topic, test after each commit. Plan the commit split before the first push. Never force-push a pushed branch; fix mistakes with `git revert`.
- **This is a fork of `MTTPoll/handwise-ha`.** Open PRs against our fork with `gh pr create --repo dktzde/ha-mgc-mower --base main`, otherwise they land at the upstream. Branches for PRs to the upstream start from `upstream/main`, use only `## Unreleased` in the changelog and never contain `CLAUDE.md`. PRs to the upstream only after a test on the real device and explicit approval by the maintainer.
- **CodeRabbit:** this repository has fewer than 10 stars, so CodeRabbit does not review PRs automatically. Right after opening a PR that changes code (Python under `custom_components/`, translations, `manifest.json`, workflows), comment `@coderabbitai review` (`gh pr comment <number> --repo dktzde/ha-mgc-mower --body "@coderabbitai review"`). Skip documentation-only PRs (`docs:`), drafts and pure version bumps without code changes. Before the merge, read the bot's comments and either address them or explain in the PR why not. Settings are in `.coderabbit.yaml`.
- **Merge** only when the maintainer explicitly asks, always with a merge commit (no squash), so every commit can be reverted on its own.
- **Versions:** bump only for user-facing changes and only on our `main`; documentation-only changes get no new version. Change the version everywhere at the same time.
- **Changelog:** every version gets its date as `<sub>YYYY-MM-DD</sub>` under its heading. Versions by earlier authors are separated by a `---` line and a bold sentence naming them.
- **Language:** everything in the repository is English (code, comments, docs, commits, PR and issue texts). Commit messages in the imperative, e.g. `feat(scope): …`, `fix: …`, `docs: …`, `chore: …`, `ci: …`; in PRs to the upstream follow its style.
- **No secrets or private data** (tokens, passwords, IP addresses, radio addresses, serial numbers, entity IDs) in the repository; use placeholders.
- **README:** a credit line for Claude Code only after asking the maintainer.
- **Texts from the upstream:** README, DOCS and the add-on/app Info tab (`<addon>/README.md`) speak for the maintainer and match the current state. Whenever docs are touched, look for first-person statements, motivation, history or examples of earlier authors that do not fit the maintainer (e.g. the original author's reasons) and rewrite or remove them; name earlier authors only in the thanks/history part. Keep it short.

## Decisions and conventions

- Fork of `MTTPoll/handwise-ha`; our `main` sets the version.
- Only `ctl_rainer`, `mow_delay` and `mow_regular` are written to the mower without asking; everything else (especially `ota_start`) only with explicit approval.
- Rain wait time is sent as `mow_delay` in minutes (0–12 h); the app only offers 1–3 h and overwrites the value if changed there.
- Documentation-only changes get no new version.
- Unknown event codes: notify once per code and installation; `0` and empty values are never reported; the issue link carries no serial number, IP address or account data. English translation names equal the code's `name=` values, so English entity IDs stay the same.
- New event codes: add them to `KNOWN_EVENT_CODES` in `event_codes.py` and to the table in `extras/event_codes/README.md`.
- Cloud requests use the shared `REQUEST_TIMEOUT` from `const.py`; the first fetch uses `async_config_entry_first_refresh()`, so a failed fetch retries the setup instead of creating entities without data.

## Key files

- `custom_components/mgc_mower/api.py` – cloud login, AWS IoT shadow, commands
- `custom_components/mgc_mower/coordinator.py` – polling
- `custom_components/mgc_mower/sensor.py`, `binary_sensor.py`, `lawn_mower.py` – entities
- `custom_components/mgc_mower/event_codes.py` – known event codes, issue link, notification texts (no HA imports)
- `custom_components/mgc_mower/event_notice.py` – watches `event_code`, notification, storage
- `custom_components/mgc_mower/translations/` – en, de, fr (`strings.json` = en)
- `extras/shadow_capture/` – debug patch (`mgc_mower.capture_shadow`), not installed by HACS
- `extras/dashboard/` – example dashboard with weekly schedule editor (en, de, fr)
- `extras/event_codes/` – event code table, how-to, app screenshots
- `images/redkey.svg` – Redkey wordmark (source for the brand PNGs, rendered with `rsvg-convert -h 128/256`)
- `.github/workflows/hassfest.yml`, `hacs.yml` – validation, daily
