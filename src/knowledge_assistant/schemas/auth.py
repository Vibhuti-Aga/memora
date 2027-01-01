from pydantic import BaseModel, Field, SecretStr


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]{2,39}$")
    password: SecretStr = Field(max_length=256)


class Registration(Credentials, extra="forbid"):
    pass


class ProfileName(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
