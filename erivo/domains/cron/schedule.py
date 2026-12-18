from calendar import monthrange
from datetime import UTC, datetime, timedelta
from re import search
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from pydantic import BaseModel, Field, field_validator, model_validator


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class IntervalSchedule(BaseModel):
    type: Literal["interval"]
    value: int = Field(ge=1)
    unit: Literal["minute", "hour", "day", "week", "month", "year"]

    @model_validator(mode="after")
    def limit_interval(self) -> "IntervalSchedule":
        if (
            self.value
            > {"minute": 525600, "hour": 8760, "day": 365, "week": 52, "month": 12, "year": 1}[
                self.unit
            ]
        ):
            raise ValueError("Interval must be at most one year")
        return self


class CrontabSchedule(BaseModel):
    type: Literal["crontab"]
    value: str = Field(max_length=128)

    @field_validator("value")
    @classmethod
    def validate_crontab(cls, value: str) -> str:
        value = " ".join(value.split())
        if (
            len(value.split()) != 5
            or search(r"\br(?:\b|\()", value.lower())
            or not croniter.is_valid(value, strict=True)
        ):
            raise ValueError("Expected a five-field cron expression")
        return value


class CronConfig(BaseModel):
    schedule: Annotated[IntervalSchedule | CrontabSchedule, Field(discriminator="type")]
    timezone: str = Field(default="UTC", max_length=128)
    checkin_margin: int = Field(default=1, ge=0, le=1440)
    max_runtime: int = Field(default=30, ge=1, le=1440 * 28)
    failure_issue_threshold: int = Field(default=1, ge=1, le=100)
    recovery_threshold: int = Field(default=1, ge=1, le=100)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Expected an IANA timezone") from exc
        return value

    def next_after(self, anchor: datetime, after: datetime) -> datetime:
        """Return the first scheduled time strictly after `after`, and after `anchor`."""
        tz = ZoneInfo(self.timezone)
        anchor, after = utc(anchor), max(utc(after), utc(anchor))
        schedule = self.schedule
        if isinstance(schedule, CrontabSchedule):
            return utc(croniter(schedule.value, after.astimezone(tz)).get_next(datetime))
        if schedule.unit in ("minute", "hour"):
            step = timedelta(minutes=schedule.value * (60 if schedule.unit == "hour" else 1))
            return anchor + (1 + (after - anchor) // step) * step

        # Calendar intervals preserve local wall time; skip dates like February 31.
        local = anchor.astimezone(tz)
        cursor = after.astimezone(tz)
        if schedule.unit in ("day", "week"):
            days = schedule.value * (7 if schedule.unit == "week" else 1)
            count = max(1, (cursor.date() - local.date()).days // days)
            candidate = utc(local + timedelta(days=count * days))
            return (
                candidate if candidate > after else utc(local + timedelta(days=(count + 1) * days))
            )

        months = schedule.value * (12 if schedule.unit == "year" else 1)
        month = local.year * 12 + local.month - 1
        count = max(1, (cursor.year * 12 + cursor.month - 1 - month) // months)
        while True:
            year, offset = divmod(month + count * months, 12)
            if local.day <= monthrange(year, offset + 1)[1]:
                candidate = utc(local.replace(year=year, month=offset + 1))
                if candidate > after:
                    return candidate
            count += 1
