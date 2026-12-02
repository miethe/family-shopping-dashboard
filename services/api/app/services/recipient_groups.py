"""Budget and coverage rules shared by the two event views."""

from decimal import Decimal

from app.schemas.recipient_groups import FairnessGap, GroupCard, GroupPerson, GroupProgress


def sum_progress(rows: list[GroupPerson]) -> GroupProgress:
    visible = [row.progress for row in rows if row.progress is not None]
    return GroupProgress(
        bought=sum(row.bought for row in visible),
        planned_count=sum(row.planned_count for row in visible),
        spent=sum((row.spent for row in visible), Decimal(0)),
        planned=sum((row.planned for row in visible), Decimal(0)),
    )


def person_progress(gifts) -> GroupProgress:
    progress = GroupProgress()
    for gift in gifts:
        cost = (gift.price or Decimal(0)) * gift.quantity
        if gift.state in ("idea", "to_buy"):
            progress.planned_count += gift.quantity
            progress.planned += cost
        else:
            progress.bought += gift.quantity
            progress.spent += cost
    return progress


def is_covered(progress: GroupProgress, count: int | None, money: Decimal | None) -> bool:
    if count is None and money is None:
        return progress.bought >= 1
    return (count is None or progress.bought >= count) and (
        money is None or progress.spent >= money
    )


def fairness_gap(people: list[GroupPerson]) -> FairnessGap | None:
    if len(people) < 2:
        return None
    behind, *_, ahead = sorted(people, key=lambda row: (row.progress.bought, row.progress.spent))
    count = ahead.progress.bought - behind.progress.bought
    money = max(Decimal(0), ahead.progress.spent - behind.progress.spent)
    return FairnessGap(ahead=ahead.person_name, behind=behind.person_name, count=count, money=money)


def sum_targets(values):
    targets = [value for value in values if value is not None]
    return sum(targets) if targets else None


def group_card(identifier, name, shape, people, *, is_kids=False, count=None, money=None):
    visible = [row for row in people if not row.is_own]
    own_only = bool(people) and not visible
    return GroupCard(
        id=identifier,
        name=name,
        shape=shape,
        is_kids=is_kids,
        people=people,
        progress=None if own_only else sum_progress(visible),
        eligible=None if own_only or shape != "per_person" else len(visible),
        covered=None if own_only or shape != "per_person" else sum(row.covered for row in visible),
        unit_count_target=None if own_only else count,
        unit_money_target=None if own_only else money,
        count_target=None
        if own_only
        else (sum_targets(row.count_target for row in visible) if shape == "per_person" else count),
        money_target=None
        if own_only
        else (sum_targets(row.money_target for row in visible) if shape == "per_person" else money),
        fairness=fairness_gap(visible) if is_kids else None,
    )
