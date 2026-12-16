# CMS — Climate Management System

Local Home Assistant custom integration (not a Supervisor add-on). No external dependencies or cloud. This release upgrades 1.0.0 or 1.1.0 in place. Version 1.1.1 removes the installation-specific room importer without changing existing room configuration or control behavior.

## Marketplace installation and upgrade

On Home Assistant 2026.11 or later, open Settings → Marketplace and add the custom repository `https://github.com/gg-home/cms` using Add from link. Select Integration if prompted, open CMS, and install the published 1.1.2 release or later. For an existing manual installation, take a full backup first and temporarily disable automatic heat pump control. Keep the CMS config entry and its parameter storage. Do not remove CMS through Devices & services. Install over the existing integration directory if Marketplace permits; if it refuses because the files already exist, stop and investigate before removing anything. Restart Home Assistant Core after updating an already loaded integration. Verify all existing rooms, tuning parameters, model, control settings and Marketplace update tracking before resuming automatic control. For a fresh installation, add CMS through its setup flow if prompted.

## Manual upgrade from CMS 1.0.0, 1.1.0 or 1.1.1

1. Back up Home Assistant, including `/config/.storage` and `/config/custom_components/cms`. Save a copy of the old integration folder.
2. Extract the release archive. Replace only `/config/custom_components/cms` with the included `custom_components/cms` folder. Do not delete the CMS integration in the UI or remove any configured rooms or entities. Do not edit `.storage` manually.
3. Restart Home Assistant Core. The existing config entry remains version 1, with exactly the same room structure, room keys, entity unique IDs, global demand unique ID, and parameter storage key and schema. New hub settings are read with defaults if absent. Existing rooms and number values should be retained without importing or adding them again. Existing hub settings, including the selected model and control enabled flag, are retained. If absent (as in 1.0.0), the model defaults to MAX and thermostat control defaults to disabled.
4. Confirm existing CMS room devices, values, number settings and `sensor.cms_heating_demand` are unchanged. Confirm the new hub sensors exist. If a new ID is occupied by another entity, HA may assign a suffix; inspect the CMS device to find the actual ID. Do not delete existing room entities.
5. Settings → Devices & services → CMS → Configure → **Heating demand model**. Select MAX, Average or Hybrid and configure the hybrid maximum weight if desired.
6. Configure → **Heat pump control**. Select the separate heat pump climate entity. Leave automatic control off. Set thresholds and review the recommended thermostat target and control status on the CMS device.
7. Before enabling control, disable any other automation/script that writes the same heat pump setpoint. Keep all independent plant safety/flow protections intact. Enable the CMS controller only after verifying the recommended temperatures and that the heat pump reports `heat` mode and supports a single target temperature. No additional automation is needed for the CMS setpoint controller.

Fresh installation: copy the same integration folder, restart, add CMS once in Settings → Devices & services → Add integration. Add rooms through Configure.

## Control design

Room target thermostats are read-only sources of desired room temperatures. The separate heat pump thermostat is an actuator/reference: its current temperature is read and an absolute target calculated from it. CMS does not use that thermostat's target-minus-current error to calculate room demand. The same entity cannot serve both roles. The integration does not control valves, relays, compressor, flow temperature, compensation curves or HVAC modes. The heat pump's own controller decides whether to run.

All three aggregation models run concurrently on valid individual room demands. MAX is the highest demand; Average is the arithmetic mean including zero-demand rooms; Hybrid = MAX × alpha + Average × (1 − alpha), where alpha = hybrid maximum weight / 100. Defaults: MAX selected, hybrid alpha = 0.7. Invalid/unavailable room demands are excluded from all models. With no valid room demands, all three and the active demand become unavailable. There is no room-size/capacity weighting or room demand smoothing in this release.

## Independent thermostat policy

| Demand (default) | Offset | Target with 24°C reference |
|---|---:|---:|
| 0–5% inclusive | -1°C | 23°C |
| >5% and <25% | 0°C | 24°C |
| 25% to <50% | +0.5°C | 24.5°C |
| 50% to <75% | +1°C | 25°C |
| 75% to 100% | +1.5°C | 25.5°C |

All four thresholds are configurable in percent. Stop is inclusive; boosts start inclusively at their thresholds. Equal applies directly above stop and below boost 1 (there is no separate gap or hysteresis band). Thresholds must be strictly increasing among enabled steps; disable boost 3 to cap at +1°C. The -1°C stop offset is fixed. It requests less heat, not a guaranteed compressor stop or a physical shutdown. The neutral offset follows the *current* reference temperature even as it moves. CMS snaps reference + offset to the nearest 0.5°C, with halfway values rounded upward. It does not accumulate offsets on previous setpoints. Switching model leaves these settings unchanged.

