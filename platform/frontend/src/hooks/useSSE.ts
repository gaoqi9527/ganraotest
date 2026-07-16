import { useEffect, useRef, useState } from 'react';

interface SSEEvent {
  state: string;
  message: string;
  band?: string;
  scenario?: string;
  iteration?: number;
  retry_index?: number;
  progress_pct?: number;
  power_dbm?: number;
  bler?: number;
  level?: number;
  actions?: string[];
  timestamp: number;
}

export function useSSE(runId: string | null) {
  const [events, setEvents] = useState<SSEEvent[]>([]);
  const [latest, setLatest] = useState<SSEEvent | null>(null);
  const sourceRef = useRef<EventSource | null>(null);

  useEffect(() => {
    if (!runId) return;

    const es = new EventSource(`/api/events/run/${runId}`);
    sourceRef.current = es;

    es.addEventListener('progress', (e) => {
      const data: SSEEvent = JSON.parse(e.data);
      setEvents((prev) => [...prev, data]);
      setLatest(data);
    });

    es.onerror = () => {
      es.close();
    };

    return () => {
      es.close();
    };
  }, [runId]);

  return { events, latest };
}
