import { StickerAvatar } from "@/components/ui/sticker-avatar";

export function RecipientAvatar({ person }: {
  person: { person_name: string; photo_url: string | null };
}) {
  return <StickerAvatar name={person.person_name} photo={person.photo_url ?? undefined} />;
}
