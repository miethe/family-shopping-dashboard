import { WhoNeedsGifts } from "@/components/gifting/WhoNeedsGifts";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <WhoNeedsGifts id={Number(id)} />;
}
