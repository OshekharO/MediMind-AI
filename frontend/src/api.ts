import type { ChatResponse, HealthResponse } from "./types";

// Browser-safe configuration only: VITE_ variables are public by design.
// The service role key and database URL must never be added here.
const API_BASE =
  ((import.meta.env.VITE_API_BASE_URL as string | undefined) ??
    "http://127.0.0.1:8000").replace(/\/+$/, "");

async function fetchWithTimeout(
  path: string,
  init: RequestInit,
  timeoutMs: number,
): Promise<Response> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(`${API_BASE}${path}`, { ...init, signal: controller.signal });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new Error("The request timed out. Please check the backend and try again.");
    }
    throw new Error(
      "Cannot reach the MediMind AI backend. Start it on http://127.0.0.1:8000 and try again.",
    );
  } finally {
    window.clearTimeout(timer);
  }
}

export async function sendChatMessage(
  message: string,
  sessionId: string | null,
): Promise<ChatResponse> {
  const response = await fetchWithTimeout(
    "/api/chat",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, session_id: sessionId }),
    },
    15000,
  );

  if (!response.ok) {
    throw new Error(
      response.status === 422
        ? "Your message was empty or too long. Please shorten it and try again."
        : `The server returned an error (${response.status}). Please try again.`,
    );
  }
  return (await response.json()) as ChatResponse;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const response = await fetchWithTimeout("/health", { method: "GET" }, 5000);
  if (!response.ok) {
    throw new Error(`Health check failed (${response.status})`);
  }
  return (await response.json()) as HealthResponse;
}
