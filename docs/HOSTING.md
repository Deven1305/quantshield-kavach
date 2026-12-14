# Hosting the live link

The submission needs a link judges can open and use straight away. KAVACH runs as two processes behind one public
address:
- the **server** (`uvicorn`, port 8080), which signs and sends to Delta;
- the **web app** (`npm run start`, on 127.0.0.1:4173 and never the local network), which serves the built console
  and proxies `/kavach` and `/v2` to the server. It adds the admin token on its side, so the browser never sees it.

Two facts decide where it can run:
- **An Indian IP.** Delta accepts API keys only from whitelisted IP addresses in India. The server must run on a
  machine whose public IP is on both keys. A cloud VM in India has a fixed one; a laptop's home and venue IPs differ
  and can change.
- **A live event stream.** The console streams decisions and alerts with Server-Sent Events, so the public address
  must pass a stream through as it comes. Cloudflare's free quick tunnels (`trycloudflare.com`) buffer such streams
  and the console would stop updating live: do not use them.

## Option A (recommended): a small VM in India

1. Create an Ubuntu VM in an India region with a fixed public IP. Add that IP to both Delta keys.
   - AWS Mumbai (`ap-south-1`) with an Elastic IP: new accounts get $100 of credit for six months, enough for the
     event. AWS asks for a card at sign-up.
   - Azure for Students gives $100 with a student email and no card. Each student subscription may deploy only to
     five regions Microsoft assigns, so check that one of them is in India first: Policy > Assignments > "Allowed
     resource deployment regions".
   - A 2 vCPU, 2 to 4 GB machine is enough. Set a billing alert, and delete the VM after the event.
2. Install Python 3.12 with uv, Node 20.19 or newer, and git. Clone the repository, run `uv sync` and
   `uv run python -m kavach.tools.setup_env`, then paste your Delta keys into `.env`.
3. Run the server and the web app as services (systemd, or two tmux windows for the event):
   ```bash
   uv run uvicorn kavach.server:app --port 8080
   cd dashboard && npm install && npm run start
   ```
4. Give it an HTTPS address, in either of two ways:
   - **Tailscale Funnel** (free, no domain needed):
     ```bash
     curl -fsSL https://tailscale.com/install.sh | sh
     sudo tailscale up
     sudo tailscale funnel --bg 4173
     ```
     It prints `https://<machine>.<tailnet>.ts.net`. The first time, it asks you to allow Funnel on your tailnet.
   - **Caddy** with a domain you own pointed at the VM: one line, `reverse_proxy 127.0.0.1:4173`. Open ports 80
     and 443 only.
5. Put the public host in `.env` as `KAVACH_PUBLIC_HOSTS` (for example `kavach.tail1234.ts.net`), then restart the
   web app. Never open port 8080 or 4173 to the internet.

## Option B (backup): your laptop and Tailscale Funnel

Free, and the address stays the same. But the laptop must stay on, awake and online for the whole judging window, and
Delta must have its current public IP whitelisted.
1. Prepare `.env` once: `uv run python -m kavach.tools.setup_env`, paste your Delta keys, and check with
   `uv run python -m kavach.tools.check_env`.
2. Start the server:
   ```powershell
   uv run uvicorn kavach.server:app --port 8080
   ```
3. Install Tailscale from tailscale.com/download, sign in, and start Funnel:
   ```powershell
   tailscale funnel --bg 4173
   ```
4. In `.env`, set `KAVACH_PUBLIC_HOSTS` to the `<laptop>.<tailnet>.ts.net` name it printed. Then start the web app:
   ```powershell
   cd dashboard; npm install; npm run start
   ```
Keep the laptop plugged in and set it never to sleep (Settings > System > Power).

## Check the link before you share it

- Open it on a phone on mobile data, not on your own Wi-Fi.
- `curl -N https://<your-host>/kavach/events` must print `event: metrics` lines every few seconds. If they arrive in
  bursts or not at all, something on the way buffers the stream.
- "Blocked request. This host is not allowed" means the host is missing from `KAVACH_PUBLIC_HOSTS`.
- `uv run python -m kavach.tools.check_env` on the server must say `ready`.

## Options that do not fit

| Option | Why not |
|---|---|
| Cloudflare quick tunnel | Buffers the live stream; at most 200 requests at a time; a new random address every start; no uptime guarantee |
| Cloudflare named tunnel | Works and is free, but needs a domain on Cloudflare. Fine if you already own one |
| ngrok, free plan | Shows a warning page before a visitor's first view, and allows 1 GB of traffic a month, which an open console can use up |
| Vercel | Functions run per request (at most 5 minutes on the free plan), with no always-on process for the live feed, the gate's state or Delta's WebSocket. A fixed IP for Delta's whitelist costs $100 a month on a paid plan |
| Render, free plan | Sleeps after 15 minutes without visitors (about a minute to wake, with the state lost), and has no region in India, so Delta refuses the key |

## What a public link exposes

Anyone with the link uses the console as its owner. They can:
- send orders through the gate as the demo keys;
- start the sample desk;
- freeze keys.

Resuming a key and approving a close-all still need the 2FA code. So:
- share the link only with the judges;
- run the public instance on **paper or testnet** keys;
- stop the tunnel after judging;
- never put a key that can trade real money on a public instance.

The read-only key for your real account is safe from trading, but anyone with the link can see your balances. Leave
it out of the public instance if that matters to you.
