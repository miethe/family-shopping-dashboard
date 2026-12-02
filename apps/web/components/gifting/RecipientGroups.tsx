"use client";

import { useState } from "react";
import type { CSSProperties, FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { GiftImage } from "@/components/common/GiftImage";
import { Icon } from "@/components/ui/icon";
import { StickerAvatar } from "@/components/ui/sticker-avatar";
import { useGiftingMutation } from "@/hooks/useGifting";
import { giftingApi } from "@/lib/api/gifting";
import type {
  ClosetGift, GroupPerson, GroupProgress, GroupShape, RecipientGroup,
  RecipientGroupInput, RecipientGroupsData,
} from "@/lib/api/gifting";
import { dateLabel, money, QueryState } from "./shared";
import shell from "./roll-call.module.css";
import styles from "./recipient-groups.module.css";

const tones = ["berry", "gold", "pine", "plum", "rust", "blue"];
const shades = ["pink", "mint", "butter", "lavender"];
const shapes = [
  { id: "per_person", name: "Per person", detail: "Each member gets their own target.", icon: "group" },
  { id: "shared_pot", name: "Shared pot", detail: "Everyone shares one budget.", icon: "inventory_2" },
  { id: "exchange", name: "Exchange", detail: "Set a group gift count and price cap.", icon: "card_giftcard" },
] as const;
const giftStates = { idea: "Idea", to_buy: "To buy", bought: "Bought", wrapped: "Wrapped", given: "Given" };

function Bar({ spent, planned, target }: { spent: number; planned: number; target: string | null }) {
  const capacity = Number(target) > 0 ? Number(target) : Math.max(spent + planned, 1);
  const boughtWidth = Math.min(100, 100 * spent / capacity);
  const plannedWidth = Math.min(100 - boughtWidth, 100 * planned / capacity);
  return (
    <span className={styles.bar} aria-hidden="true">
      <i style={{ width: `${boughtWidth}%` }} />
      <i data-planned style={{ width: `${plannedWidth}%` }} />
    </span>
  );
}

function Pips({ bought, planned = 0, target }: { bought: number; planned?: number; target: number | null }) {
  const slots = target ?? Math.max(bought + planned, 1);
  return (
    <span className={styles.pips} aria-hidden="true">
      {Array.from({ length: Math.min(slots, 8) }, (_, i) =>
        <i key={i} data-state={i < bought ? "bought" : i < bought + planned ? "planned" : "open"} />
      )}
      {slots > 8 && <small>+{slots - 8}</small>}
    </span>
  );
}

function HolidayBudget({ data, href }: { data: RecipientGroupsData; href?: `/events/${number}/budgets` }) {
  const { total, budget_total: target } = data;
  const capacity = Number(target) > 0 ? Number(target) : Math.max(Number(total.spent) + Number(total.planned), 1);
  const tone = (id: string) => tones[(id === "ungrouped" ? 5 : data.groups.findIndex(g => g.id === id)) % tones.length];
  return (
    <section className={styles.holiday} aria-label="Whole-event budget">
      <div className={styles.between}>
        <h2>{data.name} budget</h2>
        <strong>{money(total.spent)}{target != null && ` / ${money(target)}`}</strong>
      </div>
      <div className={styles.bar} aria-hidden="true">
        {data.segments.map(segment => (
          <span key={segment.id} data-tone={tone(segment.id)}
                style={{ width: `${(Number(segment.spent) + Number(segment.planned)) * 100 / capacity}%` }}>
            <i style={{ flexGrow: Number(segment.spent) }} />
            <i data-planned style={{ flexGrow: Number(segment.planned) }} />
          </span>
        ))}
      </div>
      <div className={styles.between}>
        <span>Bought, in hand, wrapped or given</span>
        <strong>{Number(total.planned) > 0 && `+ ${money(total.planned)} planned`}</strong>
      </div>
      {data.segments.length > 0 && (
        <ul className={styles.legend}>
          {data.segments.map(segment => <li key={segment.id} data-tone={tone(segment.id)}>
            <i aria-hidden="true" /> {segment.name} <strong>{money(segment.spent)}</strong>
            {Number(segment.planned) > 0 && ` + ${money(segment.planned)}`}
          </li>)}
        </ul>
      )}
      <div className={styles.between}>
        <span>Surprises for you stay hidden.</span>
        {href && <Link className={styles.budgetLink} href={href}>View budgets →</Link>}
      </div>
    </section>
  );
}

function GiftThumb({ gift }: { gift: ClosetGift }) {
  const label = `${gift.name}${gift.quantity > 1 ? ` × ${gift.quantity}` : ""} · ${giftStates[gift.state]}`;
  return (
    <li className={styles.thumb} title={label} data-state={gift.state}>
      {gift.image_url
        ? <GiftImage src={gift.image_url} alt={label} fill sizes="28px" />
        : <Icon name={gift.state === "idea" ? "lightbulb" : "card_giftcard"} size="sm" aria-label={label} />}
    </li>
  );
}

function PersonName({ person }: { person: GroupPerson }) {
  return (
    <div className={styles.person}>
      <div aria-hidden="true"><StickerAvatar name={person.person_name} photo={person.photo_url ?? undefined} /></div>
      <strong>{person.person_name}</strong>
    </div>
  );
}

function KidRow({ person, index }: { person: GroupPerson; index: number }) {
  const progress = person.is_own ? null : person.progress;
  return (
    <li className={styles.kid} data-tone={tones[[0, 2, 1, 3, 4, 5][index % tones.length]]}
        style={{ "--sticker": `var(--${shades[index % shades.length]})` } as CSSProperties}>
      <div className={styles.between}>
        <PersonName person={person} />
        {progress && person.gifts.length > 0 &&
          <ul className={styles.thumbs} aria-label="Gifts">{person.gifts.map(gift => <GiftThumb gift={gift} key={gift.id} />)}</ul>}
      </div>
      {progress && <div className={styles.kidMeters}>
        <div>
          <div className={styles.metricLine}>
            <strong>{progress.bought}{person.count_target != null ? ` / ${person.count_target}` : " bought"}</strong>
            <Pips bought={progress.bought} planned={progress.planned_count} target={person.count_target} />
          </div>
          <span>{progress.planned_count ? `+${progress.planned_count} planned` : "No plans"}</span>
        </div>
        <div>
          <div className={styles.metricLine}>
            <strong>{money(progress.spent)}{person.money_target != null && ` / ${money(person.money_target)}`}</strong>
            <Bar spent={Number(progress.spent)} planned={Number(progress.planned)} target={person.money_target} />
          </div>
          <span>{progress.planned_count ? `+ ${money(progress.planned)} planned` : "No plans"}</span>
        </div>
      </div>}
    </li>
  );
}

function Fairness({ fairness }: Pick<RecipientGroup, "fairness">) {
  if (!fairness) return null;
  const { count, ahead, behind } = fairness;
  const gap = [
    count > 0 && `${count} bought ${count === 1 ? "gift" : "gifts"}`,
    Number(fairness.money) > 0 && money(fairness.money),
  ].filter(Boolean).join(" and ");
  return <p className={styles.fairness}>{gap ? `${behind} is ${gap} behind ${ahead}.` : "The kids are even on bought gifts and spending."}</p>;
}

function Kids({ group }: { group: RecipientGroup }) {
  const target = [
    group.unit_count_target != null && `${group.unit_count_target} gifts`,
    group.unit_money_target != null && money(group.unit_money_target),
  ].filter(Boolean).join(" / ");
  return (
    <section className={styles.kids} aria-label={group.name}>
      <div className={styles.between}><h2>{group.name}</h2>
        {target && <span>{target} each</span>}
      </div>
      <ul>{group.people.map((person, index) => <KidRow key={person.person_id} person={person} index={index} />)}</ul>
      <Fairness fairness={group.fairness} />
    </section>
  );
}

function SpendMeter({ progress, target }: { progress: GroupProgress; target: string | null }) {
  return <Bar spent={Number(progress.spent)} planned={Number(progress.planned)} target={target} />;
}

function ShortCard({ group, tone }: { group: RecipientGroup; tone: string }) {
  const shape = shapes.find(item => item.id === group.shape)!;
  const { progress, money_target: target } = group;
  return (
    <article className={styles.short} data-tone={tone} aria-label={group.name}>
      <span className={styles.icon} aria-hidden="true"><Icon name={shape.icon} size="md" /></span>
      <div>
        <h2>{group.name}</h2>
        <p>{shape.name}{group.unit_money_target != null && group.shape === "per_person" && ` · ${money(group.unit_money_target)} each`}
          {group.shape === "exchange" && group.count_target != null &&
            ` · ${group.count_target} ${group.count_target === 1 ? "gift" : "gifts"}`}</p>
      </div>
      {progress && <div className={styles.shortMeter}>
        {group.shape === "per_person"
          ? <><strong>{group.covered} of {group.eligible} bought for</strong><Pips bought={group.covered ?? 0} target={group.eligible} /></>
          : <><strong>{money(progress.spent)}{target != null && ` / ${money(target)}${group.shape === "exchange" ? " cap" : ""}`}</strong>
            <SpendMeter progress={progress} target={target} /></>}
      </div>}
    </article>
  );
}

function Envelope({ group, tone }: { group: RecipientGroup; tone: string }) {
  const { progress, money_target: target } = group;
  return (
    <details className={styles.envelope} data-tone={tone}>
      <summary>
        <div className={styles.between}>
          <h2>{group.name}</h2>
          <span className={styles.envelopeCount}>{progress && `${progress.bought} bought`} <i aria-hidden="true">›</i></span>
        </div>
        {progress && <>
          <div className={styles.between}>
            <strong>{money(progress.spent)}{target != null && ` / ${money(target)}${group.shape === "exchange" ? " cap" : ""}`}</strong>
            <span>{progress.planned_count ? `+ ${money(progress.planned)} planned` : "No plans"}</span>
          </div>
          <SpendMeter progress={progress} target={target} />
        </>}
      </summary>
      <ul className={styles.people}>
        {group.people.map(person => <li className={styles.between} key={person.person_id}>
          <PersonName person={person} />
          {!person.is_own && person.progress && <span>{person.progress.bought} bought · {money(person.progress.spent)}
            {person.money_target != null && ` / ${money(person.money_target)}`}</span>}
        </li>)}
        {!group.people.length && <li>No members yet</li>}
      </ul>
    </details>
  );
}

function NewGroup({ data, id }: { data: RecipientGroupsData; id: number }) {
  const [shape, setShape] = useState<GroupShape>("per_person");
  const router = useRouter();
  const create = useGiftingMutation((input: RecipientGroupInput) => giftingApi.createRecipientGroup(id, input));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (data.closed || create.isPending) return;
    const fields = new FormData(event.currentTarget);
    const count = fields.get("count");
    const budget = fields.get("budget");
    try {
      await create.mutateAsync({
        name: String(fields.get("name")).trim(),
        shape,
        count_target: count ? Number(count) : null,
        money_target: budget ? String(budget) : null,
        member_ids: fields.getAll("people").map(Number),
      });
      router.push(`/events/${id}/groups`);
    } catch {
      // The mutation error below keeps the form available for corrections.
    }
  }

  if (data.closed) return <p className={styles.empty}>Reopen the event to add a group.</p>;
  return (
    <form className={styles.form} onSubmit={submit}>
      <label className={styles.field}>Group name<input name="name" required maxLength={100} pattern=".*\S.*" /></label>
      <fieldset>
        <legend>How do you give?</legend>
        {shapes.map(option => <label className={styles.option} key={option.id}>
          <input type="radio" name="shape" value={option.id} checked={shape === option.id} onChange={() => setShape(option.id)} />
          <span><strong>{option.name}</strong><small>{option.detail}</small></span>
        </label>)}
      </fieldset>
      <fieldset>
        <legend>{shape === "per_person" ? "Target per person" : "Group target"}</legend>
        <div className={styles.fields}>
          {shape !== "shared_pot" &&
            <label className={styles.field}>Gift count<input name="count" type="number" min="0" max="2147483647" placeholder="Optional" /></label>}
          <label className={styles.field}>{shape === "exchange" ? "Price cap" : "Budget"}
            <input name="budget" type="number" inputMode="decimal" min="0" max="99999999.99" step="0.01" placeholder="Optional" />
          </label>
        </div>
      </fieldset>
      <fieldset>
        <legend>Who’s in it?</legend>
        <div className={styles.fields}>
          {data.candidates.map(person => <label className={styles.option} key={person.id}>
            <div aria-hidden="true"><StickerAvatar name={person.name} photo={person.photo_url ?? undefined} /></div>
            <span>{person.name}</span>
            <input type="checkbox" name="people" value={person.id} aria-label={person.name} />
          </label>)}
          {!data.candidates.length && <p>Add people before choosing members.</p>}
        </div>
      </fieldset>
      {create.isError && <p role="alert">{create.error.message}</p>}
      <button type="submit" disabled={create.isPending}>{create.isPending ? "Creating group…" : "Create group"}</button>
    </form>
  );
}

