// Calls to the KAVACH server go through the dev server's proxy, which adds the admin token on the server side.
export type BusEvent = { seq: number; topic: string; ts: number; data: Record<string, any> };

export const TOPICS = [
  "decision", "state", "watch", "ladder", "action", "alert", "approval", "herd", "mandate", "scenario", "metrics",
  "market",
] as const;

// Owner mode on a public link: the team's PIN, kept for this tab only and sent with every call. The server checks it
// for owner actions (a key's mode, lanes, approvals, Reset demo); everything else ignores it.
const OWNER_PIN_KEY = "kavach-owner-pin";

export function ownerPin(): string | null {
  try {
    return window.sessionStorage.getItem(OWNER_PIN_KEY);
  } catch {
    return null;
  }
}

export function setOwnerPin(pin: string | null): void {
  try {
    if (pin) window.sessionStorage.setItem(OWNER_PIN_KEY, pin);
    else window.sessionStorage.removeItem(OWNER_PIN_KEY);
  } catch {
    // storage blocked: Owner mode simply stays off
  }
}

function withOwner(headers: Record<string, string> = {}): Record<string, string> {
  const pin = ownerPin();
  return pin ? { ...headers, "kavach-owner-pin": pin } : headers;
}

export async function getJSON<T>(path: string): Promise<T> {
  const response = await fetch(path, { headers: withOwner() });
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return (await response.json()) as T;
}

export async function postJSON(path: string, body: unknown): Promise<{ status: number; data: any }> {
  const response = await fetch(path, {
    method: "POST",
    headers: withOwner({ "content-type": "application/json" }),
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
const SILENT_OPENS_BEFORE_POLLING = 2; // a stream that opened twice without a word while the server answers is held back
const POLL_WAIT_S = 20; // the server holds a poll open this long at most when there is nothing new
const POLL_GAP_MS = 500; // events come every second: fetch them in small batches rather than one request each

const sleep = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));

async function serverAnswers(): Promise<boolean> {
  try {
    const response = await fetch("/kavach/health", { cache: "no-store", signal: AbortSignal.timeout(4000) });
    return response.ok;
  } catch {
    return false;
  }
}

/** Follow the server's event stream. The browser reconnects by itself after a dropped connection and sends
 * Last-Event-ID (``epoch:seq``), so the server resumes where it stopped. Three cases it does not cover are handled here:
 * a stream that stalls without an error (a proxy keeps the page's connection open after the server behind it died),
 * a reconnect the server refused (the browser then gives up), both reopened from the last id seen, and a stream that
 * never arrives although the server answers (a tunnel that buffers Server-Sent Events, such as Cloudflare's quick
 * tunnels). In that last case the page polls /kavach/events/poll for the same events instead.
 * ``onOpen`` runs on every (re)connection. Returns a function that closes the stream. */
export function subscribe(onEvent: (event: BusEvent) => void, onOpen: (open: boolean) => void): () => void {
  let source: EventSource | null = null;
  let lastId = "";
  let lastMessage = Date.now();
  let retry: number | undefined;
  let closed = false;
  let heard = false; // has the current stream delivered anything?
  let silentOpens = 0;
  const open = () => {
    window.clearTimeout(retry);
    if (closed) return;
    heard = false;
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
        heard = true;
        silentOpens = 0;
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
  const poll = async () => {
    let up = false;
    while (!closed) {
      try {
        const query = new URLSearchParams({ wait: String(POLL_WAIT_S) });
        if (lastId) query.set("after", lastId);
        const response = await fetch(`/kavach/events/poll?${query}`, { cache: "no-store" });
        if (!response.ok) throw new Error(String(response.status));
        const body = (await response.json()) as { events: (BusEvent & { id?: string })[] };
        if (closed) return;
        if (!up) {
          up = true;
          onOpen(true);
        }
        for (const event of body.events) {
          lastId = event.id || lastId;
          onEvent(event);
        }
        if (body.events.length) await sleep(POLL_GAP_MS);
      } catch {
        if (up) {
          up = false;
          onOpen(false);
        }
        await sleep(RETRY_MS);
      }
    }
  };
  const startPolling = () => {
    window.clearInterval(watchdog);
    window.clearTimeout(retry);
    source?.close();
    source = null;
    if (!closed) void poll();
  };
  open();
  const watchdog = window.setInterval(() => {
    if (Date.now() - lastMessage < STALL_MS) return;
    if (!heard) silentOpens += 1;
    source?.close();
    onOpen(false);
    lastMessage = Date.now();
    if (silentOpens < SILENT_OPENS_BEFORE_POLLING) {
      open();
      return;
    }
    void serverAnswers().then((answers) => (answers ? startPolling() : open())); // down, not held back: keep trying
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

/** A price with the decimals that matter: 46,911.5 · 1,457.13 · 57.323 · 0.000012. */
export function price(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  const abs = Math.abs(value);
  const digits = abs >= 1000 ? 1 : abs >= 100 ? 2 : abs >= 1 ? 3 : abs >= 0.01 ? 4 : 6;
  return value.toLocaleString("en-US", { minimumFractionDigits: Math.min(digits, 2), maximumFractionDigits: digits });
}

/** US dollars: $10,012.40 (or $478.9M with compact). */
export function usd(value: number | null | undefined, { compact = false, sign = false } = {}): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  const text = Math.abs(value).toLocaleString("en-US", {
    notation: compact ? "compact" : "standard",
    minimumFractionDigits: compact ? 0 : 2,
    maximumFractionDigits: compact ? 1 : 2,
  });
  const prefix = value < 0 ? "-" : sign && value > 0 ? "+" : "";
  return `${prefix}$${text}`;
}

/** A percentage Delta already sends in percent: -1.52%. */
export function pct(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return `${value > 0 ? "+" : ""}${value.toFixed(digits)}%`;
}

/** Rupees with Indian grouping and a sign when asked: ₹8,51,020 or -₹16,478. */
export function rupees(value: number | null | undefined, sign = false): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  const prefix = value < 0 ? "-" : sign && value > 0 ? "+" : "";
  return `${prefix}₹${inr(Math.abs(value))}`;
}

/** "4 s ago", "3 min ago". */
export function ago(ts: number | null | undefined, now = Date.now() / 1000): string {
  if (!ts) return "–";
  const s = Math.max(0, Math.round(now - ts));
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return `${Math.round(s / 3600)} h ago`;
}
