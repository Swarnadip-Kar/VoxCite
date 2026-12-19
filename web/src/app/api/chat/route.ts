import {
  isNotFoundRefusal,
  isRefusalOrClarification,
  NOT_FOUND_REPLY,
  parseCitationMarkers,
  stripCitationMarkersForSpeech,
} from "@/lib/citations";
import {
  ChatMessageInput,
  rewriteQueryForRetrieval,
  sharesEnoughTokens,
  streamGroqAnswer,
  TEXT_CHAT_SYSTEM_PROMPT,
} from "@/lib/llm";
import { checkRateLimit, extractClientIp, hashClientIp } from "@/lib/redis";
import { formatSourcesPromptBlock, retrieveSources } from "@/lib/retrieval";
import { normalizeSttConfusions } from "@/lib/searchSynonyms";

interface ChatRequestBody {
  messages?: Array<{ role?: string; content?: string }>;
  batch?: string;
  slug?: string;
}

function encodeSse(event: string, data: unknown): Uint8Array {
  const encoder = new TextEncoder();
  return encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
}

export async function POST(request: Request) {
  let body: ChatRequestBody = {};
  try {
    body = (await request.json()) as ChatRequestBody;
  } catch {
    return Response.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  const rawMessages = Array.isArray(body.messages) ? body.messages : [];
  const history: ChatMessageInput[] = rawMessages
    .filter(
      (m): m is { role: "user" | "assistant"; content: string } =>
        (m.role === "user" || m.role === "assistant") &&
        typeof m.content === "string" &&
        m.content.trim().length > 0,
    )
    .slice(-6)
    .map((m) => ({ role: m.role, content: m.content.trim() }));

  const lastUser = [...history].reverse().find((m) => m.role === "user");
  if (!lastUser) {
    return Response.json({ error: "A user message is required." }, { status: 400 });
  }

  const clientHash = hashClientIp(extractClientIp(request));
  try {
    const rl = await checkRateLimit("chat", clientHash, 30, 60);
    if (!rl.allowed) {
      return Response.json(
        { error: "Rate limit exceeded. Please wait a minute before sending more questions." },
        { status: 429 },
      );
    }
  } catch {
    // Allow text chat even when Redis is unreachable (§13)
  }

  // Repair words speech/typing reliably gets wrong ("leaf policy", "UGBTEC", "credit score")
  // before searching, and show the LLM the repaired question as well.
  const question = normalizeSttConfusions(lastUser.content);

  let retrieval = await retrieveSources(question, body.batch);
  if (
    retrieval.dbAvailable &&
    retrieval.sources.length === 0 &&
    question.split(/\s+/).length >= 2
  ) {
    const rewritten = await rewriteQueryForRetrieval(question);
    if (
      rewritten &&
      rewritten.toLowerCase() !== question.toLowerCase() &&
      sharesEnoughTokens(question, rewritten)
    ) {
      const retry = await retrieveSources(rewritten, body.batch);
      if (retry.sources.length > 0) {
        retrieval = retry;
      }
    }
  }

  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        if (!retrieval.dbAvailable) {
          controller.enqueue(
            encodeSse("delta", {
              text: "I can't look that up in the documents right now because the database is unavailable.",
            }),
          );
          controller.enqueue(encodeSse("sources", { sources: [] }));
          controller.enqueue(encodeSse("done", {}));
          controller.close();
          return;
        }

        if (retrieval.sources.length === 0) {
          controller.enqueue(encodeSse("delta", { text: NOT_FOUND_REPLY }));
          controller.enqueue(encodeSse("sources", { sources: [] }));
          controller.enqueue(encodeSse("done", {}));
          controller.close();
          return;
        }

        const sourcesBlock = formatSourcesPromptBlock(retrieval.sources);
        const priorTurns = history.slice(0, -1);
        const todayIso = new Date().toISOString().slice(0, 10);
        const messages: ChatMessageInput[] = [
          { role: "system", content: `${TEXT_CHAT_SYSTEM_PROMPT}\nToday's date is ${todayIso}.` },
          ...priorTurns,
          {
            role: "user",
            content: `SOURCES:\n${sourcesBlock}\n\nQUESTION:\n${question}`,
          },
        ];

        let fullText = "";
        try {
          for await (const delta of streamGroqAnswer(messages)) {
            fullText += delta;
            controller.enqueue(encodeSse("delta", { text: delta }));
          }
        } catch {
          // Graceful fallback per §13: show matching passages only when LLM fails
          const fallbackText =
            "The language model is temporarily unavailable, so here are the closest matching passages [S1].";
          controller.enqueue(encodeSse("replace", { text: fallbackText }));
          controller.enqueue(
            encodeSse("sources", {
              sources: retrieval.sources.map(({ id, title, page, url, snippet }) => ({
                id,
                title,
                page,
                url,
                snippet,
              })),
            }),
          );
          controller.enqueue(encodeSse("done", {}));
          controller.close();
          return;
        }

        const parsed = parseCitationMarkers(fullText, retrieval.sources);
        if (isNotFoundRefusal(parsed.cleanedText)) {
          const cleanRefusal = stripCitationMarkersForSpeech(parsed.cleanedText);
          if (cleanRefusal !== fullText.trim()) {
            controller.enqueue(encodeSse("replace", { text: cleanRefusal }));
          }
          controller.enqueue(encodeSse("sources", { sources: [] }));
        } else if (!parsed.hasValidCitation && !isRefusalOrClarification(fullText)) {
          controller.enqueue(encodeSse("replace", { text: NOT_FOUND_REPLY }));
          controller.enqueue(encodeSse("sources", { sources: [] }));
        } else {
          if (parsed.cleanedText !== fullText.trim()) {
            controller.enqueue(encodeSse("replace", { text: parsed.cleanedText }));
          }
          controller.enqueue(encodeSse("sources", { sources: parsed.citedSources }));
        }
        controller.enqueue(encodeSse("done", {}));
        controller.close();
      } catch (err) {
        controller.enqueue(
          encodeSse("error", {
            message: err instanceof Error ? err.message : "Chat error occurred.",
          }),
        );
        controller.close();
      }
    },
  });

  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
    },
  });
}
