// Calls to the KAVACH server go through the dev server's proxy, which adds the admin token on the server side.
export type BusEvent = { seq: number; topic: string; ts: number; data: Record<string, any> };

export const TOPICS = [
  "decision", "state", "watch", "ladder", "action", "alert", "approval", "herd", "mandate", "scenario", "metrics",
] as const;

export async function getJSON<T>(path: string): Promise<T> {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return (await response.json()) as T;
}

export async function postJSON(path: string, body: unknown): Promise<{ status: number; data: any }> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  let data: any = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  return { status: response.status, data };
}

const STALL_MS = 6000; // the server publishes state and metrics every second: six silent seconds is a dead stream
const RETRY_MS = 2000;

/** Follow the server's event stream. The browser reconnects by itself after a dropped connection and sends
 * Last-Event-ID (``epoch:seq``), so the server resumes where it stopped. Two cases it does not cover are handled here:
 * a stream that stalls without an error (a proxy keeps the page's connection open after the server behind it died),
 * and a reconnect the server refused (the browser then gives up). Both reopen the stream from the last id seen.
 * ``onOpen`` runs on every (re)connection. Returns a function that closes the stream. */
export function subscribe(onEvent: (event: BusEvent) => void, onOpen: (open: boolean) => void): () => void {
  let source: EventSource | null = null;
  let lastId = "";
  let lastMessage = Date.now();
  let retry: number | undefined;
  let closed = false;
  const open = () => {
    window.clearTimeout(retry);
    if (closed) return;
    const stream = new EventSource(lastId ? `/kavach/events?last_event_id=${encodeURIComponent(lastId)}` : "/kavach/events");
    stream.onopen = () => {
      lastMessage = Date.now();
      onOpen(true);
    };
    stream.onerror = () => {
      onOpen(false);
      if (stream.readyState === EventSource.CLOSED) retry = window.setTimeout(open, RETRY_MS); // refused: try again
    };
    for (const topic of TOPICS) {
      stream.addEventListener(topic, (message) => {
        lastMessage = Date.now();
        const frame = message as MessageEvent;
        try {
          lastId = frame.lastEventId || lastId;
          onEvent(JSON.parse(frame.data) as BusEvent);
        } catch {
          /* a malformed frame is skipped */
        }
      });
    }
    source = stream;
  };
  open();
  const watchdog = window.setInterval(() => {
    if (Date.now() - lastMessage < STALL_MS) return;
    source?.close();
    onOpen(false);
    lastMessage = Date.now();
    open();
  }, 1000);
  return () => {
    closed = true;
    window.clearInterval(watchdog);
    window.clearTimeout(retry);
    source?.close();
  };
}

/** Events of a scenario run (and its alerts): a (re)connected dashboard already has them from /kavach/scenarios/last. */
export function isScenarioEvent(event: BusEvent): boolean {
  return Boolean(event.data?.scenario) && (event.topic === "scenario" || event.topic === "alert");
}

const IST_OFFSET = 5.5 * 3600 * 1000;

export function ist(ts: number, seconds = false): string {
  const d = new Date(ts * 1000 + IST_OFFSET);
  const pad = (n: number) => String(n).padStart(2, "0");
  const base = `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
  return seconds ? `${base}:${pad(d.getUTCSeconds())}` : base;
}

/** Indian digit grouping: 2,55,000. */
export function inr(value: number): string {
  const sign = value < 0 ? "-" : "";
  const digits = String(Math.round(Math.abs(value)));
  if (digits.length <= 3) return sign + digits;
  let head = digits.slice(0, -3);
  const tail = digits.slice(-3);
  const groups: string[] = [];
  while (head.length > 2) {
    groups.unshift(head.slice(-2));
    head = head.slice(0, -2);
  }
  if (head) groups.unshift(head);
  return `${sign}${[...groups, tail].join(",")}`;
}

/** Microseconds as milliseconds with two decimals. */
export function ms(us: number | null | undefined): string {
  return us === undefined || us === null ? "–" : (us / 1000).toFixed(2);
}
