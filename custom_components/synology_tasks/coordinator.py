"""Data update coordinator for Synology Tasks."""

from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    ACTIVE_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FAST_POLL_GRACE_SECONDS,
)
from .models import Task
from .synology import SynologyDSM

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


class SynologyTasksCoordinator(DataUpdateCoordinator[list[Task]]):
    """Class to manage fetching Synology task data."""

    def __init__(
        self,
        hass: HomeAssistant,
        dsm_entry: ConfigEntry,
    ) -> None:
        """Initialize the data updater."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )
        self.api = SynologyDSM(self.hass, dsm_entry)
        self._fast_poll_until: float = 0.0

    async def async_notify_task_triggered(self) -> None:
        """Temporarily accelerate polling after a task is triggered from HA."""
        self._fast_poll_until = time.monotonic() + FAST_POLL_GRACE_SECONDS
        fast_interval = timedelta(seconds=ACTIVE_SCAN_INTERVAL)
        if self.update_interval != fast_interval:
            _LOGGER.debug(
                "Switching Synology Tasks polling interval to %ss after trigger",
                ACTIVE_SCAN_INTERVAL,
            )
            self.update_interval = fast_interval
        await self.async_request_refresh()

    async def _async_update_data(self) -> list[Task]:
        """Fetch data from API and adapt polling cadence to running tasks."""
        try:
            tasks = await self.api.get_tasks()
        except Exception as err:
            msg = f"Error communicating with API: {err}"
            raise UpdateFailed(msg) from err

        any_running = any(task.is_running for task in tasks)
        in_grace = time.monotonic() < self._fast_poll_until
        desired_seconds = (
            ACTIVE_SCAN_INTERVAL if (any_running or in_grace) else DEFAULT_SCAN_INTERVAL
        )
        desired_interval = timedelta(seconds=desired_seconds)
        if self.update_interval != desired_interval:
            _LOGGER.debug(
                "Adjusting Synology Tasks polling interval to %ss "
                "(any_running=%s, in_grace=%s)",
                desired_seconds,
                any_running,
                in_grace,
            )
            self.update_interval = desired_interval

        return tasks
