import { PresentCloset } from "@/components/gifting/PresentCloset";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PresentCloset id={Number(id)} />;
}
