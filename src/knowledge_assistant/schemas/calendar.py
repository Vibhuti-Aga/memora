from datetime import datetime

from pydantic import BaseModel


class Schedule(BaseModel):
    start: datetime
