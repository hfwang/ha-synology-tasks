"""Data models for the Synology Tasks integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import NotRequired, TypedDict

from .const import EXIT_TYPE_RUNNING

_DSM_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


class SynologyResponse(TypedDict):
    """Synology response."""

    success: bool
    data: dict


class SynologyAuthData(TypedDict):
    """Synology authentication data."""

    account: str
    device_id: str
    ik_message: str
    is_portal_port: bool
    sid: str
    synotoken: str


class SynologyTask(TypedDict):
    """Task data from Synology API."""

    name: str
    action: str
    can_delete: bool
    can_edit: bool
    can_run: bool
    enable: bool
    id: int
    next_trigger_time: str
    owner: str
    real_owner: NotRequired[str]
    type: str


class SynologyTaskHistory(TypedDict):
    """Task history entry from SYNO.Core.TaskScheduler get_history_status_list."""

    exit_code: NotRequired[int]
    exit_type: NotRequired[str]
    start_time: NotRequired[str]
    stop_time: NotRequired[str]
    timestamp: NotRequired[str]


class SynologyTaskData(TypedDict):
    """Synology task data."""

    tasks: list[SynologyTask]


def _clean_timestamp(value: str | None) -> str | None:
    """Normalize an optional DSM timestamp string."""
    if not value or value == "-":
        return None
    return value


def _compute_duration_seconds(start: str | None, stop: str | None) -> int | None:
    """Compute elapsed seconds between DSM start_time and stop_time strings."""
    if not start or not stop:
        return None
    try:
        start_dt = datetime.strptime(start, _DSM_TIME_FORMAT).replace(tzinfo=UTC)
        stop_dt = datetime.strptime(stop, _DSM_TIME_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return None
    elapsed = int((stop_dt - start_dt).total_seconds())
    return elapsed if elapsed >= 0 else None


@dataclass
class Task:
    """Task entity data."""

    id: int
    name: str
    type: str
    owner: str
    real_owner: str
    enabled: bool
    can_run: bool
    next_run_time: str
    is_running: bool = False
    last_run_start: str | None = None
    last_run_stop: str | None = None
    last_run_duration: int | None = None
    last_exit_code: int | None = None
    last_exit_type: str | None = None

    @classmethod
    def from_api(
        cls,
        data: SynologyTask,
        latest_history: SynologyTaskHistory | None = None,
    ) -> Task:
        """Create Task from API response data and optional latest history entry."""
        is_running = False
        last_run_start: str | None = None
        last_run_stop: str | None = None
        last_run_duration: int | None = None
        last_exit_code: int | None = None
        last_exit_type: str | None = None

        if latest_history:
            raw_exit_type = latest_history.get("exit_type") or None
            last_exit_type = raw_exit_type
            last_run_start = _clean_timestamp(latest_history.get("start_time"))
            if raw_exit_type == EXIT_TYPE_RUNNING:
                is_running = True
            else:
                last_run_stop = _clean_timestamp(latest_history.get("stop_time"))
                last_exit_code = latest_history.get("exit_code")
                last_run_duration = _compute_duration_seconds(
                    last_run_start, last_run_stop
                )

        return cls(
            id=data["id"],
            name=data["name"],
            type=data["type"],
            owner=data["owner"],
            real_owner=data.get("real_owner") or data["owner"],
            enabled=data["enable"],
            can_run=data["can_run"],
            next_run_time=data["next_trigger_time"],
            is_running=is_running,
            last_run_start=last_run_start,
            last_run_stop=last_run_stop,
            last_run_duration=last_run_duration,
            last_exit_code=last_exit_code,
            last_exit_type=last_exit_type,
        )
