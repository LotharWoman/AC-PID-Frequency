"""Konstanten für AC PID Frequency."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "ac_pid_frequency"

PLATFORMS = [Platform.SENSOR, Platform.NUMBER, Platform.SWITCH, Platform.BUTTON]

# --- Entitäten-Auswahl (Setup + Optionen) -------------------------------------------------
CONF_NAME = "name"
CONF_CLIMATE = "climate_entity"  # Master-Innengerät
CONF_FREQUENCY = "frequency_entity"  # Kompressor-Hz als Zahl
CONF_OUTDOOR_TEMP = "outdoor_temp_entity"  # Außentemperatur (optional: sensor oder weather)
CONF_ROOM_TEMP = "room_temp_entity"  # Echter Raumtemperatursensor (optional)
CONF_DEFROST = "defrost_entity"  # Abtau-Sensor (optional: binary_sensor oder sensor)
CONF_INDOOR_UNITS = "indoor_units"  # weitere Innengeräte (nur Anzeige)

# --- Regel-Parameter (auf das absolut notwendige Minimum reduziert) -----------------------
CONF_INTERVAL = "interval_s"
CONF_FAULT_TIMEOUT = "fault_timeout_min"
CONF_DEADBAND = "deadband_hz"
CONF_MIN_HZ_COLD = "min_hz_cold"
CONF_MIN_HZ_NORMAL = "min_hz_normal"
CONF_MIN_HZ_WARM = "min_hz_warm"
CONF_RESTART_MARGIN = "restart_margin_k"
CONF_MAX_OFFSET = "max_offset"
CONF_MAX_ROOM_OVERHEAT = "max_room_overheat"
CONF_WEATHER_TRIGGER_DELTA = "weather_trigger_delta_k"
CONF_PROBE_INTERVAL = "probe_interval_min"

DEFAULT_NAME = "AC PID Frequency"
DEFAULT_FAULT_TIMEOUT_MIN = 10

# Standardwerte der Regel-Parameter
TUNING_DEFAULTS: dict[str, float] = {
    CONF_INTERVAL: 60.0,
    CONF_FAULT_TIMEOUT: DEFAULT_FAULT_TIMEOUT_MIN,
    CONF_DEADBAND: 2.0,
    CONF_MIN_HZ_COLD: 24.0,
    CONF_MIN_HZ_NORMAL: 18.0,
    CONF_MIN_HZ_WARM: 14.0,
    CONF_RESTART_MARGIN: 0.0,
    CONF_MAX_OFFSET: 2.0,
    CONF_MAX_ROOM_OVERHEAT: 1.0,
    CONF_WEATHER_TRIGGER_DELTA: 5.0,
    CONF_PROBE_INTERVAL: 240.0,
}

# --- Laufzeitwerte (per Entität änderbar, im Store gespeichert) ---------------------------
DEFAULT_TARGET_HZ = 30
TARGET_HZ_MIN, TARGET_HZ_MAX = 10, 120

# --- Temperatur-Automatik ------------------------------------------------------------------
DEFAULT_ROOM_SETPOINT = 20.0
ROOM_SETPOINT_MIN, ROOM_SETPOINT_MAX = 10, 26  # Solltemperatur der Automatik, 0,5-K-Schritte

# --- Regler-Status ------------------------------------------------------------------------
STATUS_OFF = "off"  # Regler ausgeschaltet
STATUS_IDLE = "idle"  # Anlage nicht im Heizbetrieb
STATUS_WAITING = "waiting"  # Eingangsdaten fehlen, letzter Wert wird gehalten
STATUS_FAULT = "fault"  # Eingangsdaten fehlen zu lange, Sensor ist unavailable
STATUS_DEFROST = "defrost"  # Abtauen aktiv
STATUS_POST_DEFROST = "post_defrost"  # Haltephase nach dem Abtauen
STATUS_RESTART_WAIT = "restart_wait"  # Kompressor aus, Raum noch zu warm: kein Neustart-Anschub
STATUS_OVERHEAT = "overheat"  # Raum überhitzt, thermischer Schutz aktiv
STATUS_MIN_MOD = "min_mod"  # Ziel liegt unter erreichbarer Mindestmodulation, stabil gehalten

STATUSES = [
    STATUS_OFF,
    STATUS_IDLE,
    "raise",
    "lower",
    "hold",
    STATUS_MIN_MOD,
    STATUS_DEFROST,
    STATUS_POST_DEFROST,
    STATUS_OVERHEAT,
    STATUS_RESTART_WAIT,
    STATUS_WAITING,
    STATUS_FAULT,
]

HVAC_MODE_ACTIVE = "heat"  # Heizen

STORAGE_VERSION = 1

# --- Frontend -----------------------------------------------------------------------------
CARD_FILE = "ac-pid-frequency-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE}"
