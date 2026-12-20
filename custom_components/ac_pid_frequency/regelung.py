"""Intelligenter, selbstlernender Regelkern für AC PID Frequency.

Reine Logik ohne Home-Assistant-Abhängigkeit, vollständig testbar.

Besonderheiten dieses Algorithmus:
* Adaptive Totzeit & Reaktionszeit: Lernt dynamisch die Ansprechzeit (z. B. 60–180 s)
  und Verstärkung (Hz/K) der Klimaanlage aus ihren echten Sprungantworten.
* Momentum-Erkennung (Trend): Bewegt sich die Frequenz bereits mit genügend Dynamik
  in Richtung Ziel, wird geduldig abgewartet statt vorzeitig nachzulegen.
* Dynamische Mindestmodulations-Erkennung & Abschaltschutz (5-Säulen-Prinzip):
  1. Wetterzonen-Trennung (2D-Minimum je Außentemperaturbereich).
  2. User-Trigger: Bei Änderung der Soll-Temperatur oder wenn das neue Ziel-Hz unter
     dem gelernten Minimum liegt, wird das gelernte Minimum freigegeben, sodass die
     Anlage neu testen darf. Ein neues Ziel oberhalb des Minimums lässt es unberührt.
  3. Wetter-Delta-Trigger (Standard >= 5 K Änderung): Gibt bei deutlichem Wetterwechsel
     die Mindestmodulation automatisch zur Re-Validierung frei.
  4. Einstellbare Untergrenze je Zone: Start-, Rücksetz- und Untergrenzwert der Mindest-Hz.
  5. Soft Probing (Standard 240 min): Nach 4 Stunden stabiler Mindestmodulation testet
     der Regler sanft, ob der Kompressor inzwischen tiefer mitgehen kann.
  Liegt die Soll-Hz unterhalb der Mindestmodulation, wird die Anlage stabil gehalten
  und gegen Thermo-Off (Ausgehen) geschützt.
* Vollständige Defrost- & Erholungsphasen-Behandlung:
  Während der Abtauung und in einer anschließenden Nach-Abtau-Stabilisierungsphase
  (240 s) pausieren Regelung und Trendberechnung vollständig.
* Wetterabhängiges 2D-Arbeitspunkt-Lernen:
  Lernt für Außentemperaturzonen (Frost, Übergang, Mild) und Frequenzbereiche kontinuierlich
  den passenden Grund-Offset und speichert ihn dauerhaft.
* Thermischer Überhitzungsschutz:
  Drosselt die Frequenz sanft, wenn der reale Raum zu warm wird.
* Vorsteuerung bei großen Zielsprüngen:
  Ändert sich das Ziel-Hz um mindestens FF_MIN_JUMP_HZ, wird der Ausgang sofort um einen
  Teil (FF_GAIN) der aus der erlernten Verstärkung erwarteten Strecke verschoben. Den Rest
  übernimmt die normale Regelung in kleinen Schritten.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field


# Vorsteuerung bei Zielsprüngen
FF_GAIN = 0.6           # Anteil der erwarteten Strecke, der sofort gestellt wird (Rest: Regelung)
FF_MAX_K = 1.0          # K, größte Vorsteuerung je Zielsprung
FF_MIN_JUMP_HZ = 4.0    # Hz, kleinere Zielsprünge regelt der normale Schrittbetrieb


def round1(value: float) -> float:
    """Kaufmännisch auf 0,1 runden (nicht Banker's rounding)."""
    return math.floor(value * 10.0 + 0.5) / 10.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


# Reglerzustände
MODE_RAISE = "raise"        # Frequenz zu niedrig -> Sensor schrittweise kälter
MODE_LOWER = "lower"        # Frequenz zu hoch -> Sensor wärmer
MODE_HOLD = "hold"          # Im Totband -> stabil halten & lernen
MODE_MIN_MOD = "min_mod"    # Ziel unter Mindestmodulation -> stabil auf Minimum halten
MODE_DEFROST = "defrost"    # Abtauung -> pausiert
MODE_POST_DEFROST = "post_defrost"  # Haltephase nach dem Abtauen -> pausiert
POST_DEFROST_HOLD_S = 240.0  # Dauer der Haltephase nach dem Abtauen
# TESTVERSION: Während der Abtauung (und der Haltephase danach) wird der Sensor auf
# Soll + DEFROST_WARM_OFFSET_K gesetzt, damit die Anlage nach dem Abtauen nicht nach oben
# überschwingt. Ist die Ausgabe schon wärmer, bleibt sie unverändert. Nach der Haltephase wird
# der Arbeitspunkt von vor dem Abtauen wiederhergestellt, danach regelt der Regler normal.
DEFROST_WARM_OFFSET_K = 0.4
MODE_OVERHEAT = "overheat"  # Raum überhitzt -> thermischer Schutz aktiv
MODE_RESTART_WAIT = "restart_wait"  # Kompressor aus, Raum noch zu warm -> kein Neustart-Anschub

# Außentemperatur-Bins
OUTDOOR_BIN_COLD = "cold"      # < 2 °C (Frost / Winter)
OUTDOOR_BIN_NORMAL = "normal"  # 2 .. 10 °C (Übergang)
OUTDOOR_BIN_WARM = "warm"      # > 10 °C (Mild)
OUTDOOR_BIN_NONE = "none"      # kein Außensensor verfügbar

OUTDOOR_BINS = [OUTDOOR_BIN_COLD, OUTDOOR_BIN_NORMAL, OUTDOOR_BIN_WARM, OUTDOOR_BIN_NONE]

# Frequenz-Bins
FREQ_BIN_LOW = "low"            # < 28 Hz
FREQ_BIN_MID_LOW = "mid_low"    # 28 .. 38 Hz
FREQ_BIN_MID_HIGH = "mid_high"  # 38 .. 50 Hz
FREQ_BIN_HIGH = "high"          # >= 50 Hz

FREQ_BINS = [FREQ_BIN_LOW, FREQ_BIN_MID_LOW, FREQ_BIN_MID_HIGH, FREQ_BIN_HIGH]

# Standard-Offsets (K) je (Outdoor-Bin, Freq-Bin):
DEFAULT_LEARNED_OFFSETS: dict[str, dict[str, float]] = {
    OUTDOOR_BIN_COLD: {
        FREQ_BIN_LOW: 0.25,
        FREQ_BIN_MID_LOW: 0.45,
        FREQ_BIN_MID_HIGH: 0.65,
        FREQ_BIN_HIGH: 0.85,
    },
    OUTDOOR_BIN_NORMAL: {
        FREQ_BIN_LOW: 0.15,
        FREQ_BIN_MID_LOW: 0.35,
        FREQ_BIN_MID_HIGH: 0.50,
        FREQ_BIN_HIGH: 0.70,
    },
    OUTDOOR_BIN_WARM: {
        FREQ_BIN_LOW: 0.10,
        FREQ_BIN_MID_LOW: 0.25,
        FREQ_BIN_MID_HIGH: 0.40,
        FREQ_BIN_HIGH: 0.55,
    },
    OUTDOOR_BIN_NONE: {
        FREQ_BIN_LOW: 0.15,
        FREQ_BIN_MID_LOW: 0.35,
        FREQ_BIN_MID_HIGH: 0.50,
        FREQ_BIN_HIGH: 0.70,
    },
}

# Basis-Mindestmodulation je Außentemperaturzone (wird bei Reset / Wettertrigger angesetzt)
# Plausibilitätsgrenzen für das Lernen der Mindestmodulation beim Kompressor-Stopp
MIN_HZ_LEARN_FLOOR = 10.0   # darunter wird nichts gelernt
MIN_HZ_LEARN_CEIL = 60.0    # darüber ist ein Stopp kein Mindestmodulations-Hinweis
MIN_HZ_LEARN_MARGIN = 10.0  # letzte Hz höchstens so viel über dem Ziel
STAGNATION_MIN_S = 180.0    # Sekunden, die die Stagnation mindestens anhalten muss (echte Zeit)

DEFAULT_MIN_HZ_MAP: dict[str, float] = {
    OUTDOOR_BIN_COLD: 24.0,    # Frost: Mindestgrenze herstellerseitig oft höher
    OUTDOOR_BIN_NORMAL: 18.0,  # Übergang: typisch 18-24 Hz
    OUTDOOR_BIN_WARM: 14.0,    # Mild: Kompressor kann oft sehr weit runter
    OUTDOOR_BIN_NONE: 18.0,
}

# Basis-Halteoffset je Außentemperaturzone
DEFAULT_MIN_OFFSET_MAP: dict[str, float] = {
    OUTDOOR_BIN_COLD: 0.20,
    OUTDOOR_BIN_NORMAL: 0.15,
    OUTDOOR_BIN_WARM: 0.10,
    OUTDOOR_BIN_NONE: 0.15,
}


def get_outdoor_bin(temp: float | None) -> str:
    """Ermittelt den Außentemperaturbereich."""
    if temp is None:
        return OUTDOOR_BIN_NONE
    if temp < 2.0:
        return OUTDOOR_BIN_COLD
    if temp <= 10.0:
        return OUTDOOR_BIN_NORMAL
    return OUTDOOR_BIN_WARM


def get_freq_bin(target_hz: float) -> str:
    """Ermittelt den Frequenzbereich."""
    if target_hz < 28.0:
        return FREQ_BIN_LOW
    if target_hz < 38.0:
        return FREQ_BIN_MID_LOW
    if target_hz < 50.0:
        return FREQ_BIN_MID_HIGH
    return FREQ_BIN_HIGH


@dataclass(frozen=True)
class Params:
    """Minimale Regelparameter (auf das Notwendige reduziert)."""

    interval_s: float = 60.0              # Regeltakt in Sekunden
    max_offset: float = 2.0               # K, Sicherheitsgrenze: Sensor bleibt in Soll ± max_offset
    max_room_overheat: float = 1.0        # K, maximale Raumüberhitzung vor Drosselung
    deadband_hz: float = 2.0              # Hz, Totband um Ziel-Frequenz
    learning_rate: float = 0.15           # Exponentielle Glättung beim Lernen im Totband
    weather_trigger_delta_k: float = 5.0  # K, Außentemperaturänderung für Re-Validierung
    probe_interval_min: float = 240.0     # min, Zeit auf Mindestmodulation vor Soft Probing
    min_hz_cold: float = 24.0             # Hz, Start-/Untergrenze der Mindest-Hz je Außenzone
    min_hz_normal: float = 18.0
    min_hz_warm: float = 14.0
    restart_margin_k: float = 0.0         # K, Neustart-Anschub erst wenn Raum < Soll + Abstand

    def default_min_hz(self, outdoor_bin: str) -> float:
        """Eingestellte Start-/Untergrenze der Mindest-Hz für die Außenzone."""
        if outdoor_bin == OUTDOOR_BIN_COLD:
            return self.min_hz_cold
        if outdoor_bin == OUTDOOR_BIN_WARM:
            return self.min_hz_warm
        return self.min_hz_normal  # Übergang und "kein Außensensor"

    def min_hz_map(self) -> dict[str, float]:
        """Die eingestellten Mindest-Hz für alle Zonen (Form wie DEFAULT_MIN_HZ_MAP)."""
        return {b: float(self.default_min_hz(b)) for b in OUTDOOR_BINS}


@dataclass
class State:
    """Gedächtnis und dynamischer Lernzustand des Reglers (persistent)."""

    output: float | None = None
    time_since_last_step: float = 0.0
    stable_cycles: int = 0
    last_target_hz: float | None = None
    last_setpoint: float | None = None
    last_outdoor_temp_learned: float | None = None
    min_mod_steady_seconds: float = 0.0

    hz_prev1: float | None = None
    hz_prev2: float | None = None
    trend: float = 0.0
    current_outdoor_bin: str = OUTDOOR_BIN_NONE
    current_freq_bin: str = FREQ_BIN_MID_LOW
    current_learned_offset: float = 0.35
    learned_table: dict[str, dict[str, float]] = field(
        default_factory=lambda: copy.deepcopy(DEFAULT_LEARNED_OFFSETS)
    )

    # --- Selbstlernende Mindestmodulation je Außentemperaturzone ---
    learned_min_table: dict[str, float] = field(
        default_factory=lambda: copy.deepcopy(DEFAULT_MIN_HZ_MAP)
    )
    learned_min_offset_table: dict[str, float] = field(
        default_factory=lambda: copy.deepcopy(DEFAULT_MIN_OFFSET_MAP)
    )

    # --- Selbstlernende Anlagendynamik ---
    learned_reaction_time: float = 90.0 # Erlernte Reaktionszeit (s)
    learned_sensitivity: float = 15.0   # Erlernte Verstärkung (Hz je Kelvin)

    # Schrittbeobachtung
    last_step_delta: float = 0.0
    hz_at_last_step: float | None = None

    # Abtau-Status
    was_defrosting: bool = False
    post_defrost_remaining: float = 0.0
    pre_defrost_output: float | None = None  # Arbeitspunkt vor dem Abtauen (wird danach wiederhergestellt)

    # Beobachtungen vor Abschaltung / Stagnation
    last_running_hz: float | None = None
    low_hz_stagnation_s: float = 0.0
    effective_target_hz: float = 30.0

    @property
    def learned_min_hz(self) -> float:
        """Liefert die erlernte Mindestmodulation für die aktuelle Außentemperaturzone."""
        return self.learned_min_table.get(self.current_outdoor_bin, 18.0)

    @learned_min_hz.setter
    def learned_min_hz(self, val: float) -> None:
        self.learned_min_table[self.current_outdoor_bin] = val

    @property
    def learned_min_offset(self) -> float:
        """Liefert den Halte-Offset für die aktuelle Außentemperaturzone."""
        return self.learned_min_offset_table.get(self.current_outdoor_bin, 0.15)

    @learned_min_offset.setter
    def learned_min_offset(self, val: float) -> None:
        self.learned_min_offset_table[self.current_outdoor_bin] = val

    def reset_observation(self) -> None:
        """Verwirft laufende Beobachtungen (nach Pause, Aus oder Störung).

        Gelernte Werte und die letzte Ausgabe bleiben erhalten. Eine alte Schrittbeobachtung
        darf nach dem Wiedereinschalten nicht mehr ausgewertet werden, sonst würde eine
        Frequenzänderung durch das Wiederanlaufen als Reaktion auf einen alten Schritt
        gewertet und die Verstärkung falsch gelernt.
        """
        self.hz_prev1 = None
        self.hz_prev2 = None
        self.trend = 0.0
        self.last_step_delta = 0.0
        self.hz_at_last_step = None
        self.was_defrosting = False
        self.post_defrost_remaining = 0.0
        if self.pre_defrost_output is not None and self.output is not None:
            self.output = self.pre_defrost_output  # nicht auf dem warmen Abtauwert stehen bleiben
        self.pre_defrost_output = None
        self.last_running_hz = None
        self.low_hz_stagnation_s = 0.0

    def reset_learning(self, min_hz_defaults: dict | None = None) -> None:
        """Setzt alle gelernten Tabellen und Anlageneigenschaften auf Werkseinstellungen zurück."""
        self.learned_table = copy.deepcopy(DEFAULT_LEARNED_OFFSETS)
        self.learned_min_table = copy.deepcopy(min_hz_defaults or DEFAULT_MIN_HZ_MAP)
        self.learned_min_offset_table = copy.deepcopy(DEFAULT_MIN_OFFSET_MAP)
        self.learned_reaction_time = 90.0
        self.learned_sensitivity = 15.0
        self.stable_cycles = 0
        self.last_step_delta = 0.0
        self.hz_at_last_step = None
        self.low_hz_stagnation_s = 0.0
        self.last_running_hz = None
        self.min_mod_steady_seconds = 0.0
        self.last_outdoor_temp_learned = None

    def reset_min_hz(self, min_hz_defaults: dict | None = None) -> None:
        """Setzt nur die erlernte Mindestmodulation auf die eingestellten Basiswerte zurück."""
        self.learned_min_table = copy.deepcopy(min_hz_defaults or DEFAULT_MIN_HZ_MAP)
        self.learned_min_offset_table = copy.deepcopy(DEFAULT_MIN_OFFSET_MAP)
        self.min_mod_steady_seconds = 0.0
        self.low_hz_stagnation_s = 0.0
        self.last_outdoor_temp_learned = None

    def load_learned_data(self, data: dict) -> None:
        """Lädt gespeicherte Lerndaten sicher."""
        if not isinstance(data, dict):
            return

        table = data.get("learned_table")
        if isinstance(table, dict):
            for obin in OUTDOOR_BINS:
                if obin in table and isinstance(table[obin], dict):
                    for fbin in FREQ_BINS:
                        if fbin in table[obin]:
                            try:
                                val = float(table[obin][fbin])
                                self.learned_table[obin][fbin] = round(val, 2)
                            except (ValueError, TypeError):
                                pass

        min_table = data.get("learned_min_table")
        if isinstance(min_table, dict):
            for obin in OUTDOOR_BINS:
                if obin in min_table:
                    try:
                        self.learned_min_table[obin] = _clamp(float(min_table[obin]), 10.0, 60.0)
                    except (ValueError, TypeError):
                        pass
        elif "learned_min_hz" in data:
            try:
                single_min = _clamp(float(data["learned_min_hz"]), 10.0, 60.0)
                for obin in OUTDOOR_BINS:
                    self.learned_min_table[obin] = single_min
            except (ValueError, TypeError):
                pass

        min_off_table = data.get("learned_min_offset_table")
        if isinstance(min_off_table, dict):
            for obin in OUTDOOR_BINS:
                if obin in min_off_table:
                    try:
                        self.learned_min_offset_table[obin] = _clamp(
                            float(min_off_table[obin]), 0.05, 2.0
                        )
                    except (ValueError, TypeError):
                        pass

        for key, attr, low, high in [
            ("learned_reaction_time", "learned_reaction_time", 30.0, 300.0),
            ("learned_sensitivity", "learned_sensitivity", 5.0, 50.0),
        ]:
            if key in data:
                try:
                    val = float(data[key])
                    setattr(self, attr, _clamp(val, low, high))
                except (ValueError, TypeError):
                    pass

    def export_learned_data(self) -> dict:
        """Exportiert alle gelernten Kennwerte für die dauerhafte Speicherung."""
        return {
            "learned_table": self.learned_table,
            "learned_min_table": {k: round(v, 1) for k, v in self.learned_min_table.items()},
            "learned_min_offset_table": {
                k: round(v, 2) for k, v in self.learned_min_offset_table.items()
            },
            "learned_min_hz": round(self.learned_min_hz, 1),
            "learned_min_offset": round(self.learned_min_offset, 2),
            "learned_reaction_time": round(self.learned_reaction_time, 1),
            "learned_sensitivity": round(self.learned_sensitivity, 1),
        }


@dataclass(frozen=True)
class Result:
    """Ergebnis eines Regelschritts."""

    output: float            # Interner Wert
    published: float         # Gerundet auf 0,1 K für den Home-Assistant-Sensor
    offset: float            # Soll minus Ausgabewert (K, positiv = heizen)
    error_hz: float          # ziel_hz minus ist_hz
    mode: str                # raise / lower / hold / min_mod / defrost / post_defrost / overheat
    outdoor_bin: str         # Aktive Außentemperaturzone
    freq_bin: str            # Aktiver Frequenzbereich
    learned_offset: float    # Aktueller Erfahrungswert (K) für diesen Arbeitspunkt
    effective_target_hz: float  # Tatsächlich angesteuerte Ziel-Frequenz (geclampt an min_hz)
    learned_min_hz: float    # Aktuell gelernte Mindestmodulation der aktiven Zone


def step(
    p: Params,
    s: State,
    setpoint: float,
    hz: float,
    target_hz: float,
    outdoor_temp: float | None = None,
    room_temp: float | None = None,
    defrost: bool = False,
    real_room_temp: float | None = None,
    dt_s: float | None = None,
) -> Result:
    """Führt einen intelligenten, selbstlernenden Regelschritt aus.

    dt_s: echte Zeit seit dem letzten Regelschritt in Sekunden (None = Regeltakt). Wird nur für
    die Stagnations-Erkennung genutzt, damit ereignisgetriebene Zusatztakte nicht wie volle
    Takte zählen.
    """
    elapsed_s = p.interval_s if dt_s is None else max(0.0, dt_s)
    s.time_since_last_step += p.interval_s

    outdoor_bin = get_outdoor_bin(outdoor_temp)
    s.current_outdoor_bin = outdoor_bin

    low = setpoint - p.max_offset
    high = setpoint + p.max_offset

    # ==================================================================
    # 1. USER-TRIGGER & WETTER-DELTA-TRIGGER
    # ==================================================================
    # User-Trigger: Wurde die Soll-Hz oder die Soll-Temperatur vom User verändert?
    user_changed_target = (
        s.last_target_hz is not None and abs(target_hz - s.last_target_hz) >= 0.8
    )
    user_changed_setpoint = (
        s.last_setpoint is not None and abs(setpoint - s.last_setpoint) >= 0.2
    )

    # Liegt das neue Ziel unter dem gelernten Minimum, darf die Anlage neu testen. Ein Ziel
    # oberhalb des Minimums entwertet es nicht (z. B. PV-Logik mit wechselnden Zielen).
    target_under_min = user_changed_target and target_hz < s.learned_min_table.get(
        outdoor_bin, p.default_min_hz(outdoor_bin)
    )
    jump_hz = abs(target_hz - s.last_target_hz) if s.last_target_hz is not None else 0.0

    if user_changed_target or user_changed_setpoint:
        if user_changed_setpoint or target_under_min:
            # Mindestmodulation für diese Zone zurücksetzen, damit die Anlage aktiv neu testen darf
            # und ruhig einmalig ausgehen kann zum Neulernen
            s.learned_min_table[outdoor_bin] = p.default_min_hz(outdoor_bin)
        s.min_mod_steady_seconds = 0.0
        s.low_hz_stagnation_s = 0.0
        s.stable_cycles = 0
        s.time_since_last_step = s.learned_reaction_time

    # Vorsteuerung: Bei einem großen Zielsprung den Ausgang sofort um einen Teil der erwarteten
    # Strecke verschieben. Den Rest holt die normale Regelung in kleinen Schritten nach.
    if (
        user_changed_target
        and jump_hz >= FF_MIN_JUMP_HZ
        and s.output is not None
        and hz > 1.0
        and not defrost
        and not s.was_defrosting
        and s.post_defrost_remaining <= 0.0
    ):
        eff_ff = max(s.learned_min_hz, target_hz)
        err_ff = eff_ff - hz
        if s.hz_prev1 is not None:
            momentum = (hz - s.hz_prev1) * (60.0 / max(5.0, p.interval_s))
        else:
            momentum = 0.0
        # Läuft der Kompressor schon kräftig in Zielrichtung, nicht zusätzlich anschieben
        already_moving = abs(momentum) >= 1.0 and (momentum > 0) == (err_ff > 0)
        if abs(err_ff) >= 2.0 * p.deadband_hz and not already_moving:
            dk = _clamp(
                err_ff / max(5.0, s.learned_sensitivity) * FF_GAIN, -FF_MAX_K, FF_MAX_K
            )
            new_out = s.output - dk
            if target_hz < s.learned_min_hz:
                # Ziel unter der Mindestmodulation: nie wärmer als der sichere Halte-Offset
                new_out = min(new_out, setpoint - max(0.0, s.learned_min_offset - 0.1))
            new_out = _clamp(round1(new_out), low, high)
            if round1(new_out) != round1(s.output):
                s.output = new_out
                s.time_since_last_step = 0.0  # Reaktion der Anlage abwarten
                s.hz_prev1 = s.hz_prev2 = None
                s.trend = 0.0
                # Die große Vorsteuerung nicht als Einzelschritt in die Lernwerte einrechnen
                s.last_step_delta = 0.0
                s.hz_at_last_step = None

    s.last_setpoint = setpoint
    s.last_target_hz = target_hz

    # Wetter-Delta-Trigger (Standard >= 5 K Änderung)
    if outdoor_temp is not None:
        if s.last_outdoor_temp_learned is None:
            s.last_outdoor_temp_learned = outdoor_temp
        elif abs(outdoor_temp - s.last_outdoor_temp_learned) >= p.weather_trigger_delta_k:
            # Kältekreis-Bedingungen haben sich spürbar verändert -> Re-Validierung freigeben
            s.learned_min_table[outdoor_bin] = p.default_min_hz(outdoor_bin)
            s.last_outdoor_temp_learned = outdoor_temp
            s.min_mod_steady_seconds = 0.0

    # ==================================================================
    # 2. ABTAUUNG & POST-DEFROST STABILISIERUNG
    # ==================================================================
    if defrost:
        s.was_defrosting = True
        s.time_since_last_step = 0.0
        s.stable_cycles = 0
        s.hz_prev1 = s.hz_prev2 = None
        s.trend = 0.0
        s.last_step_delta = 0.0
        s.min_mod_steady_seconds = 0.0
        # Arbeitspunkt vor dem Abtauen merken (nur beim ersten Takt einer Abtauphase; beginnt
        # während der Haltephase eine neue Abtauung, bleibt der ursprüngliche Wert erhalten)
        if s.pre_defrost_output is None and s.output is not None:
            s.pre_defrost_output = s.output
        # Sensor leicht über Soll halten (nie kälter als bisher), die Haltephase danach
        # sendet denselben Wert weiter
        v_warm = setpoint + DEFROST_WARM_OFFSET_K
        v_out = v_warm if s.output is None else max(s.output, v_warm)
        v_out = _clamp(v_out, low, high)
        s.output = v_out
        freq_bin = get_freq_bin(target_hz)
        s.current_freq_bin = freq_bin
        learned_offset = s.learned_table[outdoor_bin][freq_bin]
        s.current_learned_offset = learned_offset
        return Result(
            output=v_out,
            published=round1(v_out),
            offset=round(setpoint - v_out, 2),
            error_hz=round(target_hz - hz, 1),
            mode=MODE_DEFROST,
            outdoor_bin=outdoor_bin,
            freq_bin=freq_bin,
            learned_offset=learned_offset,
            effective_target_hz=target_hz,
            learned_min_hz=s.learned_min_hz,
        )

    if s.was_defrosting:
        s.was_defrosting = False
        s.post_defrost_remaining = POST_DEFROST_HOLD_S
        s.time_since_last_step = 0.0
        s.hz_prev1 = s.hz_prev2 = None
        s.trend = 0.0

    if s.post_defrost_remaining > 0:
        s.post_defrost_remaining = max(0.0, s.post_defrost_remaining - p.interval_s)
        s.time_since_last_step = 0.0
        s.stable_cycles = 0
        v_out = s.output if s.output is not None else setpoint
        v_out = _clamp(v_out, low, high)
        freq_bin = get_freq_bin(target_hz)
        s.current_freq_bin = freq_bin
        learned_offset = s.learned_table[outdoor_bin][freq_bin]
        return Result(
            output=v_out,
            published=round1(v_out),
            offset=round(setpoint - v_out, 2),
            error_hz=round(target_hz - hz, 1),
            mode=MODE_POST_DEFROST,
            outdoor_bin=outdoor_bin,
            freq_bin=freq_bin,
            learned_offset=learned_offset,
            effective_target_hz=target_hz,
            learned_min_hz=s.learned_min_hz,
        )

    # Haltephase vorbei: Arbeitspunkt von vor dem Abtauen wiederherstellen, statt den warmen
    # Abtauwert in kleinen Schritten abzubauen (das führte zu Unterschwingen des Sensors und
    # danach der Frequenz). Wie bei einem Schritt wird die Reaktion der Anlage abgewartet.
    if s.pre_defrost_output is not None:
        s.output = _clamp(s.pre_defrost_output, low, high)
        s.pre_defrost_output = None
        s.time_since_last_step = 0.0
        s.hz_prev1 = s.hz_prev2 = None
        s.trend = 0.0
        s.last_step_delta = 0.0
        s.hz_at_last_step = None
        s.stable_cycles = 0

    # ==================================================================
    # 3. KOMPRESSOR-ABSCHALT-ERKENNUNG & MINDESTMODULATION LERNEN
    # ==================================================================
    compressor_off = hz <= 1.0

    if compressor_off and real_room_temp is not None and real_room_temp >= (
        setpoint + p.restart_margin_k
    ):
        # Kompressor steht und der echte Raum ist noch zu warm: Der Stopp kam von der Raum-
        # temperatur, nicht von der Mindestmodulation. Nichts lernen, nicht anschieben, sondern
        # Soll + 0,3 K senden, bis der Raum wieder unter Soll (+ Abstand) liegt.
        v_out = _clamp(setpoint + 0.3, low, high)
        s.output = v_out
        s.time_since_last_step = 0.0
        s.stable_cycles = 0
        s.hz_prev1 = s.hz_prev2 = None
        s.trend = 0.0
        s.last_step_delta = 0.0
        s.last_running_hz = None
        s.min_mod_steady_seconds = 0.0
        freq_bin = get_freq_bin(target_hz)
        return Result(
            output=v_out,
            published=round1(v_out),
            offset=round(setpoint - v_out, 2),
            error_hz=round(target_hz - hz, 1),
            mode=MODE_RESTART_WAIT,
            outdoor_bin=outdoor_bin,
            freq_bin=freq_bin,
            learned_offset=s.current_learned_offset,
            effective_target_hz=max(target_hz, s.learned_min_hz),
            learned_min_hz=s.learned_min_hz,
        )

    if compressor_off:
        # Die Anlage ist ausgegangen! War das die Folge eines Ziels unter Mindestmodulation?
        last = s.last_running_hz
        if (
            last is not None
            and MIN_HZ_LEARN_FLOOR < last <= min(MIN_HZ_LEARN_CEIL, target_hz + MIN_HZ_LEARN_MARGIN)
            and target_hz < last
            and s.output is not None
            and setpoint - s.output <= 0.15  # Sensor war warm: wir wollten tiefer, nicht höher
        ):
            # Der Kompressor lief zuletzt knapp über dem Ziel und ging beim Versuch weiter
            # abzusenken aus. Die Mindestmodulation ist damit identifiziert. Ein Stopp aus großer
            # Höhe (z. B. 65 Hz bei Ziel 35 Hz) ist dagegen kein Hinweis darauf und wird nicht gelernt.
            s.learned_min_table[outdoor_bin] = max(
                p.default_min_hz(outdoor_bin),
                _clamp(round(last, 1), MIN_HZ_LEARN_FLOOR, MIN_HZ_LEARN_CEIL),
            )
            s.learned_min_offset_table[outdoor_bin] = max(0.15, s.current_learned_offset)
            s.last_outdoor_temp_learned = outdoor_temp

        # Kompressor sofort durch ausreichenden Kälte-Offset wieder anschieben
        restart_offset = max(0.25, s.learned_min_offset)
        v_cmd = round1(setpoint - restart_offset)
        s.output = _clamp(v_cmd, low, high)
        s.time_since_last_step = 0.0
        s.stable_cycles = 0
        s.hz_prev1 = s.hz_prev2 = None
        s.trend = 0.0
        s.last_step_delta = 0.0
        s.last_running_hz = None
        s.min_mod_steady_seconds = 0.0

        freq_bin = get_freq_bin(target_hz)
        return Result(
            output=s.output,
            published=round1(s.output),
            offset=round(setpoint - s.output, 2),
            error_hz=round(target_hz - hz, 1),
            mode=MODE_RAISE,
            outdoor_bin=outdoor_bin,
            freq_bin=freq_bin,
            learned_offset=s.current_learned_offset,
            effective_target_hz=max(target_hz, s.learned_min_hz),
            learned_min_hz=s.learned_min_hz,
        )

    # Kompressor läuft: aktuellen Wert merken
    s.last_running_hz = hz

    # ==================================================================
    # 4. EFFEKTIVE ZIEL-FREQUENZ (MINDESTMODULATIONS-SCHUTZ)
    # ==================================================================
    active_min_hz = s.learned_min_hz
    target_below_min = target_hz < active_min_hz
    effective_target = max(active_min_hz, target_hz)
    s.effective_target_hz = effective_target

    freq_bin = get_freq_bin(effective_target)
    s.current_freq_bin = freq_bin

    learned_offset = s.learned_table[outdoor_bin][freq_bin]
    s.current_learned_offset = learned_offset

    # ==================================================================
    # 5. TREND-BERECHNUNG & DYNAMISCHES LERNEN DER ANSPRECHZEIT
    # ==================================================================
    hz_v1 = s.hz_prev1 if s.hz_prev1 is not None else hz
    delta_hz_raw = hz - hz_v1
    time_factor = 60.0 / max(5.0, p.interval_s)
    trend_raw = delta_hz_raw * time_factor  # Hz je Minute

    # Glättung des Trends
    s.trend = 0.6 * s.trend + 0.4 * trend_raw

    # Dynamisches Lernen der Reaktionszeit und Verstärkung aus der letzten Stufe
    if s.last_step_delta != 0.0 and s.hz_at_last_step is not None:
        if (abs(trend_raw) <= 1.0 or abs(s.trend) < 1.0) and s.time_since_last_step >= 30.0:
            observed_hz_change = hz - s.hz_at_last_step
            if (s.last_step_delta < 0 and observed_hz_change > 0.8) or (
                s.last_step_delta > 0 and observed_hz_change < -0.8
            ):
                s.learned_reaction_time = round(
                    0.8 * s.learned_reaction_time + 0.2 * s.time_since_last_step, 1
                )
                s.learned_reaction_time = _clamp(s.learned_reaction_time, 35.0, 240.0)

                gain = abs(observed_hz_change) / max(0.05, abs(s.last_step_delta))
                s.learned_sensitivity = round(
                    0.85 * s.learned_sensitivity + 0.15 * gain, 1
                )
                s.learned_sensitivity = _clamp(s.learned_sensitivity, 6.0, 45.0)

            s.last_step_delta = 0.0
            s.hz_at_last_step = None

    # ==================================================================
    # 6. THERMISCHER RAUM-ÜBERHITZUNGSSCHUTZ
    # ==================================================================
    if room_temp is not None and room_temp >= (setpoint + p.max_room_overheat):
        v_out = _clamp(setpoint + 0.3, low, high)
        s.output = v_out
        s.time_since_last_step = 0.0
        s.stable_cycles = 0
        s.hz_prev2 = hz_v1
        s.hz_prev1 = hz
        s.min_mod_steady_seconds = 0.0
        return Result(
            output=v_out,
            published=round1(v_out),
            offset=round(setpoint - v_out, 2),
            error_hz=round(effective_target - hz, 1),
            mode=MODE_OVERHEAT,
            outdoor_bin=outdoor_bin,
            freq_bin=freq_bin,
            learned_offset=learned_offset,
            effective_target_hz=effective_target,
            learned_min_hz=s.learned_min_hz,
        )

    # ==================================================================
    # 7. BASIS-AUSGANGSWERT INITIALISIEREN
    # ==================================================================
    if s.output is None:
        init_offset = learned_offset
        if target_below_min:
            init_offset = max(init_offset, s.learned_min_offset)
        v_alt = _clamp(round1(setpoint - init_offset), low, high)
        s.output = v_alt
        s.time_since_last_step = 0.0
    else:
        v_alt = _clamp(s.output, low, high)

    current_offset = round(setpoint - v_alt, 2)
    err = effective_target - hz

    # ==================================================================
    # 8. ERKENNUNG VON MINDESTMODULATIONS-STAGNATION
    # ==================================================================
    # Nur bei plausibler Frequenz: Läuft der Kompressor weit über dem Ziel (Anlauf, Abtauung,
    # anderes Innengerät), reagiert er nicht auf den Sensor, ist aber keine Mindestmodulation.
    stagnation_hz_ok = hz <= min(MIN_HZ_LEARN_CEIL, effective_target + MIN_HZ_LEARN_MARGIN)
    if (
        err < -p.deadband_hz
        and current_offset <= 0.1
        and abs(s.trend) < 0.5
        and stagnation_hz_ok
    ):
        # Echte Zeit statt Takte: Die Anlage braucht mehrere Minuten, bis sie auf den Sensor
        # reagiert, und Ereignis-Zusatztakte dürfen nicht wie volle Takte zählen.
        s.low_hz_stagnation_s += elapsed_s
        if s.low_hz_stagnation_s >= max(STAGNATION_MIN_S, 2.0 * s.learned_reaction_time):
            s.learned_min_table[outdoor_bin] = max(
                p.default_min_hz(outdoor_bin), round(hz, 1)
            )
            s.learned_min_offset_table[outdoor_bin] = max(0.1, current_offset)
            effective_target = s.learned_min_hz
            err = effective_target - hz
            s.low_hz_stagnation_s = 0.0
    else:
        s.low_hz_stagnation_s = 0.0

    # ==================================================================
    # 9. REGELSCHRITT-ENTSCHEIDUNG
    # ==================================================================
    probe_interval_s = p.probe_interval_min * 60.0

    # Fall A: Im Totband (Ziel erreicht)
    if abs(err) <= p.deadband_hz:
        mode = MODE_MIN_MOD if target_below_min else MODE_HOLD
        v_cmd = v_alt
        s.stable_cycles += 1

        if mode == MODE_MIN_MOD:
            # Soft Probing: Läuft die Anlage stabil auf Mindestmodulation?
            s.min_mod_steady_seconds += p.interval_s
            if s.min_mod_steady_seconds >= probe_interval_s:
                # Nach Ablauf der Zeit (Standard 240 min) vorsichtig um 1.0 Hz absenken
                s.learned_min_table[outdoor_bin] = max(
                    p.default_min_hz(outdoor_bin),
                    s.learned_min_table[outdoor_bin] - 1.0,
                )
                s.min_mod_steady_seconds = 0.0
        else:
            s.min_mod_steady_seconds = 0.0

        if s.stable_cycles >= 2:
            new_learned = (1.0 - p.learning_rate) * learned_offset + p.learning_rate * current_offset
            new_learned = round(_clamp(new_learned, -0.2, p.max_offset), 2)
            s.learned_table[outdoor_bin][freq_bin] = new_learned
            s.current_learned_offset = new_learned
            if target_below_min or abs(hz - s.learned_min_hz) <= p.deadband_hz:
                s.learned_min_offset_table[outdoor_bin] = round(
                    0.8 * s.learned_min_offset + 0.2 * max(0.05, current_offset), 2
                )

    # Fall B: Frequenz zu hoch (err < -deadband)
    elif err < -p.deadband_hz:
        mode = MODE_LOWER
        s.stable_cycles = 0
        s.min_mod_steady_seconds = 0.0

        if s.trend < -1.0:
            v_cmd = v_alt
        elif s.time_since_last_step >= (s.learned_reaction_time * 0.75):
            step_k = 0.1
            if abs(err) >= 10.0 and s.learned_sensitivity > 0:
                step_k = min(0.3, max(0.1, round1(abs(err) / s.learned_sensitivity * 0.5)))

            cand_cmd = round1(v_alt + step_k)
            max_allowed_temp = setpoint - max(0.0, s.learned_min_offset - 0.1)
            if target_below_min and cand_cmd > max_allowed_temp:
                v_cmd = round1(max_allowed_temp)
                mode = MODE_MIN_MOD
            else:
                v_cmd = cand_cmd

            if round1(v_cmd) != round1(v_alt):
                s.last_step_delta = round(v_cmd - v_alt, 2)
                s.hz_at_last_step = hz
                s.time_since_last_step = 0.0
        else:
            v_cmd = v_alt

    # Fall C: Frequenz zu niedrig (err > deadband)
    else:
        mode = MODE_RAISE
        s.stable_cycles = 0
        s.min_mod_steady_seconds = 0.0

        if s.trend > 1.0:
            v_cmd = v_alt
        elif s.time_since_last_step >= s.learned_reaction_time:
            step_k = 0.1
            if abs(err) >= 10.0 and s.learned_sensitivity > 0:
                step_k = min(0.3, max(0.1, round1(abs(err) / s.learned_sensitivity * 0.5)))

            v_cmd = round1(v_alt - step_k)
            if round1(v_cmd) != round1(v_alt):
                s.last_step_delta = round(v_cmd - v_alt, 2)
                s.hz_at_last_step = hz
                s.time_since_last_step = 0.0
        else:
            v_cmd = v_alt

    # ==================================================================
    # 10. ABSCHLUSS & SPEICHERUNG
    # ==================================================================
    if target_below_min and hz <= (s.learned_min_hz + p.deadband_hz):
        safe_max_temp = setpoint - max(0.0, s.learned_min_offset - 0.1)
        v_cmd = min(v_cmd, safe_max_temp)

    v_cmd = _clamp(v_cmd, low, high)
    s.output = v_cmd
    s.hz_prev2 = hz_v1
    s.hz_prev1 = hz

    return Result(
        output=v_cmd,
        published=round1(v_cmd),
        offset=round(setpoint - v_cmd, 2),
        error_hz=round(effective_target - hz, 1),
        mode=mode,
        outdoor_bin=outdoor_bin,
        freq_bin=freq_bin,
        learned_offset=s.current_learned_offset,
        effective_target_hz=effective_target,
        learned_min_hz=s.learned_min_hz,
    )
