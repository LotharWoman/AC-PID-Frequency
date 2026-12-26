"""Temperatur-Automatik: passt die Ziel-Frequenz langsam an die Raumtemperatur an.

Dieses Modul ist komplett frei von Home Assistant und damit einzeln testbar.

Idee (äußerer, sehr langsamer Regelkreis um den Hz-Regler):
* Die Raumtemperatur wird laufend gesammelt und zu 10-Minuten-Medianen verdichtet. Kurze
  Störungen (Tür, Fenster) gehen darin unter.
* Aus den Medianen der letzten Stunde werden Pegel und Steigung robust geschätzt (Theil-Sen) und
  daraus die Temperatur in 90 Minuten vorhergesagt. Der Steigungsanteil ist auf 0,5 K begrenzt.
* Liegt die Prognose deutlich über der Solltemperatur, wird die Ziel-Frequenz in 5-Hz-Schritten
  gesenkt, liegt sie deutlich darunter, wird sie angehoben. Bei großer Abweichung sind es
  10-Hz-Schritte. Zwischen zwei Schritten liegen mindestens 45 Minuten, vor einem Schritt in
  Gegenrichtung 2 Stunden (entfällt bei einer aktuellen Abweichung ab 0,5 K). Eine Abweichung
  muss 30 Minuten durchgehend bestehen, bevor
  reagiert wird (offene Tür oder Fenster lösen nichts aus). Nähert sich der Raum bei aktueller
  Steigung innerhalb von 6 Stunden von selbst dem Soll, wird nicht weiter nachgeregelt.
* Die Untergrenze ist die Mindestmodulation, die auch ohne Automatik gelten würde. Eine obere
  Grenze gibt es nicht (außer dem Maximum der Ziel-Frequenz).
* Der Regelkern (``regelung.py``) wird nicht berührt: Die Automatik schreibt nur die Ziel-Frequenz.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

# --- Zeitliche Auslegung ---------------------------------------------------------------------
BUCKET_S = 600.0  # Mediane über 10 Minuten
WINDOW_S = 3600.0  # Beobachtungsfenster: die letzte Stunde
MIN_COVER_S = 1800.0  # mindestens so viel Verlauf, bevor geregelt wird
MIN_POINTS = 3  # mindestens so viele Messpunkte (Mediane) im Fenster
FORECAST_S = 5400.0  # Prognosehorizont (90 min)
MAX_SLOPE_K_PER_H = 1.5  # Begrenzung der Steigung (Ausreißerschutz)
MIN_PAIR_S = 1200.0  # Paare für die Steigung müssen mindestens so weit auseinander liegen
STALE_S = 900.0  # länger ohne Messwert: nichts tun
MIN_INTERVAL_S = 2700.0  # mindestens 45 min zwischen zwei Schritten
FIRST_STEP_DELAY_S = 600.0  # nach dem Einschalten frühestens nach 10 min der erste Schritt
REVERSAL_LOCK_S = 7200.0  # Pause vor einem Schritt in Gegenrichtung (2 h)
CONFIRM_S = 1800.0  # Richtung muss 30 min ununterbrochen anstehen (Filter für Tür/Fenster)
RECENT_S = 1200.0  # Zeitraum für die aktuelle Abweichung (Wechselsperre)
LOCK_OVERRIDE_K = 0.5  # ab dieser aktuellen Abweichung gilt die Wechselsperre nicht
MAX_TREND_K = 0.5  # Höchstanteil der Steigung an der Prognose (K)
REACH_H = 6.0  # Erreicht der Raum die Solltemperatur bei aktueller Steigung innerhalb dieser
#                Stunden von selbst, wird nicht weiter nachgeregelt (Trägheit des Hauses)

# --- Schwellen und Schritte --------------------------------------------------------------------
DEADBAND_K = 0.3  # Prognose innerhalb Soll ± 0,3 K: nichts tun
BIG_DEVIATION_K = 1.5  # ab dieser aktuellen Abweichung: große Schritte
STEP_HZ = 5.0
BIG_STEP_HZ = 10.0

# --- Status ------------------------------------------------------------------------------------
AUTO_OFF = "off"  # Temperatur-Automatik aus
AUTO_NO_SENSOR = "no_sensor"  # kein (aktueller) Raumtemperatur-Messwert
AUTO_COLLECTING = "collecting"  # sammelt noch Verlauf
AUTO_OK = "ok"  # Prognose im Zielbereich
AUTO_MORE = "heat_more"  # Frequenz soll höher (Schritt wird ausgeführt bzw. abgewartet)
AUTO_LESS = "heat_less"  # Frequenz soll niedriger
AUTO_LIMIT = "limit"  # Grenze erreicht (Mindestmodulation bzw. Maximum)
AUTO_BLOCKED = "blocked"  # Hz-Regler pausiert (Abtauen o. Ä.): kein Schritt

AUTO_STATUSES = [
    AUTO_OFF,
    AUTO_NO_SENSOR,
    AUTO_COLLECTING,
    AUTO_OK,
    AUTO_MORE,
    AUTO_LESS,
    AUTO_LIMIT,
    AUTO_BLOCKED,
]


def snap_setpoint(value: float, low: float, high: float, step: float = 0.5) -> float:
    """Solltemperatur auf das Schrittraster (Standard 0,5 K) einrasten und auf den Bereich begrenzen."""
    snapped = round(float(value) / step) * step
    return float(min(max(snapped, low), high))


@dataclass
class AutoState:
    """Gesammelter Verlauf und Zeitpunkt des letzten Schritts."""

    buckets: list[list[float]] = field(default_factory=list)  # [Beginn, Median], abgeschlossen
    cur_start: float | None = None
    cur_samples: list[float] = field(default_factory=list)
    last_sample_ts: float | None = None
    last_step_ts: float | None = None
    last_step_dir: int = 0  # +1 angehoben, -1 gesenkt
    pending_dir: int = 0  # seit wann dieselbe Richtung ansteht (nicht gespeichert)
    pending_since: float | None = None

    # ----------------------------------------------------------------------------- Sammeln
    def add_sample(self, now: float, temp: float) -> None:
        """Messwert aufnehmen. Wechselt das 10-Minuten-Fenster, wird das alte abgeschlossen."""
        start = (now // BUCKET_S) * BUCKET_S
        if self.cur_start is not None and start < self.cur_start - 1e-6:
            # Uhr ging zurück: laufendes Fenster verwerfen
            self.cur_start, self.cur_samples = None, []
        if self.cur_start is None:
            self.cur_start = start
        elif start > self.cur_start + 1e-6:
            self._close_current()
            self.cur_start = start
        self.cur_samples.append(float(temp))
        self.last_sample_ts = now
        self._prune(now)

    def _close_current(self) -> None:
        if self.cur_start is not None and self.cur_samples:
            self.buckets.append([self.cur_start, float(median(self.cur_samples))])
        self.cur_samples = []

    def _prune(self, now: float) -> None:
        limit = now - WINDOW_S - BUCKET_S
        self.buckets = [b for b in self.buckets if b[0] >= limit]

    # ----------------------------------------------------------------------------- Speichern
    def export(self) -> dict:
        buckets = [list(b) for b in self.buckets]
        # Das laufende, noch nicht abgeschlossene Fenster ist nicht Teil des Speicherstands
        return {
            "buckets": buckets,
            "last_step_ts": self.last_step_ts,
            "last_step_dir": self.last_step_dir,
        }

    def load(self, data: object, now: float) -> None:
        """Gespeicherten Stand laden; ungültige oder veraltete Werte verwerfen."""
        self.buckets, self.cur_start, self.cur_samples = [], None, []
        self.last_sample_ts = None
        self.last_step_ts = None
        self.last_step_dir = 0
        if not isinstance(data, dict):
            return
        limit = now - WINDOW_S - BUCKET_S
        for item in data.get("buckets") or []:
            try:
                start, value = float(item[0]), float(item[1])
            except (TypeError, ValueError, IndexError):
                continue
            if limit <= start <= now + BUCKET_S and abs(value) < 100:
                self.buckets.append([start, value])
        self.buckets.sort(key=lambda b: b[0])
        step = data.get("last_step_ts")
        try:
            step = float(step) if step is not None else None
        except (TypeError, ValueError):
            step = None
        if step is not None and step <= now + 60:
            self.last_step_ts = step
            self.last_step_dir = 1 if data.get("last_step_dir") == 1 else -1 if data.get("last_step_dir") == -1 else 0

    def arm_first_step(self, now: float) -> None:
        """Nach dem Einschalten: der erste Schritt kommt frühestens nach FIRST_STEP_DELAY_S."""
        self.last_step_ts = now - MIN_INTERVAL_S + FIRST_STEP_DELAY_S
        self.last_step_dir = 0

    # ----------------------------------------------------------------------------- Auswerten
    def _points(self, now: float) -> list[tuple[float, float]]:
        """Messpunkte (Zeitpunkt, Median) im Beobachtungsfenster."""
        lo = now - WINDOW_S
        pts = [(b[0] + BUCKET_S / 2.0, b[1]) for b in self.buckets if b[0] + BUCKET_S > lo]
        if self.cur_start is not None and len(self.cur_samples) >= 2 and self.last_sample_ts:
            centre = (self.cur_start + self.last_sample_ts) / 2.0
            pts.append((centre, float(median(self.cur_samples))))
        return [p for p in pts if p[0] >= lo]

    def recent_level(self, now: float) -> float | None:
        """Median der Messpunkte der letzten RECENT_S Sekunden (ungeglättet, für die Gegenprobe)."""
        vals = [y for t, y in self._points(now) if t >= now - RECENT_S]
        return float(median(vals)) if vals else None

    def estimate(self, now: float) -> tuple[float, float, float] | None:
        """(Pegel jetzt, Steigung in K/h, Prognose) oder None, wenn zu wenig Verlauf vorliegt."""
        pts = self._points(now)
        if len(pts) < MIN_POINTS:
            return None
        first = min(t for t, _ in pts)
        last = self.last_sample_ts if self.last_sample_ts is not None else max(t for t, _ in pts)
        if last - first < MIN_COVER_S - BUCKET_S / 2.0:
            return None
        # Theil-Sen: Median aller Paar-Steigungen. Einzelne Ausreißer (offene Tür, Fenster) in
        # einem der Mediane verfälschen Pegel und Steigung kaum.
        slopes = [
            (y2 - y1) / (t2 - t1)
            for i, (t1, y1) in enumerate(pts)
            for (t2, y2) in pts[i + 1 :]
            if t2 - t1 >= MIN_PAIR_S
        ]
        slope = float(median(slopes)) if slopes else 0.0
        limit = MAX_SLOPE_K_PER_H / 3600.0
        slope = max(-limit, min(limit, slope))
        level = float(median(y + slope * (now - t) for t, y in pts))
        trend = max(-MAX_TREND_K, min(MAX_TREND_K, slope * FORECAST_S))
        return level, slope * 3600.0, level + trend


@dataclass
class AutoResult:
    status: str
    new_target: float | None = None  # gesetzt, wenn die Ziel-Frequenz jetzt geändert werden soll
    level: float | None = None  # geglättete Raumtemperatur
    slope_k_h: float | None = None
    forecast: float | None = None
    next_step_in_s: float | None = None  # Restwartezeit bis zum nächsten möglichen Schritt


def evaluate(
    state: AutoState,
    now: float,
    setpoint: float,
    target_hz: float,
    min_hz: float,
    max_hz: float,
    blocked: bool = False,
) -> AutoResult:
    """Bewertet den Verlauf und gibt ggf. eine neue Ziel-Frequenz vor (ändert den Status nicht,
    außer ``last_step_ts`` bei einem ausgeführten Schritt)."""
    if state.last_sample_ts is None or now - state.last_sample_ts > STALE_S:
        return AutoResult(AUTO_NO_SENSOR)

    est = state.estimate(now)
    if est is None:
        return AutoResult(AUTO_COLLECTING)
    level, slope_h, forecast = est
    info = {"level": level, "slope_k_h": slope_h, "forecast": forecast}

    dev_now = level - setpoint
    dev_fc = forecast - setpoint
    # Gegenläufige Signale (jetzt zu kalt, aber schnell steigend o. Ä.) -> abwarten
    direction = 0
    if dev_fc > DEADBAND_K and dev_now > -DEADBAND_K:
        direction = -1
    elif dev_fc < -DEADBAND_K and dev_now < DEADBAND_K:
        direction = 1
    recent = state.recent_level(now)  # Median der letzten 20 min (für die Wechselsperre)
    if direction != 0 and REACH_H > 0 and abs(slope_h) > 1e-6:
        # Nähert sich der Raum bereits von selbst dem Soll (Trägheit), nicht weiter nachregeln
        hours_to_target = (setpoint - level) / slope_h
        if 0 < hours_to_target <= REACH_H:
            direction = 0
    if direction == 0:
        state.pending_dir, state.pending_since = 0, None
        return AutoResult(AUTO_OK, **info)

    status = AUTO_MORE if direction > 0 else AUTO_LESS
    if state.pending_dir != direction or state.pending_since is None:
        state.pending_dir, state.pending_since = direction, now
    confirm_wait = max(0.0, CONFIRM_S - (now - state.pending_since))

    wait = 0.0
    if state.last_step_ts is not None:
        interval = MIN_INTERVAL_S
        if state.last_step_dir and state.last_step_dir != direction:
            # Gegenrichtung: längere Pause, außer die Abweichung ist aktuell deutlich
            needed = recent is not None and (
                (direction > 0 and recent <= setpoint - LOCK_OVERRIDE_K)
                or (direction < 0 and recent >= setpoint + LOCK_OVERRIDE_K)
            )
            if not needed:
                interval = max(interval, REVERSAL_LOCK_S)
        wait = max(0.0, interval - (now - state.last_step_ts))
    wait = max(wait, confirm_wait)
    if blocked:
        return AutoResult(AUTO_BLOCKED, next_step_in_s=wait, **info)

    base = max(target_hz, min_hz)  # Maßgeblich ist die tatsächlich wirksame Ziel-Frequenz
    big = abs(dev_now) >= BIG_DEVIATION_K and (dev_now > 0) == (direction < 0)
    step = BIG_STEP_HZ if big else STEP_HZ
    if direction > 0:
        new_target = min(base + step, max_hz)
        at_limit = new_target <= base
    else:
        new_target = max(base - step, min_hz)
        at_limit = new_target >= base
    if at_limit:
        return AutoResult(AUTO_LIMIT, next_step_in_s=wait, **info)
    if wait > 0:
        return AutoResult(status, next_step_in_s=wait, **info)

    state.last_step_ts = now
    state.last_step_dir = direction
    return AutoResult(status, new_target=float(new_target), next_step_in_s=MIN_INTERVAL_S, **info)