The recommended values update when room sources, settings or the reference thermostat change. When enabled, the controller runs immediately after setup/reload and then at the configured thermostat synchronization interval (1–60 whole minutes, default 1 minute for both existing and new installations), with at most one in-flight request; it calls `climate.set_temperature` only when the reported target differs. Commands use Celsius, require `heat` mode, valid reference and actual setpoint, a single target temperature feature, supported target bounds and a compatible half-degree grid when the thermostat advertises a step. It will not force an out-of-range target. It never changes HVAC mode. In monitor mode, it still computes the recommendation without writing. Set the interval under Configure → Heat pump control. Longer intervals reduce the frequency of external setpoint updates and retries without slowing the demand or recommendation sensors, but can delay responses to changes in demand. For controllers with slow internal temperature adaptation, such as Mitsubishi FTC6, 10 minutes is a reasonable starting point to evaluate; it is not a manufacturer-verified requirement. Saving options reloads CMS and triggers an immediate check when control is enabled.

If no valid demand/reference is available, the climate is unavailable/off/cooling, settings are invalid, or the proposed setpoint is unsupported, no command is sent; the heat pump retains its existing setpoint. Partial room availability uses the remaining valid rooms, so watch the available room count. Commands are retried at the next cycle when the target still differs; request failures are logged and shown as `last_service_error`. A service call has a 30-second wait limit. No hysteresis or minimum band dwell is implemented beyond the configured synchronization interval. Disabling control does not reset the previous target. Keep the native heat-pump protections and any external safety interlocks. Manual setpoint changes while automatic control is enabled will be overridden when they differ from the recommendation.

## Hub sensors

| Default entity ID | Meaning |
|---|---|
| `sensor.cms_heating_demand` | Selected model output; preserved v1.0 ID |
| `sensor.cms_hub_demand_max` | Maximum model |
| `sensor.cms_hub_demand_average` | Average model |
| `sensor.cms_hub_demand_hybrid` | Hybrid model |
| `sensor.cms_hub_thermostat_offset` | Requested temperature offset in °C |
| `sensor.cms_hub_thermostat_reference` | Current temperature of selected heat pump climate |
| `sensor.cms_hub_thermostat_target` | Recommended absolute setpoint, not confirmation of an applied command |
| `sensor.cms_hub_control_status` | `disabled`, `pending`, `in_sync`, or a specific reason no command is eligible |

All demand sensors provide `room_demands`, `configured_room_count`, `available_room_count`, `active_model`, and `hybrid_max_weight`. The thermostat sensors expose the selected thermostat, control enabled flag, active model, control status and last service error. `in_sync` means the entity reports the recommended setpoint; it is not proof of compressor operation.

## Room management and persistence

Configure → Add room / Edit room / Remove room. Existing rooms created using an earlier importer are retained. Select any existing area and a room climate whose `temperature` attribute represents desired room temperature. Air and floor surface sensors are optional and may be from other areas. Neither selected → use the room climate's `current_temperature`. Configured sources all fail → no fallback. Water sensors are diagnostic only. Stable room keys cannot be changed. Room temperatures, offsets, weights, full demand errors and formulas are unchanged from 1.0.0. Room demand uses target minus weighted effective temperature, divided by full demand error and clamped to 0–100%. The original room demand calculation remains independent of its HVAC mode. The controller never writes to room climates.

Hub settings live under `options.hub`, separate from `options.rooms`. All options-flow writes merge existing options; model changes preserve policy, policy changes preserve rooms, and room management preserves hub settings. The old parameter store is unchanged. Options changes reload only CMS, briefly making entities unavailable. Room tuning numbers still update without reload.

## How each room calculates heating demand

CMS computes each room independently before applying the selected global demand model. All temperatures used in the calculation are in Celsius.

