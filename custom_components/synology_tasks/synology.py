"""API client for Synology DSM."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

import requests
from homeassistant.exceptions import HomeAssistantError

from .const import (
    API_ENABLE_SYNO_TOKEN,
    API_ENTRY_REQUEST,
    API_ERROR_CODE_INVALID_SESSION,
    API_HISTORY_BATCH_SIZE,
    API_LOGIN,
    API_METHOD_ENTRY_REQUEST,
    API_METHOD_LOGIN,
    API_METHOD_TASK_SCHEDULER,
    API_METHOD_TASK_SCHEDULER_HISTORY,
    API_METHOD_TASK_SCHEDULER_RUN,
    API_SORT_BY_NAME,
    API_SORT_DIRECTION_ASC,
    API_SYNO_TOKEN,
    API_TASK_LIMIT,
    API_TASK_OFFSET,
    API_TASK_SCHEDULER,
    API_UNKNOWN,
    API_VERSION_ENTRY_REQUEST,
    API_VERSION_LOGIN,
    API_VERSION_TASK_SCHEDULER,
    API_VERSION_TASK_SCHEDULER_HISTORY,
    API_VERSION_TASK_SCHEDULER_RUN,
    API_WEBAPI_ENDPOINT,
    API_YES,
    DATA_CODE_KEY,
    DATA_ERROR_KEY,
    DATA_KEY,
    DATA_SID_KEY,
    DATA_SUCCESS_KEY,
    DATA_SYNOTOKEN_KEY,
    DATA_TASKS_KEY,
    PROTOCOL_HTTP,
    PROTOCOL_HTTPS,
)
from .models import (
    SynologyAuthData,
    SynologyResponse,
    SynologyTask,
    SynologyTaskData,
    SynologyTaskHistory,
    Task,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


class SynologyDSM:
    """Synology DSM API client."""

    def __init__(self, hass: HomeAssistant, dsm_entry: ConfigEntry) -> None:
        """Initialize the API client."""
        self.hass = hass

        host = dsm_entry.data.get("host")
        port = dsm_entry.data.get("port")
        ssl = dsm_entry.data.get("ssl", True)

        self._verify_ssl = dsm_entry.data.get("verify_ssl", True)
        self._username = dsm_entry.data.get("username")
        self._password = dsm_entry.data.get("password")
        self._device_token = dsm_entry.data.get("device_token")
        self._url = f"{(ssl and PROTOCOL_HTTPS) or PROTOCOL_HTTP}://{host}:{port}{API_WEBAPI_ENDPOINT}"

        self._session = None
        self._sid = None
        self._synotoken = None

    async def get_tasks(self) -> list[Task]:
        """Get list of tasks along with their latest execution history."""
        try:
            return await self.hass.async_add_executor_job(self._sync_get_tasks)
        except Exception as err:
            _LOGGER.exception("Error getting tasks")
            raise SynologyTaskRunError from err

    def _sync_get_tasks(self) -> list[Task]:
        """Fetch scheduled tasks and batch-fetch their latest run history."""
        params = {
            "api": API_TASK_SCHEDULER,
            "method": API_METHOD_TASK_SCHEDULER,
            "version": API_VERSION_TASK_SCHEDULER,
            "sort_by": API_SORT_BY_NAME,
            "sort_direction": API_SORT_DIRECTION_ASC,
            "limit": API_TASK_LIMIT,
            "offset": API_TASK_OFFSET,
        }
        response = self._sync_request(params)
        tasks_data: SynologyTaskData = response.get(DATA_KEY, {})
        tasks: list[SynologyTask] = tasks_data.get(DATA_TASKS_KEY, [])
        if not tasks:
            return []

        histories: dict[int, SynologyTaskHistory] = {}
        try:
            histories = self._sync_get_latest_histories(
                [task["id"] for task in tasks]
            )
        except SynologyDSMAPIError:
            _LOGGER.warning(
                "Unable to fetch task run history from DSM; continuing without "
                "running status"
            )

        return [Task.from_api(task, histories.get(task["id"])) for task in tasks]

    def _sync_get_latest_histories(
        self, task_ids: list[int]
    ) -> dict[int, SynologyTaskHistory]:
        """Batch-fetch the latest history status entry for each task ID."""
        latest: dict[int, SynologyTaskHistory] = {}
        for offset in range(0, len(task_ids), API_HISTORY_BATCH_SIZE):
            batch = task_ids[offset : offset + API_HISTORY_BATCH_SIZE]
            compound = json.dumps(
                [
                    {
                        "api": API_TASK_SCHEDULER,
                        "method": API_METHOD_TASK_SCHEDULER_HISTORY,
                        "version": API_VERSION_TASK_SCHEDULER_HISTORY,
                        "id": task_id,
                    }
                    for task_id in batch
                ]
            )
            params = {
                "api": API_ENTRY_REQUEST,
                "method": API_METHOD_ENTRY_REQUEST,
                "version": API_VERSION_ENTRY_REQUEST,
                "stop_when_error": "false",
                "mode": '"sequential"',
                "compound": compound,
            }
            response = self._sync_request(params)
            results = response.get(DATA_KEY, {}).get("result", [])
            for task_id, item in zip(batch, results, strict=False):
                if not item.get(DATA_SUCCESS_KEY, False):
                    _LOGGER.debug(
                        "DSM get_history_status_list failed for task_id=%s: %s",
                        task_id,
                        item.get(DATA_ERROR_KEY),
                    )
                    continue
                entries = item.get(DATA_KEY)
                if isinstance(entries, list) and entries:
                    latest[task_id] = entries[0]
        return latest

    async def run_task(self, task_id: int, real_owner: str) -> None:
        """Run a scheduled task by ID and owner via DSM compound API."""
        compound = json.dumps(
            [
                {
                    "api": API_TASK_SCHEDULER,
                    "method": API_METHOD_TASK_SCHEDULER_RUN,
                    "version": API_VERSION_TASK_SCHEDULER_RUN,
                    "tasks": [{"id": task_id, "real_owner": real_owner}],
                }
            ]
        )
        params = {
            "api": API_ENTRY_REQUEST,
            "method": API_METHOD_ENTRY_REQUEST,
            "version": API_VERSION_ENTRY_REQUEST,
            "stop_when_error": "false",
            "mode": '"sequential"',
            "compound": compound,
        }

        _LOGGER.debug(
            "Running task via DSM compound API: task_id=%s, real_owner=%s",
            task_id,
            real_owner,
        )

        try:
            response = await self.hass.async_add_executor_job(
                self._sync_request, params
            )
            self._check_compound_response(response)
            _LOGGER.debug(
                "DSM run_task response for task_id=%s: success=%s",
                task_id,
                response.get(DATA_SUCCESS_KEY),
            )
        except Exception as err:
            _LOGGER.exception("Error running task_id '%s'", task_id)
            raise SynologyTaskRunError from err

    @staticmethod
    def _check_compound_response(response: SynologyResponse) -> None:
        """Raise SynologyDSMAPIError if a compound API response reported failure."""
        data = response.get(DATA_KEY, {})
        results = data.get("result", [])
        if data.get("has_fail") or (
            results and not results[0].get(DATA_SUCCESS_KEY, False)
        ):
            inner_err = results[0].get(DATA_ERROR_KEY, {}) if results else {}
            error_code = inner_err.get(DATA_CODE_KEY, API_UNKNOWN)
            _LOGGER.error("DSM compound run_task failed: %s", response)
            error_message = f"Received compound error code: {error_code}"
            raise SynologyDSMAPIError(error_message)

    def _sync_login(self) -> None:
        """Login to the DSM."""
        if self._session is None:
            self._session = requests.Session()

        params = {
            "api": API_LOGIN,
            "version": API_VERSION_LOGIN,
            "method": API_METHOD_LOGIN,
            API_ENABLE_SYNO_TOKEN: API_YES,
            "account": self._username,
            "passwd": self._password,
        }
        if self._device_token:
            params["device_id"] = self._device_token

        response = self._sync_request(params, is_login=True)
        data: SynologyAuthData = response.get(DATA_KEY, {})
        self._sid = data.get(DATA_SID_KEY)
        self._synotoken = data.get(DATA_SYNOTOKEN_KEY)

    def _sync_request(
        self, params: dict | None = None, *, is_login: bool = False
    ) -> SynologyResponse:
        """Do a request to the DSM."""
        if not is_login and (not self._sid or not self._synotoken or not self._session):
            self._sync_login()

        params[API_SYNO_TOKEN] = self._synotoken

        response: SynologyResponse | None = None
        try:
            r = self._session.get(self._url, params=params, verify=self._verify_ssl)
            response = r.json()
        except Exception as err:
            _LOGGER.exception("Unable to get response form DSM")
            raise SynologyDSMAPIError from err

        if not response.get(DATA_SUCCESS_KEY, False):
            error_code = response.get(DATA_ERROR_KEY, {}).get(
                DATA_CODE_KEY, API_UNKNOWN
            )
            # Session expired (e.g. after ~20 min): re-login and retry once
            if (
                not is_login
                and error_code == API_ERROR_CODE_INVALID_SESSION
                and self._sid
            ):
                _LOGGER.debug(
                    "DSM session expired (error %s), re-logging in and retrying",
                    error_code,
                )
                self._sid = None
                self._synotoken = None
                self._sync_login()
                params[API_SYNO_TOKEN] = self._synotoken
                r = self._session.get(self._url, params=params, verify=self._verify_ssl)
                response = r.json()
                if response.get(DATA_SUCCESS_KEY, False):
                    return response
                error_code = response.get(DATA_ERROR_KEY, {}).get(
                    DATA_CODE_KEY, API_UNKNOWN
                )
            _LOGGER.error("Error requesting: %s", r.text)
            error_message = f"Received error code: {error_code}"
            raise SynologyDSMAPIError(error_message)

        return response


class SynologyTaskRunError(HomeAssistantError):
    """Error to indicate the task run failed."""


class SynologyDSMAPIError(HomeAssistantError):
    """Error to indicate the DSM API error."""
