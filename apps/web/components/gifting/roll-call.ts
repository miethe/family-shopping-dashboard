import type { RollCallPerson, UnmatchedIdea } from "@/lib/api/gifting";

export function coverage({ bought, ideas, target }: Pick<RollCallPerson, "bought" | "ideas" | "target">) {
  const filled = Math.min(bought, target);
  const remaining = target - filled;
  const chosen = Math.min(remaining, ideas);
  const visibleDots = Math.min(target, 8);
  const dots = Array.from({ length: visibleDots }, (_, index) =>
    index < filled ? "bought" : index < filled + chosen ? "idea" : "needed");
  const label = remaining === 0 ? "Done" : bought || ideas ? `${remaining} to go` : "Nothing yet";
  return { dots, overflow: target - visibleDots, label, remaining };
}

export function distinctIdeas(ideas: UnmatchedIdea[]) {
  const distinct = new Map<string, { idea: UnmatchedIdea; count: number }>();
  for (const idea of ideas) {
    const key = JSON.stringify([idea.name.trim().toLowerCase(), idea.image_url, idea.price]);
    const existing = distinct.get(key);
    if (existing) existing.count += 1;
    else distinct.set(key, { idea, count: 1 });
  }
  return [...distinct.values()];
}
