from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.group import Group, PersonGroup
from app.models.occurrence import Occurrence, OccurrenceGift, RecipientEnvelope
from app.models.person import Person
from app.models.person_binding import PersonBinding
from tests.integration.test_roll_call import BASE, event_with_people, plan_gift, read


@pytest.mark.asyncio
async def test_shapes_targets_memberships_and_budget_split(
    client, buyer_headers, async_session, test_occasion
):
    child = Person(display_name="Synthetic youngest", birthdate=date(2017, 3, 4))
    adult = Person(display_name="Synthetic maker")
    other = Person(display_name="Synthetic neighbor")
    newcomer = Person(display_name="Synthetic new member")
    event_date = date(2026, 12, 25)
    event, (kid_envelope, adult_envelope, other_envelope) = await event_with_people(
        async_session, test_occasion.id, event_date, [(child, 4), (adult, None), (other, 2)]
    )
    event.budget_total = Decimal("300.00")
    kid_envelope.money_allowance = Decimal("60.00")
    legacy = Group(name="Legacy neighbors")
    async_session.add_all([newcomer, legacy])
    await async_session.flush()
    async_session.add(PersonGroup(group_id=legacy.id, person_id=other.id))
    await plan_gift(async_session, kid_envelope, phase="wrapped", quantity=2)
    await plan_gift(async_session, kid_envelope, quantity=3)
    await plan_gift(async_session, adult_envelope, phase="in_hand")
    await plan_gift(async_session, other_envelope, phase="given")
    path = f"{BASE}/occurrences/{event.id}"
    initial = await read(client, f"{path}/groups", buyer_headers)
    assert [group["name"] for group in initial["groups"]] == ["Kids", "Legacy neighbors"]
    assert initial["groups"][1]["covered"] == 0
    assert initial["groups"][0]["people"][0]["count_target"] == 4

    async def create(**data):
        return await client.post(f"{path}/groups", json=data, headers=buyer_headers)

    assert (await create(name=" ", shape="exchange", member_ids=[])).status_code == 422
    assert (
        await create(name="Bad pot", shape="shared_pot", count_target=1, member_ids=[])
    ).status_code == 422
    assert (await create(name="Bad member", shape="exchange", member_ids=[9999])).status_code == 404
    for group in [
        dict(
            name="Kids",
            shape="per_person",
            count_target=2,
            money_target="25",
            member_ids=[child.id],
        ),
        dict(name="Studio", shape="shared_pot", money_target="100", member_ids=[adult.id]),
        dict(
            name="Book swap",
            shape="exchange",
            count_target=1,
            money_target="20",
            member_ids=[adult.id, newcomer.id],
        ),
        dict(name="Friends", shape="per_person", member_ids=[adult.id, newcomer.id]),
    ]:
        result = await create(**group)
        assert result.status_code == 201, result.text

    budgets = await read(client, f"{path}/budgets", buyer_headers)
    assert budgets == await read(client, f"{path}/groups", buyer_headers)
    groups = {group["name"]: group for group in budgets["groups"]}
    kids = groups["Kids"]
    assert kids["is_kids"]
    assert kids["progress"] == dict(bought=2, planned_count=3, spent="24.00", planned="36.00")
    assert kids["covered"] == 0  # The gift-count target is met, but the dollar target is short.
    assert kids["eligible"] == 1
    assert groups["Studio"]["money_target"] == "100.00"
    assert groups["Studio"]["progress"]["spent"] == "12.00"
    assert groups["Book swap"]["count_target"] == 1
    assert groups["Book swap"]["money_target"] == "20.00"
    assert len(groups["Book swap"]["people"]) == 2
    assert groups["Friends"]["eligible"] == 2
    assert groups["Friends"]["covered"] == 1  # With no target, one bought covers the member.
    total = budgets["total"]
    assert total == dict(bought=4, planned_count=3, spent="48.00", planned="36.00")
    assert sum(Decimal(item["spent"]) for item in budgets["segments"]) == Decimal(total["spent"])
    assert sum(Decimal(item["planned"]) for item in budgets["segments"]) == Decimal(
        total["planned"]
    )

    await plan_gift(async_session, kid_envelope, phase="bought")
    budgets = await read(client, f"{path}/budgets", buyer_headers)
    assert budgets["groups"][0]["covered"] == 1

    next_event = Occurrence(occasion_id=test_occasion.id, date=date(2027, 12, 25))
    async_session.add(next_event)
    await async_session.commit()
    assert not (await read(client, f"{BASE}/occurrences/{next_event.id}/groups", buyer_headers))[
        "groups"
    ]
    # The HTTP test fixture shares this SQLAlchemy session with its requests.
    # Exercise rollback after the last direct access to fixture ORM objects.
    assert (await create(name="studio", shape="exchange", member_ids=[])).status_code == 409
    assert (await client.patch(path, json={"closed": True}, headers=buyer_headers)).is_success
    assert (await create(name="Closed", shape="exchange", member_ids=[])).status_code == 409


@pytest.mark.asyncio
async def test_surprises_leave_both_views_identical_and_own_figures_blank(
    client, buyer_headers, async_session, test_occasion, test_user
):
    own_id = await async_session.scalar(
        select(PersonBinding.person_id).where(PersonBinding.user_id == test_user.id)
    )
    own = await async_session.get(Person, own_id)
    own.birthdate = date(2018, 1, 1)
    first = Person(display_name="Synthetic Finch", birthdate=date(2015, 1, 1))
    second = Person(display_name="Synthetic Robin", birthdate=date(2016, 1, 1))
    bystander = Person(display_name="Synthetic child", birthdate=date(2016, 1, 1))
    async_session.add(bystander)
    event, envelopes = await event_with_people(
        async_session,
        test_occasion.id,
        date(2026, 12, 25),
        [(own, 5), (first, 2), (second, 2)],
    )
    envelopes[0].money_allowance = Decimal("100")
    await plan_gift(async_session, envelopes[0], phase="given", received=True)
    await plan_gift(async_session, envelopes[1], phase="bought")
    root = f"{BASE}/occurrences/{event.id}"
    created = await client.post(
        f"{root}/groups",
        headers=buyer_headers,
        json={
            "name": "Personal",
            "shape": "shared_pot",
            "money_target": "15",
            "member_ids": [own_id],
        },
    )
    assert created.status_code == 201, created.text
    paths = [f"{root}/groups", f"{root}/budgets"]
    before = [await read(client, path, buyer_headers) for path in paths]
    kids, personal = before[0]["groups"]
    assert kids["fairness"] == {
        "ahead": first.display_name,
        "behind": second.display_name,
        "count": 1,
        "money": "12.00",
    }
    own_row = next(row for row in kids["people"] if row["is_own"])
    assert own_row["gifts"] == []
    assert all(
        own_row[key] is None for key in ("count_target", "money_target", "covered", "progress")
    )
    assert all(personal[key] is None for key in ("count_target", "money_target", "progress"))
    surprise = await plan_gift(async_session, envelopes[0], phase="wrapped")
    incidental = RecipientEnvelope(occurrence_id=event.id, person_id=bystander.id)
    async_session.add(incidental)
    await async_session.flush()
    async_session.add(
        OccurrenceGift(envelope_id=incidental.id, gift_id=surprise.id, phase="bought")
    )
    await async_session.commit()

    assert [await read(client, path, buyer_headers) for path in paths] == before
    assert (await client.get(paths[0])).status_code in (401, 403)
