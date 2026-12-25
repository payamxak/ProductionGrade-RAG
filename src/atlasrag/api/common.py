from typing import Annotated, cast

from fastapi import Depends, Query, Request
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from atlasrag.config import Settings

ShortName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100_000)]


def reject_nul(value: object) -> None:
    if isinstance(value, str) and "\0" in value:
        raise ValueError("NUL characters are not supported")
    if isinstance(value, dict):
        for element in value.values():
            reject_nul(element)
    if isinstance(value, list):
        for element in value:
            reject_nul(element)


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def reject_invalid_text(cls, data: object) -> object:
        reject_nul(data)
        return data


class OutputModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


AppSettings = Annotated[Settings, Depends(get_settings)]
