"""Controller: verbindet den Regelkern mit Home Assistant.

* liest Soll-Temperatur (Master-Climate) und Kompressor-Hz,
* liest optional Außentemperatur, echten Raumtemperatursensor und Abtaustatus,
* rechnet im eingestellten Takt einen Regelschritt,
* stellt das Ergebnis als Sensorwert bereit (Entitäten holen es sich vom Controller),
* speichert gelernten Arbeitspunkt, Mindestmodulation, Reaktionszeiten und Einstellungen über Neustarts hinweg.

Fehlerverhalten: Fehlen Eingangsdaten, wird der letzte Wert zunächst gehalten
(Status ``waiting``). Dauert das länger als ``fault_timeout_min``, wird der Sensor
``unavailable`` (Status ``fault``) und die Anlage fällt auf ihren eigenen Innensensor
zurück.

Durchreichen (Passthrough): Ist der Regler aus oder die Anlage nicht im Heizbetrieb und ist
ein echter Raumtemperatursensor konfiguriert, der einen gültigen Wert liefert, gibt der
erzeugte Sensor dessen Wert 1:1 weiter (Offset 0,0 K) und folgt jeder Änderung sofort. So
rechnet die Anlage weiter mit dem echten Raumthermometer statt mit ihrem Deckensensor. Nur
wenn auch dieser Wert fehlt (oder gar kein Raumsensor konfiguriert ist), wird der Sensor
``unavailable``.
"""

from __future__ import annotations

import json
import logging
import math
import time
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CLIMATE,
    CONF_DEADBAND,
    CONF_MIN_HZ_COLD,
    CONF_MIN_HZ_NORMAL,
    CONF_MIN_HZ_WARM,
    CONF_RESTART_MARGIN,
    CONF_DEFROST,
    CONF_FAULT_TIMEOUT,
    CONF_FREQUENCY,
    CONF_INTERVAL,
    CONF_MAX_OFFSET,
    CONF_MAX_ROOM_OVERHEAT,
    CONF_OUTDOOR_TEMP,
    CONF_PROBE_INTERVAL,
    CONF_ROOM_TEMP,
    CONF_WEATHER_TRIGGER_DELTA,
    DEFAULT_ROOM_SETPOINT,
    DEFAULT_TARGET_HZ,
    DOMAIN,
    HVAC_MODE_ACTIVE,
    ROOM_SETPOINT_MAX,
    ROOM_SETPOINT_MIN,
    STATUS_FAULT,
    STATUS_IDLE,
    STATUS_MIN_MOD,
    STATUS_OFF,
    STATUS_WAITING,
    STORAGE_VERSION,
    TARGET_HZ_MAX,
    TARGET_HZ_MIN,
    TUNING_DEFAULTS,
)
from .raumregelung import AUTO_BLOCKED, AUTO_OFF, AutoState
from .raumregelung import evaluate as auto_evaluate
from .regelung import DEFAULT_MIN_HZ_MAP, Params, State, round1, step

_LOGGER = logging.getLogger(__name__)

SAVE_DELAY_S = 120

# Nur wenn der Hz-Regler in einem dieser Zustände arbeitet, darf die Temperatur-Automatik
# die Ziel-Frequenz ändern (nicht bei Abtauen, Haltephase, Überhitzung, fehlenden Daten ...)
AUTO_ACTIVE_STATUSES = ("raise", "lower", "hold", STATUS_MIN_MOD)


