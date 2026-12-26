# Changelog

## 3.0.2

### Changed
* **Temperature automation:** The room setpoint can now be set in **0.5 K steps** (10 to 26 °C, previously 1 K). The number entity, the card (+/−, drag dial) and the stored value snap to 0.5 K; a previously stored whole-number value stays valid.

### Tests
* New test for snapping to 0.5 K and to the range; Home Assistant tests for the number and the restart adapted.

### Internal
* Version in `manifest.json` and card set to 3.0.2.

## 3.0.1

Evaluation of the first day with the temperature automation (30 h, setpoint 18 °C: mean 17.94 °C, 96 % within ±0.5 K, Hz controller still clean) and of 6 defrost cycles with the warm sensor (+0.4 K).

### Changed
* **Defrost:** After the hold phase, the **working point from before the defrost** is restored (`State.pre_defrost_output`) instead of stepping the warm defrost value (setpoint + 0.4 K) down in 0.3 K steps. In all 6 cycles the working point before the defrost and 40 min after it was 17.3 to 17.7 °C, but in between the controller drove down to 17.0 to 17.1 °C. That caused an undershoot of the frequency (20 to 40 Hz) and later an overshoot (+6 to +12 Hz above target). The restore counts like a step (the unit's reaction is awaited, it is not counted into the learned values). If a new defrost starts during the hold phase, the original working point is kept. It is also restored when switching off or pausing in the middle of a defrost. Hold duration (240 s) and the warm defrost value are unchanged.
* **Temperature automation:** The 2-hour lock before a step in the opposite direction no longer applies if the room is currently (median of the last 20 min) at least 0.5 K on the opposite side. Then only the 45 min interval applies. On 19 Dec this would have brought the increase after a sudden temperature drop forward by 1 hour (10:11 instead of 11:11). In the house model the control quality in steady operation is unchanged.

### Tests
* 5 new tests for the working point after defrost, the reversal lock was split into 2 tests (small deviation: lock applies, large: lifted).
* The period 18 Dec 09:35 to 19 Dec 11:30 was replayed through the calculation module of the automation with the real room data: its 14 steps coincide with the actual ones within ±5 min.

### Internal
* Version in `manifest.json` and card set to 3.0.1.

## 3.0.0

Major addition: a **temperature automation** on top of the unchanged Hz controller. Learned values are kept on update.

### New
* **Temperature automation:** New switch "Temperature automation" (can only be switched on while the Hz control is running and a real room sensor is configured) and a new number "Room setpoint (temperature automation)" (10 to 26 °C, 1 K). The setpoint is not sent to the air conditioner. The automation changes the target frequency very slowly until the room temperature fits:
  * Last hour of history as 10-minute medians, robust estimate (Theil-Sen) of level and trend, forecast in 90 min.
  * Forecast above setpoint + 0.3 K: −5 Hz, below setpoint − 0.3 K: +5 Hz, 10 Hz at a deviation of 1.5 K or more.
  * A deviation must persist for 30 min (door/window trigger nothing), at least 45 min between steps, 2 h before a step in the opposite direction, no further regulation if the room reaches the setpoint by itself within 6 h.
  * Lower limit: learned minimum modulation as without the automation, no fixed upper limit. Pause during defrost, hold phase, overheat, missing data.
  * Switching off restores the target frequency from before switching on. Switching off the Hz control ends the automation.
  * State, room setpoint, remembered target frequency and the history survive restarts.
  * New diagnostic sensor "Temperature automation status" (`off`, `collecting`, `ok`, `heat_more`, `heat_less`, `limit`, `blocked`, `no_sensor`) with attributes room temperature, trend, forecast, next step.
* **Card:** The thermostat is greyed out while the Hz control is active (shows the unit's setpoint). Below "Hz control" there is the "Temperature automation" switch. When it is on, the thermostat is usable (room setpoint, 10 to 26 °C, 1 K) and shows the real room temperature, with status, forecast, trend and wait time below.

### Changed
* **Defrost:** During defrost and the hold phase afterwards, the simulated sensor is held at setpoint + 0.4 K (`DEFROST_WARM_OFFSET_K` in `regelung.py`, never colder than the previous value) so that the unit does not overshoot upwards after defrost. The controller then continues normally from the warm value. This is the only change to the control core.

### Update notes
* For the temperature automation, enter the **real room temperature sensor** in the options (e.g. `sensor.climacontrol_proart_srk35_sensor_temperatur`). Without it, the switch cannot be turned on.
* The room setpoint of the automation is independent of the air conditioner's setpoint. The unit's setpoint remains the basis of the Hz controller.

### Tests
* New: `tests/test_raumregelung.py` (20 tests of the calculation module) and 8 Home Assistant tests for switch, number, restart and wiring. Defrost tests adapted to the new behaviour, the plant model in `test_deckel.py` has an adjustable thermo-off distance.

### Internal
* New module `raumregelung.py` (no Home Assistant), new entities in `switch.py`, `number.py`, `sensor.py`, translations de/en, version in `manifest.json` and card set to 3.0.0.

## 2.5.1

### Fixed
* **Wrongly learned minimum modulation (e.g. 120 Hz):** The stagnation detection mistook a high frequency for the minimum modulation when the compressor did not respond to the sensor. This happens, for example, when the controller starts while another indoor unit holds the frequency up. The controller then kept the "minimum" of 119.7 Hz and ran at full load for about an hour. Two causes are fixed:
  * It now only learns if the frequency is at most `min(60 Hz, effective target + 10 Hz)`. If the compressor runs far above that (start-up, defrost, another indoor unit), it is not the minimum modulation.
  * The stagnation now counts real time (at least 180 s or 2 × reaction time) instead of ticks. Event-driven extra ticks (e.g. when the climate entity is switched on) used to count like full one-minute ticks, so the AC counted as "stagnating" after 72 s instead of 3 minutes, before it could even react to the sensor.
* The stagnation time is reset on pause, off and fault (`State.reset_observation()`).

### Tests
* 4 new tests (replay of the incident, real time instead of ticks, normal operation still learns after 3 one-minute ticks, reset of the stagnation time).

### Internal
* `step()` optionally accepts `dt_s` (real time since the last step). The controller supplies it from the monotonic clock (capped at 5 cycles, 0 after pause/start).
* Version in `manifest.json` and in the card set to 2.5.1.

## 2.5.0

Changes compared to 2.4.5. Learned values are kept on update, there are no new options.

### New
* **Feed-forward on large target jumps:** If the target frequency changes by at least 4 Hz, the controller immediately shifts the sensor value by 60 % of the distance expected from the learned gain (at most 1.0 K). The normal control loop trims the rest in small steps. This shortens settling after large jumps (about 1 to 6 minutes in the plant model).
  * Does not act for errors below 4 Hz, during defrost and the post-defrost phase, with a stopped compressor, on first start without an output value, and when the compressor is already accelerating strongly towards the target.
  * If the target is below the minimum modulation, it never goes warmer than the safe hold offset.
  * The jump is not counted as a single step in the learned gain.
  * Constants in the code (`regelung.py`): `FF_GAIN` (0.6), `FF_MAX_K` (1.0), `FF_MIN_JUMP_HZ` (4.0).

### Changed
* **Learned minimum Hz on target change:** The minimum is now only discarded if the new target is *below* the learned minimum. A target above it (e.g. changing targets from PV logic) leaves it untouched, so the AC is no longer released for re-testing on every change. A change of the setpoint still resets it as before.

### Fixed
* **Stale step observation after pause, off or fault:** When switching off (or when the AC is not heating, or after the fault timeout), the observation of the last step stayed behind. After switching on again, the frequency change from the restart was counted as the reaction to that old step and the learned gain was learned wrongly (example: 15 → about 43 Hz/K). Observation, trend, frequency history, defrost flags and last running frequency are now reset (`State.reset_observation()`). Learned values and the last output are kept.

### Documentation
* README (de/en): The target frequency entity accepts 10 to 120 Hz, only the card limits it downwards; below the minimum modulation the controller regulates to it internally.
* README (de/en): Without a real room sensor, the overheat protection uses `current_temperature` of the climate entity. If it reports the simulated value (e.g. ProtoArt), it cannot detect real overheating. The room sensor is now also listed for the restart hold.
* README (de/en): The control cycle (60 s) and the fault timeout (10 min) are fixed presets.
* Docstring `regelung.py`: 5 instead of 4 pillars, matching the README.

### Tests
* 14 new core tests (feed-forward, minimum Hz rule, reset of the observation), 1 new Home Assistant test (pause discards the step observation).
* One existing test (`test_probing_and_reset_respect_configured_zone_floor`) was adapted to the new minimum Hz rule.

### Internal
* Version in `manifest.json` and in the card (`ac-pid-frequency-card.js`) set to 2.5.0.
