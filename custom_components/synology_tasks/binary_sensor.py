"""Support for Synology DSM Task running binary sensors."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTR_CAN_RUN,
    ATTR_LAST_EXIT_CODE,
    ATTR_LAST_EXIT_TYPE,
    ATTR_LAST_RUN_DURATION,
    ATTR_LAST_RUN_START,
    ATTR_LAST_RUN_STOP,
    ATTR_NEXT_RUN_TIME,
    ATTR_TASK_ENABLED,
    ATTR_TASK_ID,
    ATTR_TASK_NAME,
    ATTR_TASK_OWNER,
    ATTR_TASK_TYPE,
    CONF_COORDINATOR,
    CONFIG_DEVICE_IDENTIFIERS,
    CONFIG_DEVICE_MANUFACTURER,
    CONFIG_DEVICE_MODEL,
    CONFIG_DEVICE_NAME,
    CONFIG_DEVICE_SW_VERSION,
    DOMAIN,
    KEY_RUNNING,
)
from .coordinator import SynologyTasksCoordinator

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .models import Task

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class SynologyTaskBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Class describing Synology task binary sensor entities."""

    value_fn: Callable[[Task], bool] = lambda _: False


TASK_BINARY_SENSORS = [
    SynologyTaskBinarySensorEntityDescription(
        key=KEY_RUNNING,
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda task: task.is_running,
    ),
]


class SynologyTaskBinarySensor(
    CoordinatorEntity[SynologyTasksCoordinator], BinarySensorEntity
):
    """Representation of a Synology task running binary sensor."""

    entity_description: SynologyTaskBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: SynologyTasksCoordinator,
        task: Task,
        entity_description: SynologyTaskBinarySensorEntityDescription,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self.entity_description = entity_description
        self._task = task
        task_name_id = "".join(c if c.isalnum() or c == " " else "_" for c in task.name)
        task_name_id = task_name_id.lower().replace(" ", "_")
        self._attr_unique_id = f"{task_name_id}_{task.id}_{entity_description.key}"
        self.unique_id = self._attr_unique_id

        if config_entry.data.get(CONFIG_DEVICE_IDENTIFIERS):
            identifiers = {
                tuple(identifier)
                for identifier in config_entry.data[CONFIG_DEVICE_IDENTIFIERS]
            }
            self._attr_device_info = DeviceInfo(
                identifiers=identifiers,
                name=config_entry.data.get(CONFIG_DEVICE_NAME),
                manufacturer=config_entry.data.get(CONFIG_DEVICE_MANUFACTURER),
                model=config_entry.data.get(CONFIG_DEVICE_MODEL),
                sw_version=config_entry.data.get(CONFIG_DEVICE_SW_VERSION),
            )

        self._attr_name = task.name
        self._attr_has_entity_name = False

    @property
    def is_on(self) -> bool | None:
        """Return true if the task is currently running."""
        if not (task := self._get_task()):
            return None
        return self.entity_description.value_fn(task)

    @property
    def extra_state_attributes(self) -> dict[str, str | int | bool | datetime | None]:
        """Return the state attributes."""
        if not (task := self._get_task()):
            return {}

        return {
            ATTR_TASK_ID: task.id,
            ATTR_TASK_NAME: task.name,
            ATTR_TASK_TYPE: task.type,
            ATTR_TASK_OWNER: task.owner,
            ATTR_TASK_ENABLED: task.enabled,
            ATTR_NEXT_RUN_TIME: task.next_run_time,
            ATTR_CAN_RUN: task.can_run,
            ATTR_LAST_RUN_START: task.last_run_start,
            ATTR_LAST_RUN_STOP: task.last_run_stop,
            ATTR_LAST_RUN_DURATION: task.last_run_duration,
            ATTR_LAST_EXIT_CODE: task.last_exit_code,
            ATTR_LAST_EXIT_TYPE: task.last_exit_type,
        }

    def _get_task(self) -> Task | None:
        """Get the task data from the coordinator."""
        if not self.coordinator.data:
            return None
        return next(
            (task for task in self.coordinator.data if task.id == self._task.id),
            None,
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Synology task binary sensors."""
    coordinator: SynologyTasksCoordinator = hass.data[DOMAIN][entry.entry_id][
        CONF_COORDINATOR
    ]

    @callback
    def _create_entities(tasks: list[Task]) -> list[SynologyTaskBinarySensor]:
        """Create binary sensor entities for the tasks."""
        entities: list[SynologyTaskBinarySensor] = []

        for task in tasks:
            entities.extend(
                SynologyTaskBinarySensor(
                    coordinator=coordinator,
                    task=task,
                    entity_description=description,
                    config_entry=entry,
                )
                for description in TASK_BINARY_SENSORS
            )

        return entities

    initial_entities = _create_entities(coordinator.data)
    async_add_entities(initial_entities)

    existing_ids = {entity.unique_id for entity in initial_entities}

    @callback
    def _async_update_entities() -> None:
        """Create new entities for new tasks."""
        new_entities = []
        current_entities = _create_entities(coordinator.data)

        for entity in current_entities:
            if entity.unique_id not in existing_ids:
                new_entities.append(entity)
                existing_ids.add(entity.unique_id)

        if new_entities:
            async_add_entities(new_entities)

    coordinator.async_add_listener(_async_update_entities)
