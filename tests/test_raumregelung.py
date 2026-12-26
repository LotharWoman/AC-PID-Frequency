"""Tests der Temperatur-Automatik (Rechenmodul, ohne Home Assistant)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

_PATH = Path(__file__).parent.parent / "custom_components" / "ac_pid_frequency" / "raumregelung.py"
_spec = importlib.util.spec_from_file_location("raumregelung", _PATH)
rr = importlib.util.module_from_spec(_spec)
sys.modules["raumregelung"] = rr
_spec.loader.exec_module(rr)

AutoState = rr.AutoState
evaluate = rr.evaluate

T0 = 1_700_000_000.0
SOLL = 21.0


def run(state, minutes, temp, setpoint=SOLL, target=50.0, min_hz=30.0, max_hz=120.0,
        blocked=False, start=0):
    """Eine Minute pro Takt: Messwert aufnehmen, bewerten, Schritt übernehmen."""
    steps = []
    res = None
    for m in range(start, start + minutes):
        now = T0 + m * 60
        value = temp(m) if callable(temp) else temp
        state.add_sample(now, value)
        res = evaluate(state, now, setpoint, target, min_hz, max_hz, blocked)
        if res.new_target is not None:
            steps.append((m, res.new_target))
            target = res.new_target
    return steps, res, target


def armed():
    s = AutoState()
    s.arm_first_step(T0)
    return s


def test_without_data_there_is_no_sensor_status():
    assert evaluate(AutoState(), T0, SOLL, 50.0, 30.0, 120.0).status == rr.AUTO_NO_SENSOR


def test_collects_history_before_regulating():
    s = armed()
    _, res, _ = run(s, 20, 19.4)
    assert res.status == rr.AUTO_COLLECTING and res.new_target is None
    _, res, _ = run(s, 20, 19.4, start=20)
    assert res.status != rr.AUTO_COLLECTING


def test_stale_sensor_pauses_regulation():
    s = armed()
    run(s, 60, 19.4)
    res = evaluate(s, T0 + 80 * 60, SOLL, 50.0, 30.0, 120.0)  # 21 min ohne Messwert
    assert res.status == rr.AUTO_NO_SENSOR and res.new_target is None


def test_inside_deadband_nothing_happens():
    s = armed()
    steps, res, _ = run(s, 120, SOLL + 0.2)
    assert steps == [] and res.status == rr.AUTO_OK


def test_too_cold_raises_target_by_5hz_after_confirmation():
    s = armed()
    steps, res, target = run(s, 100, SOLL - 1.0)  # 1,0 K zu kalt, keine große Abweichung
    assert len(steps) == 1  # Pause von 45 min zwischen zwei Schritten
    minute, new = steps[0]
    assert new == 55.0
    # frühestens nach dem Sammeln (30 min Verlauf) plus 30 min Bestätigung
    assert minute >= 50


def test_big_deviation_uses_10hz_steps():
    s = armed()
    steps, _, _ = run(s, 100, SOLL - 1.6)
    assert steps[0][1] == 60.0


def test_too_warm_lowers_target():
    s = armed()
    steps, _, _ = run(s, 100, SOLL + 1.0)
    assert steps[0][1] == 45.0


def test_never_goes_below_min_hz():
    s = armed()
    steps, res, target = run(s, 150, SOLL + 1.0, target=40.0, min_hz=40.0)
    assert steps == [] and target == 40.0
    assert res.status == rr.AUTO_LIMIT


def test_target_below_min_uses_effective_target_as_base():
    """Ziel 30 bei Mindestmodulation 40: Maßgeblich ist 40, der Schritt führt auf 45."""
    s = armed()
    steps, _, _ = run(s, 100, SOLL - 1.0, target=30.0, min_hz=40.0)
    assert steps[0][1] == 45.0


def test_never_goes_above_max_hz():
    s = armed()
    steps, res, target = run(s, 150, SOLL - 1.0, target=120.0)
    assert steps == [] and target == 120.0 and res.status == rr.AUTO_LIMIT


def test_pause_between_steps_and_status_shows_wait():
    s = armed()
    steps, res, _ = run(s, 70, SOLL - 1.0)
    assert len(steps) == 1
    assert res.status == rr.AUTO_MORE and res.new_target is None
    assert res.next_step_in_s is not None and res.next_step_in_s > 0


def test_second_step_follows_after_interval():
    s = armed()
    steps, _, _ = run(s, 160, SOLL - 1.0)
    assert len(steps) >= 2
    assert steps[1][0] - steps[0][0] >= rr.MIN_INTERVAL_S / 60.0 - 1


def _steps_with_phase2(temp2):
    s = armed()
    steps, _, target = run(s, 100, SOLL - 1.0)  # erst zu kalt: Anhebung
    assert steps and steps[0][1] > 50.0
    later, _, _ = run(s, 260, temp2, target=target, start=100)
    return steps + later


def _reversal_gaps(allsteps):
    gaps = []
    targets = [50.0] + [t for _, t in allsteps]
    for i in range(1, len(allsteps)):
        before = targets[i] - targets[i - 1]
        after = targets[i + 1] - targets[i]
        if before * after < 0:
            gaps.append(allsteps[i][0] - allsteps[i - 1][0])
    return gaps


def test_reversal_needs_longer_pause_for_small_deviation():
    """Bei einer aktuellen Abweichung unter 0,5 K gilt nach einer Anhebung die 2-h-Wechselsperre."""

    def temp(m):  # in einer Stunde von 1 K zu kalt auf 0,4 K zu warm
        return SOLL - 1.0 + min(max((m - 100) / 60.0, 0.0), 1.0) * 1.4

    gaps = _reversal_gaps(_steps_with_phase2(temp))
    assert gaps, "es muss einen Richtungswechsel geben"
    assert min(gaps) >= rr.REVERSAL_LOCK_S / 60.0 - 1


def test_reversal_lock_is_lifted_for_large_current_deviation():
    """Ist der Raum aktuell mindestens 0,5 K zu warm, darf die Absenkung nach dem Intervall von
    45 min kommen, ohne die 2-h-Sperre abzuwarten (Beispiel: plötzlicher Temperatursturz)."""

    def temp(m):  # in einer Stunde von 1 K zu kalt auf 1,2 K zu warm
        return SOLL - 1.0 + min(max((m - 100) / 60.0, 0.0), 1.0) * 2.2

    gaps = _reversal_gaps(_steps_with_phase2(temp))
    assert gaps
    assert min(gaps) < rr.REVERSAL_LOCK_S / 60.0 - 1
    assert min(gaps) >= rr.MIN_INTERVAL_S / 60.0 - 1


def test_open_door_or_window_does_not_trigger_a_step():
    """Eine 15-minütige Störung von -1 K im Messwert darf nichts auslösen."""
    s = armed()

    def temp(m):
        return SOLL - 1.0 if 80 <= m < 95 else SOLL

    steps, _, _ = run(s, 240, temp)
    assert steps == []


def test_blocked_state_prevents_steps():
    s = armed()
    steps, res, _ = run(s, 100, SOLL - 1.0, blocked=True)
    assert steps == [] and res.status == rr.AUTO_BLOCKED


def test_no_further_step_if_room_approaches_target_by_itself():
    """Steigt der Raum schon so, dass er das Soll in wenigen Stunden erreicht, wird nicht angehoben."""
    s = armed()
    steps, res, _ = run(s, 120, lambda m: 20.0 + 0.5 * m / 60.0 - 0.0)  # +0,5 K/h
    assert steps == []
    assert res.status == rr.AUTO_OK


def test_robust_median_per_bucket():
    s = AutoState()
    for i, value in enumerate([20.0, 20.0, 25.0, 20.0, 20.0]):
        s.add_sample(T0 + i * 60, value)
    s.add_sample(T0 + 700, 20.0)  # nächstes 10-Minuten-Fenster: schließt das erste ab
    assert len(s.buckets) == 1 and s.buckets[0][1] == 20.0


def test_first_step_waits_after_switching_on():
    s = AutoState()
    # Verlauf schon vorhanden (Hz-Regelung lief), dann wird die Automatik eingeschaltet
    run(s, 90, SOLL - 1.0)
    s.arm_first_step(T0 + 89 * 60)
    steps, _, _ = run(s, 30, SOLL - 1.0, start=90)
    first = steps[0][0] if steps else None
    assert first is None or first - 89 >= rr.FIRST_STEP_DELAY_S / 60.0 - 1


def test_export_and_load_roundtrip_and_cleanup():
    s = armed()
    run(s, 90, 20.5)
    s.last_step_ts, s.last_step_dir = T0 + 3000, 1
    data = s.export()
    loaded = AutoState()
    loaded.load(data, T0 + 90 * 60)
    assert loaded.buckets == s.buckets
    assert loaded.last_step_ts == T0 + 3000 and loaded.last_step_dir == 1
    # veraltete Messwerte (älter als das Fenster) und Müll werden verworfen
    old = AutoState()
    old.load(
        {"buckets": [[T0, 20.0], ["x", 1], [T0 + 90 * 60 + 99999, 20.0], None], "last_step_ts": "kaputt"},
        T0 + 5 * 3600,
    )
    assert old.buckets == [] and old.last_step_ts is None
    AutoState().load(None, T0)  # darf nicht fehlschlagen


def test_converges_in_house_model_without_hunting():
    """Einfaches Hausmodell (träge, Außentemperatur 3 °C): Die Automatik regelt auf das Soll,
    ohne dauernd Schritte zu machen."""
    s = armed()
    temp, hz, steps = 19.5, 45.0, 0
    for m in range(36 * 60):
        now = T0 + m * 60
        s.add_sample(now, temp)
        res = evaluate(s, now, SOLL, hz, 30.0, 120.0)
        if res.new_target is not None:
            hz, steps = res.new_target, steps + 1
        temp += ((0.055 * hz - 0.2 * (temp - 3.0)) / 3.0) / 60.0
    assert abs(temp - SOLL) <= 0.6
    assert steps <= 14


def test_setpoint_snaps_to_half_degrees_and_range():
    assert rr.snap_setpoint(23.4, 10, 26) == 23.5
    assert rr.snap_setpoint(23.2, 10, 26) == 23.0
    assert rr.snap_setpoint(23.74, 10, 26) == 23.5
    assert rr.snap_setpoint(23.76, 10, 26) == 24.0
    assert rr.snap_setpoint(22, 10, 26) == 22.0
    assert rr.snap_setpoint(9.0, 10, 26) == 10.0
    assert rr.snap_setpoint(40.0, 10, 26) == 26.0

