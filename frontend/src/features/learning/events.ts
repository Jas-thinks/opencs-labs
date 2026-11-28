/**
 * Batched learning events (views, runs, checks) for the progress dashboard.
 *
 * Events are queued in memory and sent every 10 s, when the queue reaches 50,
 * and on page hide (keepalive request so navigation doesn't drop them).
 * Losing a batch is acceptable: events are analytics, not grades.
 */
import { API_BASE, api } from "../../api/client";
import type { LearningEventInput, LearningEventKind } from "../../api/types";

const FLUSH_MS = 10_000;
const MAX_BATCH = 50;
let queue: LearningEventInput[] = [];
let timer: ReturnType<typeof setTimeout> | null = null;
let installed = false;
const seenViews = new Set<string>();

function schedule() {
  if (timer === null) timer = setTimeout(() => void flushEvents(), FLUSH_MS);
}

export async function flushEvents(keepalive = false) {
  if (timer !== null) {
    clearTimeout(timer);
    timer = null;
  }
  if (!queue.length) return;
  const batch = queue.splice(0, 200);
  try {
    if (keepalive) {
      await fetch(`${API_BASE}/learning/events`, {
        method: "POST",
        credentials: "include",
        keepalive: true,
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ events: batch }),
      });
    } else {
      await api.learningEvents(batch);
    }
  } catch {
    /* analytics only */
  }
}

function install() {
  if (installed || typeof window === "undefined") return;
  installed = true;
  window.addEventListener("pagehide", () => void flushEvents(true));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") void flushEvents(true);
  });
}

export function trackLearning(
  lessonSlug: string,
  kind: LearningEventKind,
  stage = "",
  blockId = "",
) {
  if (!lessonSlug) return;
  if (kind === "view") {
    const key = `${lessonSlug}|${stage}`;
    if (seenViews.has(key)) return; // one view per stage per page load
    seenViews.add(key);
  }
  install();
  queue.push({ lesson_slug: lessonSlug, kind, stage, block_id: blockId.slice(0, 120), at: new Date().toISOString() });
  if (queue.length >= MAX_BATCH) void flushEvents();
  else schedule();
}

/** Test hook. */
export function _pendingEvents() {
  return queue;
}
