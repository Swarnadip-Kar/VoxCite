export async function embedQuery(text: string): Promise<number[] | null> {
  const apiKey = process.env.GOOGLE_API_KEY?.trim();
  if (!apiKey || !text.trim()) {
    return null;
  }

  const model = (process.env.EMBEDDING_MODEL?.trim() || "gemini-embedding-2").replace(
    /^models\//,
    "",
  );
  const dim = Number.parseInt(process.env.EMBEDDING_DIM || "768", 10) || 768;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5_000);

  try {
    const resp = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models/${model}:embedContent?key=${encodeURIComponent(apiKey)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          model: `models/${model}`,
          content: { parts: [{ text }] },
          taskType: "RETRIEVAL_QUERY",
          outputDimensionality: dim,
        }),
      },
    );

    if (!resp.ok) {
      return null;
    }

    const data = (await resp.json()) as { embedding?: { values?: number[] } };
    const values = data.embedding?.values;
    if (!Array.isArray(values) || values.length !== dim) {
      return null;
    }
    return values;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
