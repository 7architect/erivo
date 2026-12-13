from datetime import datetime

from pydantic import BaseModel, Field

from erivo.domains.events.models import Event


class EventOut(BaseModel):
    id: str
    event_id: str = Field(alias="eventID")
    group_id: str = Field(alias="groupID")
    project_id: str = Field(alias="projectID")
    date_created: datetime = Field(alias="dateCreated")
    title: str
    message: str
    platform: str
    release: str | None
    environment: str | None

    @classmethod
    def from_event(cls, event: Event) -> "EventOut":
        return cls(
            id=event.event_id.hex,
            eventID=event.event_id.hex,
            groupID=str(event.issue_id),
            projectID=str(event.project_id),
            dateCreated=event.timestamp,
            title=event.title,
            message=event.title,
            platform=event.platform,
            release=event.release,
            environment=event.environment,
        )


class AttachmentOut(BaseModel):
    id: str
    name: str
    size: int
