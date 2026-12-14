# Hosting the live link

The submission needs a link judges can open and use straight away. KAVACH runs as two processes behind one public
address:
- the **server** (`uvicorn`, port 8080), which signs and sends to Delta;
- the **web app** (`npm run start`, on 127.0.0.1:4173 and never the local network), which serves the built console
  and proxies `/kavach` and `/v2` to the server. It adds the admin token on its side, so the browser never sees it.

Delta accepts API keys only from **whitelisted Indian IP addresses**. The server must therefore run on a machine whose
public IP is on the key: your laptop at home or at the venue, or a cloud VM in India.

## Option A: your laptop and a tunnel (free, quickest)

1. Prepare `.env` once: `uv run python -m kavach.tools.setup_env`, then paste your Delta keys and check with
   `uv run python -m kavach.tools.check_env`.
2. Start the server:
   ```powershell
   uv run uvicorn kavach.server:app --port 8080
   ```
3. In `.env`, allow the tunnel's addresses: `KAVACH_PUBLIC_HOSTS=.trycloudflare.com`. Then start the web app:
   ```powershell
   cd dashboard; npm install; npm run start
   ```
4. Install Cloudflare's tunnel client once (`winget install --id Cloudflare.cloudflared`), then open a tunnel:
   ```powershell
   cloudflared tunnel --url http://127.0.0.1:4173
   ```
   It prints an `https://<random-words>.trycloudflare.com` address: that is the live link.

Keep the laptop plugged in and awake (Windows: Settings, Power, Screen and sleep: Never). The quick tunnel's address
changes every time it starts. For a fixed address, use a named Cloudflare tunnel on a domain you own, or ngrok's
reserved domain (then set `KAVACH_PUBLIC_HOSTS` to that domain).

## Option B: a small cloud VM in India

Use any provider's Mumbai or Hyderabad region (AWS ap-south-1, Google asia-south1, Azure Central India). A 2 vCPU,
4 GB machine is enough.
1. Give it a static public IP and add that IP to your Delta API keys.
2. Install Python 3.12 with uv, and Node 20.19 or newer. Clone the repository and create `.env` as in option A.
3. Run the server and `npm run start` as services (systemd, or tmux for the event).
4. Put a reverse proxy with HTTPS in front of port 4173 (Caddy is one line: `reverse_proxy 127.0.0.1:4173`) and set
   `KAVACH_PUBLIC_HOSTS` to your domain.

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
