import { apiFetch, authHeaders, readApiError, type ChatResponse } from "./api";

export type Job = {
  id: string; stage: string; draft: string; cancelled: boolean; error: string;
  request: {message: string; session_id?: string; agent?: string};
  result?: ChatResponse;
};

export function pendingJobs(key: string): string[] {
  try {
    const ids = JSON.parse(sessionStorage.getItem(key) || "[]");
    return Array.isArray(ids) ? ids.filter(id => typeof id === "string" && /^[a-f0-9-]{36}$/.test(id)) : [];
  } catch { return []; }
}

export function rememberJob(key: string, id: string, keep: boolean) {
  const ids = pendingJobs(key).filter(x => x !== id);
  if (keep) ids.push(id);
  try { sessionStorage.setItem(key, JSON.stringify(ids)); } catch { /* Private browsing */ }
}

export async function jobRequest(token: string, id = "", body?: Job["request"], stop = false): Promise<Job> {
  const response = await apiFetch("/api/chat/jobs" + (id ? "/" + id : ""), {
    method: stop ? "DELETE" : body ? "POST" : "GET", headers: authHeaders(token),
    body: body ? JSON.stringify(body) : undefined
  });
  if (!response.ok) throw new Error(await readApiError(response, "Unable to retrieve reply."));
  return response.json();
}

export async function* frames(body: ReadableStream<Uint8Array>) {
  const reader = body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    for (;;) {
      const {value, done} = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) if (line.trim()) yield JSON.parse(line) as Job;
    }
    if (buffer.trim()) yield JSON.parse(buffer) as Job;
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export async function monitor(token: string, job: Job, progress: (job: Job) => void) {
  if (!job.cancelled && !job.error && !job.result) {
    progress(job);
    try {
      const res = await apiFetch("/api/chat/jobs/" + job.id + "/events", {headers:authHeaders(token)});
      if (res.ok && res.body && res.headers.get("content-type")?.includes("application/x-ndjson")) {
        for await (const frame of frames(res.body)) {
          job = {...job, ...frame};
          if (job.cancelled || job.result || job.error) break;
          progress(job);
        }
      }
    } catch { /* Recover the same job by ID if a proxy interrupted streaming. */ }
  }
  let retries = 0;
  for (;;) {
    if (job.cancelled) throw new Error("Reply stopped. Your draft is ready to edit.");
    if (job.error) throw new Error(job.error);
    if (job.result) return job.result;
    progress(job);
    await new Promise(resolve => setTimeout(resolve, retries ? 1800 : 550));
    try {
      job = await jobRequest(token, job.id);
      retries = 0;
    } catch (err) {
      if (++retries > 4) throw err;
      job = { ...job, stage: "Reconnecting…" };
    }
  }
}
