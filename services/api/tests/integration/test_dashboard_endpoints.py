"""Integration tests for dashboard endpoints."""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_get_dashboard(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    """Test getting dashboard data."""
    response = await client.get("/api/v1/dashboard", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()

    # Verify structure
    assert "primary_occasion" in data
    assert "people_needing_gifts" in data
    assert "total_ideas" in data
    assert "total_purchased" in data
    assert "my_assignments" in data

    # Verify types
    assert isinstance(data["people_needing_gifts"], list)
    assert isinstance(data["total_ideas"], int)
    assert isinstance(data["total_purchased"], int)
    assert isinstance(data["my_assignments"], int)


@pytest.mark.asyncio
async def test_get_dashboard_unauthenticated(client: AsyncClient) -> None:
    """Test getting dashboard without authentication returns 401."""
    response = await client.get("/api/v1/dashboard")
    assert response.status_code in [401, 403]


@pytest.mark.asyncio
async def test_home_counts_event_plan_placements(
    client: AsyncClient, async_session, auth_service, auth_headers, test_user, test_person,
) -> None:
    """B4: Home's "N of M gifts bought" counts gifts placed in the event plan."""
    import datetime

    from app.models.gift import Gift
    from app.models.gift_person import GiftPerson, GiftPersonRole
    from app.models.occasion import Occasion, OccasionType
    from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
    from app.models.person import Person
    from app.models.person_binding import PersonBinding
    from app.models.user import User

    soon = datetime.date.today() + datetime.timedelta(days=10)
    occasion = Occasion(name="Synthetic Christmas", type=OccasionType.RECURRING, date=soon,
                        subtype="holiday")
    kid = Person(display_name="Synthetic kid")
    partner = User(email="b4-partner@example.test", password_hash="unused")
    async_session.add_all([occasion, kid, partner])
    await async_session.flush()
    async_session.add(PersonBinding(user_id=test_user.id, person_id=test_person.id, verified=True))
    event = Occurrence(occasion_id=occasion.id, date=soon)
    async_session.add(event)
    await async_session.flush()
    kid_env = RecipientEnvelope(occurrence_id=event.id, person_id=kid.id, planned=True)
    me_env = RecipientEnvelope(occurrence_id=event.id, person_id=test_person.id, planned=True)
    puzzle = Gift(name="Synthetic puzzle", creator_user_id=partner.id)
    sweater = Gift(name="Synthetic sweater", creator_user_id=partner.id)
    surprise = Gift(name="Surprise for me", creator_user_id=partner.id)
    async_session.add_all([kid_env, me_env, puzzle, sweater, surprise])
    await async_session.flush()
    async_session.add_all([
        GiftPerson(gift_id=puzzle.id, person_id=kid.id, role=GiftPersonRole.RECIPIENT),
        GiftPerson(gift_id=sweater.id, person_id=kid.id, role=GiftPersonRole.RECIPIENT),
        GiftPerson(gift_id=surprise.id, person_id=test_person.id, role=GiftPersonRole.RECIPIENT),
        OccurrenceGift(envelope_id=kid_env.id, gift_id=puzzle.id, phase="considering", quantity=1),
        OccurrenceGift(envelope_id=kid_env.id, gift_id=sweater.id, phase="bought", quantity=1),
        OccurrenceGift(envelope_id=me_env.id, gift_id=surprise.id, phase="bought", quantity=1),
    ])
    await async_session.commit()

    data = (await client.get("/api/v1/dashboard", headers=auth_headers)).json()
    primary = data["primary_occasion"]
    assert primary["name"] == "Synthetic Christmas"
    # The surprise for the viewer stays out of their counts.
    assert (primary["purchased_items"], primary["total_items"]) == (1, 2)
