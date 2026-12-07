import Link from "next/link";
import { differenceInCalendarDays, parseISO } from "date-fns";
import { dateLabel } from "./shared";
import styles from "./occurrence-header.module.css";

export function OccurrenceHeader({ id, name, date, view }: {
  id: number;
  name: string;
  date: string;
  view: "who" | "closet" | "groups";
}) {
  const eventDate = parseISO(date);
  const sleeps = differenceInCalendarDays(eventDate, new Date());
  const label = dateLabel(date);
  const countdown = `${sleeps} ${sleeps === 1 ? "sleep" : "sleeps"} to go`;
  const spokenDate = eventDate.toLocaleDateString("en-US", { month: "long", day: "numeric" });

  return <header className={styles.header}>
    <div className={styles.event}>
      <strong>{name}</strong>
      <time dateTime={date} title={label} aria-label={sleeps > 0 ? `${countdown}, ${spokenDate}` : label} data-upcoming={sleeps > 0}>
        {sleeps > 0 ? countdown : label}
      </time>
    </div>
    <div className={styles.stripe} aria-hidden="true" />
    <div className={styles.navigation}>
      <nav className={styles.tabs} aria-label="Event views">
        {(["who", "closet", "groups"] as const).map(tab =>
          <Link key={tab} href={`/events/${id}/${tab}`} aria-current={tab === view ? "page" : undefined}>
            {tab[0].toUpperCase() + tab.slice(1)}
          </Link>)}
      </nav>
      <Link className={styles.plan} href={`/events/${id}`}>Plan</Link>
    </div>
  </header>;
}
