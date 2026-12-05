"""DTOs for owner-managed account links and recipient previews."""

from pydantic import BaseModel, Field


class PersonClaim(BaseModel):
    user_id: int
    person_id: int
    email: str
    verified: bool


class BindingAccount(BaseModel):
    user_id: int
    email: str


class BindingChange(BaseModel):
    user_id: int = Field(gt=0)


class PersonClaims(BaseModel):
    viewer_person_id: int | None
    bindings: list[PersonClaim]
    can_manage: bool = False
    accounts: list[BindingAccount] = Field(default_factory=list)


class ViewerPreview(BaseModel):
    access_token: str
    expires_in: int
