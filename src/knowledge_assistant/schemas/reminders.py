from typing import Literal

from pydantic import BaseModel

Status = Literal["pending", "in_progress", "completed", "cancelled"]


class Edit(BaseModel):
    status: Status
