from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class SignupRequest(BaseModel):
    username: Annotated[
        str, Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    ]
    email: EmailStr
    password: Annotated[str, Field(min_length=8)]

    @field_validator("password")
    @classmethod
    def _password_fits_bcrypt(cls, v: str) -> str:
        if len(v.encode()) > 72:
            raise ValueError("password must be at most 72 bytes")
        return v


class LoginRequest(BaseModel):
    username_or_email: Annotated[str, Field(min_length=1)]
    password: Annotated[str, Field(min_length=1)]


class AuthUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
