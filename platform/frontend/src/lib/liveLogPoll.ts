import type { AxiosInstance } from 'axios';

/** 界面最多保留的日志行数（超出丢弃最旧行，内存恒定） */
export const LIVE_LOG_MAX_ROWS = 800;
/** 内存中保留的 event 条数上限 */
export const LIVE_LOG_EVENT_CAP = 400;
/** 矩阵长跑轮询间隔（毫秒） */
export const LIVE_LOG_POLL_MS = 2000;

export type LiveLogPointCache = Map<number, Record<string, unknown>[]>;

export type LiveLogPollCaches = {
  points: LiveLogPointCache;
  events: Record<string, unknown>[];
  maxEventId: number;
};

export function createLiveLogPollCaches(): LiveLogPollCaches {
  return {
    points: new Map(),
    events: [],
    maxEventId: 0,
  };
}

export function resetLiveLogPollCaches(caches: LiveLogPollCaches): void {
  caches.points.clear();
  caches.events = [];
  caches.maxEventId = 0;
}

function maxSeq(points: Record<string, unknown>[]): number {
  if (!points.length) return 0;
  return points.reduce((max, point) => Math.max(max, Number(point.seq) || 0), 0);
}

export async function syncIncrementalSearchLogs(
  api: AxiosInstance,
  tasks: Record<string, unknown>[],
  pointCache: LiveLogPointCache,
): Promise<void> {
  await Promise.all(tasks.map(async (task) => {
    const taskId = Number(task.id);
    const cached = pointCache.get(taskId) || [];
    const sinceSeq = maxSeq(cached);
    const response = await api.get(`/lab/tasks/${taskId}/search-log`, {
      params: { since_seq: sinceSeq },
    });
    const incoming: Record<string, unknown>[] = response.data.points || [];
    if (incoming.length) {
      const merged = cached.concat(incoming);
      pointCache.set(taskId, merged.length > 120 ? merged.slice(-120) : merged);
    } else if (!pointCache.has(taskId)) {
      pointCache.set(taskId, []);
    }
  }));
}

export async function syncIncrementalRunEvents(
  api: AxiosInstance,
  runId: string,
  caches: LiveLogPollCaches,
): Promise<void> {
  const response = await api.get(`/lab/runs/${runId}/events`, {
    params: { since_id: caches.maxEventId, limit: 300 },
  });
  const incoming: Record<string, unknown>[] = response.data.events || [];
  if (!incoming.length) {
    return;
  }
  for (const event of incoming) {
    const eventId = Number(event.id) || 0;
    if (eventId > caches.maxEventId) {
      caches.maxEventId = eventId;
    }
  }
  caches.events = caches.events.concat(incoming).slice(-LIVE_LOG_EVENT_CAP);
}

export function capLiveLogRows<T>(rows: T[], maxRows: number = LIVE_LOG_MAX_ROWS): T[] {
  if (rows.length <= maxRows) {
    return rows;
  }
  return rows.slice(rows.length - maxRows);
}
