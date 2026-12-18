import { Suspense, ViewTransition } from "react";
import { Loader2 } from "lucide-react";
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
        <div className="min-h-screen bg-[#FBFBFD] text-slate-600 flex flex-col items-center justify-center gap-3 text-sm">
          <Loader2 className="w-8 h-8 text-indigo-600 animate-spin" />
          Loading voice room...
        </div>
      }
    >
      <ViewTransition
        enter={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
        exit={{ "nav-forward": "nav-forward", "nav-back": "nav-back", default: "none" }}
        default="none"
      >
        <SlugRoomLoader params={params} />
      </ViewTransition>
    </Suspense>
  );
}
