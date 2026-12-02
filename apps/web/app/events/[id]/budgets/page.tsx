import { RecipientGroups } from "@/components/gifting/RecipientGroups";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <RecipientGroups id={Number(id)} view="budgets" />;
}
