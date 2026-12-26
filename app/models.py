from dataclasses import dataclass
from datetime import date
from enum import Enum


class Status(str, Enum):
    PENDING = "Pending"
    ACTIVE = "In Progress"
    DONE = "Completed"


@dataclass(frozen=True)
class Task:
    id: int
    title: str
    parent_id: int | None
    description: str | None
    status: Status
    deadline: date | None
    priority: int
    label: str | None
    subtasks: int
    time_spent: int

    @classmethod
    def from_row(cls, row):
        fields = dict(row)
        fields.pop("sort_date", None)
        fields["status"] = Status(fields["status"])
        if fields["deadline"]:
            fields["deadline"] = date.fromisoformat(fields["deadline"])
        return cls(**fields)
