"use client";

import Link from "next/link";
import type { Gift } from "@/types";
import { dateLabel, styles } from "@/components/gifting/shared";

type StatusHolidays = Gift["status_holidays"];

export function statusManagedInHoliday(holidays: StatusHolidays) {
  return Boolean(holidays && (holidays.length > 1 || holidays[0]?.closed));
}

export function GiftStatusHolidays({ holidays }: { holidays: NonNullable<StatusHolidays> }) {
  return (
    <div className="space-y-1 text-sm" onClick={(event) => event.stopPropagation()}>
      <p>{holidays.length > 1 ? "Set this in each holiday" : "Reopen the holiday to change its gift status"}</p>
      <ul className="flex flex-wrap gap-x-3">
        {holidays.map((holiday) => {
          const recurring = holidays.some((other) => other.id !== holiday.id && other.name === holiday.name);
          return (
            <li key={holiday.id}>
              <Link href={`/events/${holiday.id}`} className={styles.textLink}>
                {holiday.name}{recurring && ` · ${dateLabel(holiday.date)}`}
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
