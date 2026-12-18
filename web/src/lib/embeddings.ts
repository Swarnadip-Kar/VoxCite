// Embeddings run on Cloudflare Workers AI (free daily neuron allocation);
// Gemini embeddings were retired 18 Dec 2026 after free-tier quota (HTTP 429)
// burned by repeated eval runs. Output is 768-dim, matching vector(768).
const DEFAULT_EMBEDDING_MODEL = "@cf/baai/bge-base-en-v1.5";
// bge pooling must match ingest/agent exactly (cls vs mean spaces differ).
const EMBEDDING_POOLING = "cls";

function resolveEmbeddingModel(): string {
  const envModel = process.env.EMBEDDING_MODEL?.trim() || "";
  return envModel.startsWith("@cf/") ? envModel : DEFAULT_EMBEDDING_MODEL;
}

export async function embedQuery(text: string): Promise<number[] | null> {
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID?.trim();
  const apiToken = process.env.CLOUDFLARE_API_TOKEN?.trim();
  if (!accountId || !apiToken || !text.trim()) {
    return null;
  }

  const model = resolveEmbeddingModel();
  const parsedDim = Number.parseInt(process.env.EMBEDDING_DIM || "768", 10);
  const dim = parsedDim > 0 ? parsedDim : 768;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5_000);

  try {
    const resp = await fetch(
      `https://api.cloudflare.com/client/v4/accounts/${accountId}/ai/run/${model}`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiToken}`,
        },
        signal: controller.signal,
        body: JSON.stringify({ text: [text], pooling: EMBEDDING_POOLING }),
      },
    );

    if (!resp.ok) {
      // Server-side only; never log the API token or query text. Caller
      // falls back to FTS-only search.
      console.warn(
        `[embeddings] Cloudflare embedContent failed HTTP ${resp.status} (model=${model}); falling back to FTS`,
      );
      return null;
    }

    const data = (await resp.json()) as {
      success?: boolean;
      result?: { data?: number[][] };
    };
    if (data.success === false) {
      console.warn(
        `[embeddings] Cloudflare embedContent returned success=false (model=${model}); falling back to FTS`,
      );
      return null;
    }
    const values = data.result?.data?.[0];
    if (!Array.isArray(values) || values.length !== dim) {
      console.warn(
        `[embeddings] Cloudflare embedContent returned malformed embedding (model=${model}); falling back to FTS`,
      );
      return null;
    }
    return values;
  } catch (err) {
    console.warn(
      "[embeddings] Cloudflare embedContent failed, falling back to FTS:",
      err instanceof Error ? err.name : "unknown error",
    );
    return null;
  } finally {
    clearTimeout(timer);
  }
}
