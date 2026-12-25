# Changelog

Dates are release dates (YYYY-MM-DD).

---

## MGC Mower, maintained by [dktzde](https://github.com/dktzde) (from 0.2.0)

### 0.3.3 – 2026-12-25

- **Fixed:** an action whose target was unavailable, unknown, or given as a device, area, floor or label went to **all** mowers of the account. The target is now looked up in Home Assistant's registries and only the mowers it names get the command. If a named mower is not found, the action fails with an error. Without any target an action still goes to all mowers.
- **Changed:** an action that starts or sets something is refused completely if only one of several named entities, devices or serial numbers is not a mower of this integration, or if a named group, area, floor or label does not exist. Every action is refused if the target is empty (e.g. from a template without a result).
- **Changed:** *Stop mow* and *Return to dock* always go to every mower that can be reached. An unknown item in the target or a cloud error for one mower is reported afterwards.
- **Fixed:** the action *Set mow height* always failed when used with its dropdown in the Home Assistant UI, because the dropdown sends text.
- **Fixed:** a cloud answer that is not JSON (e.g. a maintenance page) is now treated like any other cloud error: Home Assistant retries the setup later instead of giving up.
- **Fixed:** clear error messages instead of `NameError` when the cloud has not issued IoT credentials, and for incomplete schedule entries.

### 0.3.2 – 2026-12-14

- **Fixed:** a slow or unreachable cloud at Home Assistant startup delayed the startup by about 30 seconds and left entities missing until the next restart. A failed first fetch now makes Home Assistant retry the setup later instead of waiting for it, and all entities are created once the cloud answers.
- **Changed:** every cloud request gives up after 10 seconds (5 seconds to connect) instead of 15 seconds. The cloud normally answers within a fraction of a second.

### 0.3.1 – 2026-11-20

- **Fixed:** the mowing progress sensor showed 200 % (or 101 %) after a run. The MGC firmware uses `mowing_progress` as a status marker once the mower is back at the dock (100 when returning, 200 while charging). Values above 100 are now shown as 100 %; the raw value is kept in the new `raw_progress` attribute. Missing, non-numeric or negative values make the sensor unknown.

### 0.3.0 – 2026-11-14

- **Added:** notification for unknown event codes. When the mower reports an `event_code` the integration does not know yet, Home Assistant shows a notification once per code (English, French or German). It links to a pre-filled GitHub issue (code, previous code, mode, model, firmware, versions; no serial number, IP address or account data) and asks for a screenshot or the text of the app message. Can be turned off in the integration options; on by default.
- **Added:** integration options (*Configure*) with the switch for these notifications.
- **Added:** attributes `description` (app text) and `known` on the event code sensor; known codes in `event_codes.py`.
- **Added:** English and French translations, German completed (entities, options, services). Existing entity IDs do not change.
- **Extras:** example dashboard and schedule package in German and French; the schedule text macro takes a language (`en`, `de`, `fr`).
- **Docs:** issue form "Unknown event code".

### 0.2.2 – 2026-11-14

- **Fixed:** the connection sensor stayed "connected" after the mower was switched off or lost power or Wi-Fi, because the cloud keeps the last `online` value. It is now off when the mower reports `shutdown`, and when the mower has been silent for 6 hours and does not answer one status request (`get_all_props`, MGC firmware only). After that it is not asked again; the sensor turns on when the mower reports on its own. A docked mower that is online is asked about every 6 hours.
- **Added:** attribute `last_report` on the connection sensor: when the mower last wrote to the cloud.

### 0.2.1 – 2026-10-28

- **Extras:** `extras/dashboard`, an example dashboard (control, rain settings, condition) with a weekly mowing schedule editor (package + template macros). Not installed by HACS.
- **Docs:** hobby project note in the README, issue templates for bug reports and model feedback.

### 0.2.0 – 2026-10-14

First release of MGC Mower. Forked from Handwise-HA at commit `a292dbc` (2026-06-09).

- **Changed:** renamed Handwise-HA → MGC Mower, domain `handwise_ha` → `mgc_mower`.
  Breaking: remove Handwise-HA, set the integration up again and update automations.
- **Fixed:** rain wait time on MGC firmware. Now sent as `mow_delay` in minutes, range 0–12 h.
- **Fixed:** rain detection on/off on MGC firmware (`ctl_rainer` 1/0).
- **Added:** weekly mowing schedule: service `mgc_mower.set_mowing_schedule` and a schedule sensor.
- **Docs:** new short README in English, French and German, Redkey and Handwise logos.
- **Extras:** `extras/shadow_capture`, a debug patch (service `capture_shadow`) for reading the mower's cloud shadows. Not installed by HACS.

---

## Handwise-HA, by [MTTPoll](https://github.com/MTTPoll) (up to 0.1.0)

Original project: [MTTPoll/handwise-ha](https://github.com/MTTPoll/handwise-ha). Everything in this section is MTTPoll's work.

### 0.1.0 – 2026-06-07

First release for Handwise mowers on the Handwise / Anthbot cloud: lawn mower entity (start, pause, return to dock), battery, status, mowing progress, mowed area, cutting height, Wi-Fi, rain detection, zone mowing and diagnostics.

Commit `a292dbc` (2026-06-09, manifest formatting) came after this release and is the last upstream commit included in MGC Mower.
