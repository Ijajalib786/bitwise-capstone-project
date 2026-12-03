export async function fetchHealth(signal?: AbortSignal): Promise<{ status: string }> {
  const response = await fetch("/api/health", { signal });
  if (!response.ok) {
    throw new Error(`Health check failed with HTTP ${response.status}`);
  }
  return response.json();
}
