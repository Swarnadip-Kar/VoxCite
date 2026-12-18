import { Suspense } from "react";
import { VoiceRoomClient } from "@/components/VoiceRoomClient";

async function SlugRoomLoader({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  return <VoiceRoomClient slug={slug} />;
}

export default function AgentSlugPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen bg-slate-950 text-slate-300 flex items-center justify-center text-sm">
          Loading voice room...
        </div>
      }
    >
      <SlugRoomLoader params={params} />
    </Suspense>
  );
}