export function RecipientGroups({ id, view }: { id: number; view: "groups" | "budgets" | "new" }) {
  const mode = view === "budgets" ? "budgets" : "groups";
  const query = useQuery({
    queryKey: ["gifting", mode, id],
    queryFn: () => giftingApi.recipientGroups(id, mode),
    enabled: Number.isSafeInteger(id) && id > 0,
  });
  if (!Number.isSafeInteger(id) || id <= 0) return <p role="alert">Invalid event.</p>;
  const data = query.data;
  const root = `/events/${id}` as const;
  if (!data) return <QueryState loading={query.isPending} error={query.error} retry={query.refetch} />;

  const kids = data.groups.find(group => group.is_kids);
  const tone = (group: RecipientGroup) => tones[data.groups.indexOf(group) % tones.length];
  const add = !data.closed && <Link className={styles.add} href={`${root}/groups/new`}>+ New group</Link>;
  return (
    <div className={`${shell.page} ${styles.page}`}>
      <header className={shell.heading}>
        <p className={shell.event}><strong>{data.name}</strong><time dateTime={data.date}>{dateLabel(data.date)}</time></p>
        <div className={shell.stripe} aria-hidden="true" />
        <nav className={shell.tabs} aria-label="Event views">
          <Link href={root}>Plan</Link>
          <Link href={`${root}/who`}>Who</Link>
          <Link href={`${root}/closet`}>Closet</Link>
          <Link href={`${root}/groups`} aria-current={view === "groups" ? "page" : undefined}>Groups</Link>
        </nav>
        <h1>{view === "new" ? "New group" : view === "budgets" ? "Budgets" : "Recipient groups"}</h1>
      </header>
      {view === "new" ? <NewGroup data={data} id={id} /> : <>
        <HolidayBudget data={data} href={view === "groups" ? `${root}/budgets` : undefined} />
        {view === "groups"
          ? <div className={styles.stack} data-kids={Boolean(kids)}>
              {kids && <Kids group={kids} />}
              <div className={styles.side}>
                {data.groups.filter(group => !group.is_kids).map(group => <ShortCard group={group} key={group.id} tone={tone(group)} />)}
                {!data.groups.length && <p className={styles.empty}>Add a group to organize event recipients.</p>}
                {add}
              </div>
            </div>
          : <div className={styles.side}>
              {data.groups.map(group => <Envelope group={group} key={group.id} tone={tone(group)} />)}
              {data.ungrouped.length > 0 && <section className={styles.ungrouped} aria-label="Ungrouped recipients">
                <h2>Ungrouped</h2>
                <ul className={styles.people}>{data.ungrouped.map(person => <li key={person.person_id} className={styles.between}>
                  <PersonName person={person} />
                  {!person.is_own && person.progress && <span>{money(person.progress.spent)} spent</span>}
                </li>)}</ul>
              </section>}
              {!data.groups.length && !data.ungrouped.length && <p className={styles.empty}>No event recipients yet.</p>}
              {add}
            </div>}
      </>}
    </div>
  );
}