def _to_float(value: Any) -> float | None:
    """Zahl aus Zustand/Attribut lesen; ``unavailable``/``unknown``/Müll -> None."""
    if value is None or value in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class AcPidFrequencyController:
    """Hält Zustand und Zeitgeber von AC PID Frequency (ein Config-Entry)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._unsubs: list = []
        self._fault_since: datetime | None = None
        self._last_eval_mono: float | None = None  # echte Zeit zwischen Regelschritten
        # Mindest-Hz-Einstellungen, auf denen die gelernte Tabelle beruht (wird mitgespeichert)
        self._min_hz_cfg: dict[str, float] = dict(DEFAULT_MIN_HZ_MAP)
        self._last_snapshot: str | None = None  # zuletzt gespeicherter Stand (Schreiblast sparen)

        self.signal = f"{DOMAIN}_update_{entry.entry_id}"
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Eigenbau",
            model="AC PID Frequency",
        )

        # Regelkern-Zustand (inkl. gelernter Werte)
        self.regelung = State()

        # Vom Nutzer einstellbar (per Entität), werden gespeichert
        self.enabled = False
        self.target_hz: float = float(DEFAULT_TARGET_HZ)

        # Temperatur-Automatik (äußerer, langsamer Regelkreis um die Ziel-Frequenz)
        self.auto = AutoState()
        self.auto_enabled = False
        self.room_setpoint: float = DEFAULT_ROOM_SETPOINT
        self.manual_target_hz: float | None = None  # Ziel-Frequenz vor dem Einschalten
        self.auto_status = AUTO_OFF
        self.auto_level: float | None = None
        self.auto_slope_k_h: float | None = None
        self.auto_forecast: float | None = None
        self.auto_next_step_s: float | None = None

        # Ergebnis des letzten Taktes (für die Entitäten)
        self.status = STATUS_OFF
        self.available = False
        self.output: float | None = None
        self.offset: float | None = None
        self.error_hz: float | None = None
        self.passthrough = False  # True: Sensor spiegelt gerade die echte Raumtemperatur

    # ------------------------------------------------------------------ Konfiguration
    @property
    def config(self) -> dict[str, Any]:
        """Setup-Daten, überschrieben von den Optionen, mit Standardwerten dahinter."""
        return {**TUNING_DEFAULTS, **self.entry.data, **self.entry.options}

    @property
    def params(self) -> Params:
        c = self.config
        return Params(
            interval_s=float(c[CONF_INTERVAL]),
            deadband_hz=float(c[CONF_DEADBAND]),
            min_hz_cold=float(c[CONF_MIN_HZ_COLD]),
            min_hz_normal=float(c[CONF_MIN_HZ_NORMAL]),
            min_hz_warm=float(c[CONF_MIN_HZ_WARM]),
            restart_margin_k=float(c[CONF_RESTART_MARGIN]),
            max_offset=float(c[CONF_MAX_OFFSET]),
            max_room_overheat=float(c[CONF_MAX_ROOM_OVERHEAT]),
            weather_trigger_delta_k=float(c.get(CONF_WEATHER_TRIGGER_DELTA, 5.0)),
            probe_interval_min=float(c.get(CONF_PROBE_INTERVAL, 240.0)),
        )

    # ------------------------------------------------------------------ Lebenszyklus
    async def async_load(self) -> None:
        """Gespeicherten Zustand laden."""
        data = await self._store.async_load() or {}
        self.enabled = bool(data.get("enabled", False))
        target = _to_float(data.get("target_hz"))
        output = _to_float(data.get("output"))
        if target is not None:
            self.target_hz = min(max(target, TARGET_HZ_MIN), TARGET_HZ_MAX)
        self.regelung.output = output
        self.regelung.load_learned_data(data)
        self._apply_min_hz_settings(data)
        self._load_auto(data)
        self._last_snapshot = self._snapshot()

    def _load_auto(self, data: dict[str, Any]) -> None:
        """Zustand der Temperatur-Automatik laden (überlebt Neustarts)."""
        setpoint = _to_float(data.get("room_setpoint"))
        if setpoint is not None:
            self.room_setpoint = float(min(max(round(setpoint), ROOM_SETPOINT_MIN), ROOM_SETPOINT_MAX))
        self.auto.load(data.get("auto"), time.time())
        manual = _to_float(data.get("manual_target_hz"))
        self.manual_target_hz = (
            float(min(max(manual, TARGET_HZ_MIN), TARGET_HZ_MAX)) if manual is not None else None
        )
        self.auto_enabled = bool(data.get("auto_enabled", False))
        if self.auto_enabled and (not self.enabled or not self.config.get(CONF_ROOM_TEMP)):
            # Voraussetzungen fehlen (Regler aus oder kein Raumsensor mehr): sauber beenden
            self._auto_disable(restore=True)

    def _apply_min_hz_settings(self, data: dict[str, Any]) -> None:
        """Eingestellte Mindest-Hz je Zone übernehmen.

        Wurden die Einstellungen seit dem letzten Speichern geändert, wird die gelernte
        Mindestmodulation auf die neuen Werte angesetzt. Sonst gelten sie als Untergrenze.
        """
        wanted = self.params.min_hz_map()
        stored = data.get("min_hz_cfg")
        stored = stored if isinstance(stored, dict) else dict(DEFAULT_MIN_HZ_MAP)
        self._min_hz_cfg = wanted
        if {b: _to_float(stored.get(b)) for b in wanted} != wanted:
            self.regelung.reset_min_hz(wanted)
            return
        table = self.regelung.learned_min_table
        for zone, minimum in wanted.items():
            table[zone] = max(minimum, table.get(zone, minimum))

    @callback
    def async_start(self) -> None:
        """Zeitgeber und Beobachter starten, sofort einen ersten Takt rechnen."""
        cfg = self.config
        interval = timedelta(seconds=max(5.0, float(cfg[CONF_INTERVAL])))
        self._unsubs.append(async_track_time_interval(self.hass, self._handle_tick, interval))
        self._unsubs.append(
            async_track_state_change_event(
                self.hass, [cfg[CONF_CLIMATE]], self._handle_climate_change
            )
        )
        if cfg.get(CONF_ROOM_TEMP):
            # Echte Raumtemperatur sofort durchreichen, ohne auf den nächsten Takt zu warten
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [cfg[CONF_ROOM_TEMP]], self._handle_room_change
                )
            )
        self._tick()

    async def async_shutdown(self) -> None:
        """Zeitgeber stoppen und Zustand sichern."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data_to_save())

    async def async_remove_storage(self) -> None:
        await self._store.async_remove()

    def _snapshot(self) -> str:
        """Wertbasierter Abzug der zu speichernden Daten (zum Erkennen von Änderungen)."""
        return json.dumps(self._data_to_save(), sort_keys=True, default=str)

    def _data_to_save(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "target_hz": self.target_hz,
            "output": self.regelung.output,
            "min_hz_cfg": self._min_hz_cfg,
            "auto_enabled": self.auto_enabled,
            "room_setpoint": self.room_setpoint,
            "manual_target_hz": self.manual_target_hz,
            "auto": self.auto.export(),
            **self.regelung.export_learned_data(),
        }

    # ------------------------------------------------------------------ Bedienung
    @callback
    def async_set_enabled(self, enabled: bool) -> None:
        if not enabled:
            # Ohne Hz-Regelung gibt es keine Temperatur-Automatik: Ziel-Frequenz wiederherstellen
            self._auto_disable(restore=True)
        self.enabled = enabled
        self._tick()

    @callback
    def async_set_room_setpoint(self, value: float) -> None:
        """Solltemperatur der Temperatur-Automatik (wird nicht an die Anlage gesendet)."""
        self.room_setpoint = float(min(max(round(value), ROOM_SETPOINT_MIN), ROOM_SETPOINT_MAX))
        self._tick()

    @callback
    def async_set_auto(self, enabled: bool) -> None:
        """Temperatur-Automatik ein-/ausschalten."""
        if enabled == self.auto_enabled:
            return
        if enabled:
            if not self.enabled:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="auto_needs_controller"
                )
            if not self.config.get(CONF_ROOM_TEMP):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="auto_needs_room_sensor"
                )
            self.auto_enabled = True
            self.manual_target_hz = self.target_hz  # beim Ausschalten wiederherstellen
            self.auto.arm_first_step(time.time())
            self.auto.pending_dir, self.auto.pending_since = 0, None
            _LOGGER.info(
                "Temperatur-Automatik ein (Soll %.0f °C, Ziel-Frequenz vorher %.0f Hz)",
                self.room_setpoint,
                self.target_hz,
            )
        else:
            self._auto_disable(restore=True)
        self._tick()

    def _auto_disable(self, restore: bool) -> None:
        """Temperatur-Automatik beenden und die gemerkte Ziel-Frequenz wiederherstellen."""
        if not self.auto_enabled:
            return
        self.auto_enabled = False
        self.auto_status = AUTO_OFF
        self.auto_level = self.auto_slope_k_h = self.auto_forecast = self.auto_next_step_s = None
        if restore and self.manual_target_hz is not None:
            self.target_hz = float(min(max(self.manual_target_hz, TARGET_HZ_MIN), TARGET_HZ_MAX))
        self.manual_target_hz = None
        _LOGGER.info("Temperatur-Automatik aus (Ziel-Frequenz %.0f Hz)", self.target_hz)

    @callback
    def async_set_target_hz(self, value: float) -> None:
        self.target_hz = float(min(max(value, TARGET_HZ_MIN), TARGET_HZ_MAX))
        self._publish()

    @callback
    def async_reset_learning(self) -> None:
        """Setzt die gelernte Arbeitspunkt-Tabelle und Anlageneigenschaften auf Werkseinstellungen zurück."""
        self._min_hz_cfg = self.params.min_hz_map()
        self.regelung.reset_learning(self._min_hz_cfg)
        self._publish()

    @callback
    def async_reset_min_hz(self) -> None:
        """Setzt die gelernte Mindestmodulation auf die Werkseinstellungen zurück."""
        self._min_hz_cfg = self.params.min_hz_map()
        self.regelung.reset_min_hz(self._min_hz_cfg)
        self._publish()

    # ------------------------------------------------------------------ Takt
    @callback
    def _handle_tick(self, _now: datetime) -> None:
        self._tick()

    @callback
    def _handle_climate_change(self, event: Event[EventStateChangedData]) -> None:
        """Beim Wechsel in/aus dem Heizbetrieb sofort reagieren statt auf den Takt zu warten."""
        old, new = event.data["old_state"], event.data["new_state"]
        was_active = old is not None and old.state == HVAC_MODE_ACTIVE
        is_active = new is not None and new.state == HVAC_MODE_ACTIVE
        if was_active != is_active:
            self._tick()

    @callback
    def _handle_room_change(self, event: Event[EventStateChangedData]) -> None:
        """Raumtemperatur geändert: im Durchreich-Betrieb sofort nachziehen."""
        if self.status in (STATUS_OFF, STATUS_IDLE):
            self._tick()

    @callback
    def _tick(self) -> None:
        self._sample_room()
        self._evaluate()
        self._publish()

    def _sample_room(self) -> None:
        """Raumtemperatur für die Temperatur-Automatik sammeln (auch ohne Automatik, damit
        beim Einschalten sofort ein Verlauf vorliegt)."""
        room = self._configured_room_temp()
        if room is not None and -30.0 < room < 60.0:
            self.auto.add_sample(time.time(), room)

    @callback
    def _publish(self) -> None:
        """Entitäten benachrichtigen und Zustand verzögert speichern."""
        async_dispatcher_send(self.hass, self.signal)
        # Nur speichern, wenn sich der gespeicherte Stand wirklich geändert hat
        snapshot = self._snapshot()
        if snapshot != self._last_snapshot:
            self._last_snapshot = snapshot
            self._store.async_delay_save(self._data_to_save, SAVE_DELAY_S)

    def _evaluate(self) -> None:
        """Einen Regelschritt rechnen (oder den Fehlerfall behandeln)."""
        cfg = self.config

        # Solange der Hz-Regler nicht regelt, pausiert die Temperatur-Automatik
        self.auto_status = AUTO_BLOCKED if self.auto_enabled else AUTO_OFF

        if not self.enabled:
            self._evaluate_disabled()
            return

        climate = self.hass.states.get(cfg[CONF_CLIMATE])
        climate_ok = climate is not None and climate.state not in (
            STATE_UNAVAILABLE,
            STATE_UNKNOWN,
        )
        if climate_ok and climate.state != HVAC_MODE_ACTIVE:
            # Anlage aus / kühlt / ... -> echte Raumtemperatur durchreichen (falls vorhanden),
            # sonst Sensor sofort weg, die Anlage nutzt ihren eigenen
            self._set_passive(STATUS_IDLE)
            return

        setpoint = _to_float(climate.attributes.get("temperature")) if climate_ok else None
        freq = self.hass.states.get(cfg[CONF_FREQUENCY])
        hz = _to_float(freq.state) if freq is not None else None
        if setpoint is None or hz is None:
            self._handle_missing_data()
            return

        # Optionale Eingangsgrößen lesen
        outdoor_temp = self._read_outdoor()

        room_temp = self._configured_room_temp()
        if room_temp is None and not cfg.get(CONF_ROOM_TEMP) and climate_ok:
            room_temp = _to_float(climate.attributes.get("current_temperature"))

        defrost = self._read_defrost(climate if climate_ok else None)

        self._fault_since = None
        self._auto_update(defrost)
        now_mono = time.monotonic()
        # Erster Schritt nach Pause/Start: keine Zeit anrechnen, sonst auf 5 Takte begrenzen
        dt_s = (
            0.0
            if self._last_eval_mono is None
            else min(max(now_mono - self._last_eval_mono, 0.0), 5.0 * self.params.interval_s)
        )
        self._last_eval_mono = now_mono
        result = step(
            self.params,
            self.regelung,
            setpoint,
            hz,
            self.target_hz,
            outdoor_temp=outdoor_temp,
            room_temp=room_temp,
            defrost=defrost,
            real_room_temp=self._configured_room_temp(),
            dt_s=dt_s,
        )
        self.available = True
        self.passthrough = False
        self.output = result.published
        self.offset = result.offset
        self.error_hz = result.error_hz
        self.status = result.mode
        _LOGGER.debug(
            "Takt: soll=%.1f hz=%.1f ziel=%.0f (eff=%.1f min=%.1f) -> %s, sensor=%.1f (offset %.2f, gelernt %.2f K [%s/%s])",
            setpoint,
            hz,
            self.target_hz,
            result.effective_target_hz,
            result.learned_min_hz,
            result.mode,
            result.published,
            result.offset,
            result.learned_offset,
            result.outdoor_bin,
            result.freq_bin,
        )

    def _auto_update(self, defrost: bool) -> None:
        """Temperatur-Automatik: bei Bedarf die Ziel-Frequenz ändern (vor dem Regelschritt)."""
        if not self.auto_enabled:
            self.auto_status = AUTO_OFF
            return
        if not self.config.get(CONF_ROOM_TEMP):
            self._auto_disable(restore=True)  # Raumsensor wurde in den Optionen entfernt
            return
        blocked = defrost or self.status not in AUTO_ACTIVE_STATUSES
        result = auto_evaluate(
            self.auto,
            time.time(),
            self.room_setpoint,
            self.target_hz,
            self.regelung.learned_min_hz,
            float(TARGET_HZ_MAX),
            blocked=blocked,
        )
        self.auto_status = result.status
        self.auto_level = result.level
        self.auto_slope_k_h = result.slope_k_h
        self.auto_forecast = result.forecast
        self.auto_next_step_s = result.next_step_in_s
        if result.new_target is not None and result.new_target != self.target_hz:
            _LOGGER.info(
                "Temperatur-Automatik: Ziel-Frequenz %.0f -> %.0f Hz (Raum %.1f °C, Prognose %.1f °C, Soll %.0f °C)",
                self.target_hz,
                result.new_target,
                result.level if result.level is not None else float("nan"),
                result.forecast if result.forecast is not None else float("nan"),
                self.room_setpoint,
            )
            self.target_hz = float(min(max(result.new_target, TARGET_HZ_MIN), TARGET_HZ_MAX))

    def _read_outdoor(self) -> float | None:
        """Außentemperatur (Sensor oder weather-Entität), None wenn nicht verfügbar."""
        outdoor_ent = self.config.get(CONF_OUTDOOR_TEMP)
        if not outdoor_ent:
            return None
        out_state = self.hass.states.get(outdoor_ent)
        if out_state is None or out_state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        if out_state.domain == "weather":
            return _to_float(out_state.attributes.get("temperature"))
        return _to_float(out_state.state)

    def _read_defrost(self, climate: Any) -> bool:
        """Abtauen aktiv? Eigener Abtau-Sensor, sonst hvac_action der Klimaanlage."""
        defrost_ent = self.config.get(CONF_DEFROST)
        if defrost_ent:
            def_state = self.hass.states.get(defrost_ent)
            if def_state is not None and def_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                return def_state.state.lower() in ("on", "true", "defrost", "defrosting")
            return False
        if climate is not None:
            action = str(climate.attributes.get("hvac_action") or "").lower()
            return action in ("defrosting", "preheating")
        return False

    def _evaluate_disabled(self) -> None:
        """Regler aus: echte Raumtemperatur sauber durchreichen."""
        self._set_passive(STATUS_OFF)

    def _configured_room_temp(self) -> float | None:
        """Wert des konfigurierten echten Raumtemperatursensors (None, wenn keiner/ungültig)."""
        entity_id = self.config.get(CONF_ROOM_TEMP)
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        return _to_float(state.state) if state is not None else None

    def _set_passive(self, status: str) -> None:
        """Nicht regeln: echte Raumtemperatur durchreichen oder (ohne sie) unavailable."""
        self._set_inactive(status)
        room_temp = self._configured_room_temp()
        if room_temp is not None:
            self.available = True
            self.passthrough = True
            self.output = round1(room_temp)
            self.offset = 0.0

    def _set_inactive(self, status: str) -> None:
        self.passthrough = False
        self.available = False
        self.output = self.offset = self.error_hz = None
        self.status = status
        self._fault_since = None
        # Nach Pause/Aus nicht aus alten Beobachtungen lernen (z. B. Kompressor-Stopp beim
        # Abschalten oder die Reaktion auf einen Schritt vor der Pause)
        self.regelung.reset_observation()
        self._last_eval_mono = None

    def _handle_missing_data(self) -> None:
        """Eingangsdaten fehlen: erst Wert halten, nach Zeitlimit unavailable."""
        now = dt_util.utcnow()
        if self._fault_since is None:
            self._fault_since = now
        timeout = timedelta(minutes=float(self.config[CONF_FAULT_TIMEOUT]))
        if now - self._fault_since >= timeout:
            if self.status != STATUS_FAULT:
                _LOGGER.warning(
                    "Eingangsdaten fehlen seit %s min – Sensor wird unavailable, "
                    "die Anlage nutzt ihren eigenen Innensensor",
                    self.config[CONF_FAULT_TIMEOUT],
                )
            self.available = False
            self.passthrough = False
            self.output = self.offset = self.error_hz = None
            self.status = STATUS_FAULT
            self.regelung.reset_observation()
            self._last_eval_mono = None
        else:
            self.status = STATUS_WAITING
