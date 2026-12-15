import { BulkImport } from "@/components/gifting/BulkImport";

export default async function Page({ searchParams }: { searchParams: Promise<{ event?: string }> }) {
  const { event } = await searchParams;
  const id = Number(event);
  return <BulkImport initialEvent={Number.isSafeInteger(id) && id > 0 ? id : undefined} />;
}
