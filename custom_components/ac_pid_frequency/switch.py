"""Schalter: Hz-Regelung ein/aus."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .controller import AcPidFrequencyController
from .entity import AcPidFrequencyEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(
        [EnabledSwitch(entry.runtime_data), TemperatureAutoSwitch(entry.runtime_data)]
    )


class EnabledSwitch(AcPidFrequencyEntity, SwitchEntity):
    """Aus: Vorgetäuschter Sensor reicht echte Raumtemperatur durch (oder unavailable)."""

    _attr_icon = "mdi:thermostat-auto"

    def __init__(self, controller: AcPidFrequencyController) -> None:
        super().__init__(controller, "enabled")

    @property
    def is_on(self) -> bool:
        return self.controller.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.controller.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.controller.async_set_enabled(False)


class TemperatureAutoSwitch(AcPidFrequencyEntity, SwitchEntity):
    """Temperatur-Automatik: passt die Ziel-Frequenz langsam an eine Raum-Solltemperatur an.

    Lässt sich nur einschalten, wenn die Hz-Regelung läuft und ein echter Raumtemperatursensor
    konfiguriert ist. Beim Ausschalten wird die vorherige Ziel-Frequenz wiederhergestellt.
    """

    _attr_icon = "mdi:home-thermometer"

    def __init__(self, controller: AcPidFrequencyController) -> None:
        super().__init__(controller, "temperature_auto")

    @property
    def is_on(self) -> bool:
        return self.controller.auto_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.controller.async_set_auto(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.controller.async_set_auto(False)

