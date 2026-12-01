"""DTOs for the signed-in account claim flow."""

from pydantic import BaseModel


class PersonClaim(BaseModel):
    user_id: int
    person_id: int
    email: str


class PersonClaims(BaseModel):
    viewer_person_id: int | None
    bindings: list[PersonClaim]
