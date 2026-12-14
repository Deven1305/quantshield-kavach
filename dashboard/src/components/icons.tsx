// Line icons (24px grid, drawn with the current text colour).
import type { ReactNode } from "react";

const PATHS: Record<string, ReactNode> = {
  home: (
    <>
      <path d="M3.5 11l8.5-7 8.5 7" />
      <path d="M5.5 9.5V20h13V9.5" />
    </>
  ),
  wallet: (
    <>
      <rect x="3" y="6" width="18" height="13" rx="2.5" />
      <path d="M16 12.5h2.5M3 9.5h15.5a2.5 2.5 0 0 0 0-5H6" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  arrowRight: <path d="M5 12h13M13 6l6 6-6 6" />,
  trendUp: (
    <>
      <path d="M3.5 17l6-6 4 4 7-7.5" />
      <path d="M15 7.5h5.5V13" />
    </>
  ),
  power: (
    <>
      <path d="M12 3v8.5" />
      <path d="M6.6 6.8a7.5 7.5 0 1 0 10.8 0" />
    </>
  ),
  book: (
    <>
      <path d="M4.5 5.5A2.5 2.5 0 0 1 7 3h12.5v15H7a2.5 2.5 0 0 0-2.5 2.5z" />
      <path d="M4.5 20.5V5.5M19.5 18v3H7" />
    </>
  ),
  terminal: (
    <>
      <rect x="3" y="4.5" width="18" height="15" rx="2.5" />
      <path d="M7 9.5l3 2.5-3 2.5M12.5 15h4.5" />
    </>
  ),
  globe: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M3 12h18M12 3c2.6 2.6 3.8 5.6 3.8 9S14.6 18.4 12 21c-2.6-2.6-3.8-5.6-3.8-9S9.4 5.6 12 3z" />
    </>
  ),
  sliders: (
    <>
      <path d="M5 6.5h8M17 6.5h2M5 12h2M11 12h8M5 17.5h10M19 17.5h0" />
      <circle cx="15" cy="6.5" r="2" />
      <circle cx="9" cy="12" r="2" />
      <circle cx="17" cy="17.5" r="2" />
    </>
  ),
  zap: <path d="M13 2.5L4.5 13.5H11l-1 8 8.5-11H12l1-8z" />,
  candles: (
    <>
      <path d="M7 3.5v17M17 3.5v17" />
      <rect x="4.5" y="7" width="5" height="8" rx="1" />
      <rect x="14.5" y="9" width="5" height="6" rx="1" />
    </>
  ),
  shield: <path d="M12 2.5l7.5 3v5.8c0 4.7-3.2 8.9-7.5 10.4-4.3-1.5-7.5-5.7-7.5-10.4V5.5l7.5-3z" />,
  shieldCheck: (
    <>
      <path d="M12 2.5l7.5 3v5.8c0 4.7-3.2 8.9-7.5 10.4-4.3-1.5-7.5-5.7-7.5-10.4V5.5l7.5-3z" />
      <path d="M8.6 12.2l2.4 2.4 4.6-4.8" />
    </>
  ),
  play: <path d="M7 4.5v15l12-7.5-12-7.5z" />,
  stop: <rect x="6" y="6" width="12" height="12" rx="1.5" />,
  reset: (
    <>
      <path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1" />
      <path d="M3.5 4v4.5H8" />
    </>
  ),
  gauge: (
    <>
      <path d="M4.5 16.5a8 8 0 1 1 15 0" />
      <path d="M12 13l3.5-4" />
      <circle cx="12" cy="13.5" r="1.2" />
    </>
  ),
  timer: (
    <>
      <circle cx="12" cy="13" r="7.5" />
      <path d="M12 9v4l2.5 1.5M9.5 2.5h5" />
    </>
  ),
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  checkCircle: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M8 12.3l2.7 2.7 5.3-5.5" />
    </>
  ),
  ban: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M5.7 5.7l12.6 12.6" />
    </>
  ),
  x: <path d="M6 6l12 12M18 6L6 18" />,
  lock: (
    <>
      <rect x="5" y="10.5" width="14" height="10" rx="2" />
      <path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" />
    </>
  ),
  hourglass: <path d="M7 3h10M7 21h10M8 3v3.5l4 5 4-5V3M8 21v-3.5l4-5 4 5V21" />,
  pulse: <path d="M3 12h4l2.5-6 5 12 2.5-6h4" />,
  database: (
    <>
      <ellipse cx="12" cy="6" rx="7.5" ry="3" />
      <path d="M4.5 6v12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3V6M4.5 12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3" />
    </>
  ),
  bolt: <path d="M13 2.5L4.5 13.5H12l-1 8 8.5-11H12l1-8z" />,
  bot: (
    <>
      <rect x="4.5" y="8" width="15" height="11" rx="3" />
      <path d="M12 4.5V8M9 13h.01M15 13h.01M9.5 16.5h5" />
    </>
  ),
  user: (
    <>
      <circle cx="12" cy="8" r="3.8" />
      <path d="M4.5 20.5c1.2-3.7 4-5.5 7.5-5.5s6.3 1.8 7.5 5.5" />
    </>
  ),
  users: (
    <>
      <circle cx="9" cy="8.5" r="3.3" />
      <path d="M3 19.5c.9-3.1 3.2-4.6 6-4.6s5.1 1.5 6 4.6M15.5 5.6a3.3 3.3 0 0 1 0 6M17.5 15.3c1.6.6 2.8 2 3.5 4.2" />
    </>
  ),
  bell: (
    <>
      <path d="M6 9.5a6 6 0 1 1 12 0c0 6 2.5 8 2.5 8h-17S6 15.5 6 9.5z" />
      <path d="M10 20.5a2.2 2.2 0 0 0 4 0" />
    </>
  ),
  copy: (
    <>
      <rect x="8.5" y="8.5" width="11" height="11" rx="2" />
      <path d="M15.5 8.5V6a1.5 1.5 0 0 0-1.5-1.5H6A1.5 1.5 0 0 0 4.5 6v8A1.5 1.5 0 0 0 6 15.5h2.5" />
    </>
  ),
  alert: (
    <>
      <path d="M12 3.5l9.5 16.5h-19L12 3.5z" />
      <path d="M12 10v4.5M12 17.2h.01" />
    </>
  ),
  trendDown: (
    <>
      <path d="M3 7l6.5 6.5 4-4L21 17" />
      <path d="M15 17h6v-6" />
    </>
  ),
  layers: (
    <>
      <path d="M12 3.5l9 4.5-9 4.5-9-4.5 9-4.5z" />
      <path d="M3 12.5l9 4.5 9-4.5M3 16.5l9 4.5 9-4.5" />
    </>
  ),
  ladder: <path d="M7 3v18M17 3v18M7 7h10M7 11h10M7 15h10M7 19h10" />,
  news: (
    <>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
      <path d="M7 8.5h10M7 12h10M7 15.5h6" />
    </>
  ),
  key: (
    <>
      <circle cx="8" cy="15" r="4" />
      <path d="M11 12l8.5-8.5M16 7l2.5 2.5" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
  activity: <path d="M3 12h3.5l2-5 3.5 11 3-8 1.5 2H21" />,
  wifiOff: <path d="M3 3l18 18M8.5 16.5a5 5 0 0 1 7 0M5 13a10 10 0 0 1 5-2.7M12.5 10.2A10 10 0 0 1 19 13M2 9.5a15 15 0 0 1 5.4-3.2M12 5.5a15 15 0 0 1 10 4" />,
  chevron: <path d="M9 6l6 6-6 6" />,
};

export function Icon({ name, size = 18, className }: { name: keyof typeof PATHS | string; size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.9}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      {PATHS[name] ?? PATHS.shield}
    </svg>
  );
}