1. **Effective room temperature:** sum of `(sensor temperature + offset) × weight` for contributing air and floor surface sensors, divided by the sum of their weights. The result is rounded to two decimal places.
2. **Temperature error:** desired room temperature (the room climate's `temperature` attribute) minus effective room temperature, rounded to two decimal places.
3. **Heating demand:** `100 × temperature error / full demand error`, clamped to 0–100% and rounded to one decimal place.

With neither air nor floor configured, the effective temperature comes from the room climate's `current_temperature`. With configured sources, only available readings with positive weights contribute; if none contribute, CMS does not fall back to the thermostat. A missing target or effective temperature makes room demand unavailable. Water sensors are diagnostic only.

After adding a room, open its CMS room device in Settings → Devices & services → CMS. Its Configuration number entities allow independent tuning (sensor-specific controls exist only for configured sources):

| Parameter | Default | Effect |
|---|---:|---|
| Full Demand Error | 1.5°C | Temperature deficit that produces 100% demand; smaller values increase demand faster. |
| Convector Air Weight | 1.0 | Relative influence of the air reading; zero excludes it. |
| Convector Air Offset | 0°C | Correction added to the air reading. |
| Floor Surface Weight | 1.1 | Relative influence of the floor reading; zero excludes it. |
| Floor Surface Offset | 0°C | Correction added to the floor reading. |

**Worked example:** Air 20°C, floor 22°C, default weights and zero offsets:

- Effective temperature = (20 × 1.0 + 22 × 1.1) / (1.0 + 1.1) = 21.05°C (rounded).
- Desired temperature = 21.8°C; temperature error = 0.75°C.
- Full demand error = 1.5°C; heating demand = 0.75 / 1.5 × 100 = **50%**.

A room at or above its target produces 0% demand; a deficit of 1.5°C or more produces 100% with the default full demand error. Changing the global Maximum/Average/Hybrid model does not change any room's demand. Room HVAC mode does not gate this calculation, and CMS never writes to room thermostats.

## Interactive room demand simulator

Open or download [the standalone HTML calculator](tools/room-demand-calculator.html) from the repository and open the saved file in your browser. No network, installation, Home Assistant login or live entity connection is required. It is a sandbox: changing any slider has no effect on CMS configuration or heating equipment.

The calculator starts with the documented example room. Choose **Add room** to create another independent room, select its name to edit inputs, and rename it as desired. Each room supports target temperature, optional air and floor readings, weights, offsets, full demand error, unavailable sources and thermostat fallback. It shows effective temperature, error, room demand and the demand curve. Reset restores only the selected room's inputs; other rooms and global model settings remain unchanged.

Use **Include** to temporarily exclude a room from aggregation without losing its inputs, or **Remove** to delete it from the simulation. Choose Maximum, Average or Hybrid in the overall demand panel and adjust the maximum influence in Hybrid (default 70%). All three model outputs and the selected global demand update immediately. Enabled rooms at 0% count in the average; unavailable or excluded rooms do not. No valid rooms means all outputs are unavailable. Simulated rooms and model settings are held in memory until the page is closed or refreshed; no live CMS settings are accessed.

For optional local Home Assistant access:

1. Copy `tools/room-demand-calculator.html` to `/config/www/cms/room-demand-calculator.html` (create the directories if needed; restart Home Assistant if `www` is new).
2. Open `/local/cms/room-demand-calculator.html` on your Home Assistant instance. You can bookmark it or add a link from a dashboard Markdown card: `[CMS room demand simulator](/local/cms/room-demand-calculator.html)`.
3. Replace the copied file when updating the simulator. Files under `www` are served without Home Assistant authentication; this calculator contains no personal data or credentials. Never add secrets to it.

The calculator is deliberately separate from the integration runtime. The repository's Node.js parity tests compare the room calculation and all three global demand models to the authoritative Python implementations.

## Code structure

- `model.py`: unchanged room math and legacy aggregation helper.
- `demand_models.py`: model registry; each model accepts valid room demands and a hub settings dictionary. Add a model function and registry entry to create a new diagnostic sensor and selection option automatically. New model-specific tunables, if needed, require defaults/validation/UI fields.
- `control.py`: independent threshold policy, reference-to-target calculation, and command eligibility.
- `runtime.py`: source tracking, parameter persistence, room calculation orchestration, hub evaluation and bounded periodic thermostat service calls.
- `config_flow.py`: setup description, separate options forms for model and control, room CRUD.

## Validation and rollback

Run `python -m unittest discover -s tests -v`. These are pure calculation and mocked runtime tests, not live Home Assistant Core tests. Verify the actual heat pump climate entity's attributes, new UI forms and setpoint writes in monitor mode/controlled commissioning before relying on automated heating. See `VALIDATION.txt` for results. For rollback, first disable thermostat control, then restore the prior integration directory and restart. Do not remove the config entry. If reverting to 1.0.0, the older options flow may discard hub options when edited; room settings remain in the original format. Re-enable your prior control automation only after CMS automatic control is disabled. Full HA backup is the safest rollback.

## Repository setup

The archive is structured as a repository root. Commit the contents (not the ZIP itself) to your repository. The manifest links to the repository and issue tracker. Confirm the maintainer GitHub handle before setting `codeowners`. Publish a GitHub release tagged with the exact manifest version (for example `1.1.2`). The `hacs.json` minimum version is conservatively set to 2026.11.0 for Marketplace distribution, not a tested minimum for manual installations. Choose a license before offering the code for public reuse. Do not commit Home Assistant configuration, backups, `.storage`, credentials or personal entity lists.

## Circulation control

These are the exact labels used in the English CMS configuration. The names below are the reference for documentation and support; internal option keys are not user-facing labels.

### Circulation control — global settings

| Configuration label | Meaning |
|---|---|
| Automatic pump control | Off monitors only; On permits CMS to stop and restore previously running pumps. |
| Secondary circulation pumps | Select independently safe secondary pumps, never the primary pump. |
| Defrost status sensor | Reports whether defrost is active. |
| Defrost active state | Exact raw state that stops circulation (e.g. Defrost). |
| Defrost inactive state | Exact raw state that clears Defrost protection (e.g. Normal). |
| DHW status entity | Reports actual DHW production; a forced-request switch must be verified against actual production. |
| DHW active state | Exact raw state that stops circulation (e.g. on). |
| DHW inactive state | Exact raw state that clears DHW protection (e.g. off). |
| Heat source feed temperature sensor | Shared temperature source for restart in independent circuit mode. |
| Post-DHW delay | Wait after DHW clears before qualifying restart; also applies at startup when a DHW source is configured. Default 120 s. |

Defrost protection and DHW protection apply to every configured pump. Shared recovery supplies the restart temperature in independent circuit mode. Verify actual DHW production, independent primary flow and accessible defrost water volume before enabling Automatic pump control. Disable competing pump automations and resolve any old automation snapshot before migration. CMS never controls the primary pump, room valves or PID gains. Start with Automatic pump control off.

### Configure individual circulation circuits

Open the standalone [Circulation temperature calculator](tools/circulation-temperature-calculator.html) in a browser to explore **Cold water stop temperature** and **Restart feed temperature**. It includes the original single-sensor Cold water protection simulator (with retained hysteresis state) and an Independent circuit simulator with separate water/feed readings, defrost/DHW and a manually completed recovery trial. It illustrates the decision logic without simulating real timers or hardware and does not control Home Assistant.

Select a Circulation pump, then open Configure circulation circuit. Saving the first circuit activates independent circuit control. Existing installations that do not opt in retain the previous shared behavior. Existing pumps, thresholds, sensors and protection flags are imported as editable starting values. Review every Circuit water temperature sensor and threshold before enabling control.

| Configuration label | Meaning |
|---|---|
| Circuit name | Descriptive name for this pump. |
| Circuit water temperature sensor | Local average supply water temperature for stop decisions and recovery verification. |
| Enable cold water protection | Apply Cold water stop temperature independently of demand. |
| Cold water stop temperature | Stop at or below this local temperature. Example 26°C. |
| Restart feed temperature | Minimum heat source feed temperature before restart. Example 31°C. |
| Feed-to-circuit temperature drop | Expected difference between feed and local supply. Example 1°C; raises the applicable recovery temperature requirement. |
| Restart delay | All restart conditions must remain satisfied for this period. Example 60 s. |
| Stabilization time | Time after pump restart before evaluating local water temperature. Example 180 s; account for reporting intervals. |
| Retry delay | Minimum wait after a failed trial. Consecutive failures raise the minimum to 15 minutes after the second, 30 after the third and 60 thereafter. Longer configured waits apply. Restart delay follows this wait. Successful recovery resets the count for this pump. |

**Example:** With Cold water stop temperature = 26°C, a running pump stops at or below 26°C if Cold water protection is enabled. It continues circulating above 26°C regardless of heating demand, including when the heat pump stops heating and useful heat remains in the buffer. Defrost protection and DHW protection take precedence.

For a suspended pump, Restart feed temperature = 29°C is an example minimum, not a guarantee of restart. With Cold water protection enabled, feed must also reach Cold water stop temperature + Feed-to-circuit temperature drop. Defrost protection and DHW protection must be clear, Post-DHW delay must have passed, and the qualifying conditions must persist for Restart delay. Then the pump starts and Stabilization time allows local readings to respond. If recovery fails, the pump stops and observes Retry delay. Global protections override the trial. A cold or unavailable feed can end a temperature recovery trial early. With Cold water protection disabled, local temperature stabilization is not required.

Defaults are examples, not calibrated; legacy configured values are imported. The Heat source feed temperature sensor is a proxy for available space-heating water. Verify its relationship to the Circuit water temperature sensor while pumps are off. A high DHW feed reading is not proof of available heating water. Post-DHW delay cannot independently verify hydraulic routing. Choose Stabilization time longer than water transport time and the sensor reporting interval; numeric readings do not prove freshness or flow.

### Legacy shared control

Until the first individual circuit is saved, existing installations retain the shared controller. The global form shows Legacy shared water temperature, Legacy shared cold water protection and Legacy shared restart. Shared circuit water temperature sensor must represent available space-heating water even when secondary pumps are stopped. Cold water stop temperature and Cold water restart temperature implement hysteresis (examples 26°C and 29°C). Restart delay applies to all pumps after every protection clears (default 30 s). The legacy sections are hidden after switching to independent circuit control.

### Upgrade from 1.3.x

Low demand protection and Low demand stop temperature are removed from circulation configuration. The heat pump thermostat demand model is unchanged. Existing Cold water stop temperature, restart thresholds, temperature sources, delays, pumps and saved suspensions are retained. For a configuration with only the former low-demand protection enabled, CMS enables Cold water protection using its already configured Cold water stop temperature (not the obsolete residual threshold). This makes that protection apply regardless of demand; review it in monitor mode before resuming automatic control. If both were disabled, Cold water protection stays disabled. Obsolete option values are ignored on load and removed from circulation options on the next configuration save. Existing entity IDs are retained.

### Entity cleanup in 1.4.1

`binary_sensor.cms_circulation_block_low_demand` is removed in every mode. In independent circuit mode, `binary_sensor.cms_circulation_allowed` and `binary_sensor.cms_circulation_block_cold_water` are also removed: use each circuit's permission and diagnostic attributes instead. System-wide diagnostics move to `sensor.cms_circulation_status`. CMS removes only obsolete entities owned by its own config entry on setup/reload. Room entities, pump selections, saved suspension records and control policies are unchanged. Review any external dashboard, template or automation references to the retired entities before upgrading. Existing recorder history is not explicitly purged by CMS.

### Diagnostics and reliability

- `binary_sensor.cms_circulation_block_defrost` and `binary_sensor.cms_circulation_block_dhw` expose global protection decisions.
- `sensor.cms_circulation_status` (independent circuit mode) reports controller status, including active/unknown blockers, saved pump states, last error, shared feed temperature and circuit details. It is not a pump switch or a circulation permission.
- Legacy shared-controller mode retains `binary_sensor.cms_circulation_allowed` and `binary_sensor.cms_circulation_block_cold_water` until independent circuits are configured.
- `binary_sensor.cms_circulation_<switch_object_id>_allowed` exposes per-pump decisions, temperatures, suspension and retry status. Each circuit has its own logical device.
- `sensor.cms_activity` reports significant changes and the most recent 30 messages in memory. Long-term CMS Activity entries use the Home Assistant Logbook and Recorder. Repeated identical outcomes are suppressed.

Only one pump controller is active at a time. It saves running pump states before suspension, handles overlapping protections, and uses event-driven updates plus a 15-second reconciliation interval. Unknown inputs cannot authorize recovery. Previously off pumps are not automatically started. Existing group snapshots are decoded into individual durable suspension records when switching to independent control. New snapshots include recovery phases and retry deadlines; do not downgrade while a circuit is suspended. Disable control and resolve outstanding suspensions before removing or replacing managed switches. Manual OFF intent while already suspended cannot be inferred. Monitor mode does not write pump commands, even when a snapshot exists. Unloading never starts pumps. Snapshots survive normal restarts, not necessarily abrupt disk failure. Switch state acknowledgement is not proof of water flow. No native safety interlock is replaced. CMS does not request heat to clear a circulation protection.

### Raw configuration labels after an update

If configuration displays identifiers such as `local_low_demand` or `residual_stop`, Home Assistant may be using older cached translation resources. CMS refreshes its own backend translations on setup/reload using the public Home Assistant invalidation API where available. Close the configuration dialog and refresh the browser after updating/reloading CMS. If the labels remain raw, restart Home Assistant and refresh the browser; older Core releases without the public invalidation API need a restart. This does not change saved options or circulation policies.
