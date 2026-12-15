# Hosting the live link

The submission needs a link judges can open and use straight away. We serve it **from the team laptop, for free**:
- the laptop runs everything, the KAVACH server (127.0.0.1:8080) and the web app (127.0.0.1:4173);
- a tunnel is the public door. It gives the laptop an `https://` address and passes visitors' requests in, so no port
  is opened on the laptop or the router.

Delta accepts API keys only from whitelisted IP addresses in India, so the laptop's public IP must be on both keys.
The launcher prints it.

## One-time setup

1. **Keys.** Run `uv run python -m kavach.tools.setup_env`, paste your Delta keys into `.env`, then check with
   `uv run python -m kavach.tools.check_env`.
2. **A tunnel tool.** Install one of the two:
   - **Tailscale Funnel** (recommended): the address never changes. Install it from tailscale.com/download and sign
     in once with a Google, Microsoft or GitHub account. The first time the launcher opens Funnel, it shows a link to
     allow Funnel on your account.
   - **Cloudflare quick tunnel**: no account at all.
     ```powershell
     winget install --id Cloudflare.cloudflared
     ```
     Its address is random and changes every time the tunnel restarts, so a submitted link can go dead.
3. **The laptop, for a long run:**
   - keep it plugged in;
   - set Settings > System > Power > sleep when plugged in to **Never**. The launcher also keeps Windows awake while
     it runs;
   - keep the lid open, or set "When I close the lid" to **Do nothing** (Control Panel > Power Options);
   - pause Windows Update for a week (Settings > Windows Update), so it doesn't restart during judging.

## Every time: one command

```powershell
uv run python -m kavach.tools.serve
```

The launcher:
- checks `.env` and builds the web app;
- starts the server and the web app, then opens the tunnel (Tailscale if installed, else Cloudflare);
- prints the **public link**, the venue, whether your Delta account is connected, and the public IP to whitelist;
- keeps the laptop awake;
- restarts any part that stops. If the Cloudflare tunnel restarts, it prints the new link.

Leave the window open; Ctrl+C stops everything. To choose the tunnel yourself, use `--tunnel tailscale`,
`--tunnel cloudflare` or `--tunnel none` (this laptop only). Logs are in `data/logs/`.

## The two tunnels compared

| | Tailscale Funnel | Cloudflare quick tunnel |
|---|---|---|
| Account | A free Tailscale account | None |
| Address | Fixed: `https://<laptop>.<tailnet>.ts.net` | Random, and new on every restart |
| Live updates | Streamed | Fetched about once a second. Cloudflare holds streams back, so the console switches to fetching by itself |
| Limits | Bandwidth limits Tailscale doesn't publish; non-commercial use | At most 200 requests at a time; no uptime guarantee; meant for testing |
| Use it for | The link you submit | A quick share or a backup |

## What can go wrong on a laptop, and what to do

| Problem | What happens | What to do |
|---|---|---|
| Your home IP changes (routers and ISPs do this) | Delta refuses the keys; prices and the console still work | Add the new IP on both Delta keys. The launcher prints it at start |
| Power cut | The laptop runs on battery, but the router goes down and the link with it | Nothing to fix: start the launcher again once the internet is back |
| Windows restarts for an update | Everything stops | Pause updates for the event, and start the launcher again after any restart |
| The laptop sleeps or the lid closes | The link stops answering | Use the power settings above |
| Cloudflare hands out an address that does not work | The quick tunnel registers, but its name never appears and Cloudflare answers HTTP 530. On 16 Dec 2026 three tunnels in a row failed like this while Cloudflare's Mumbai data centre was under maintenance | The launcher tries the link from the internet and says so. Use Tailscale Funnel for the submitted link |

## If the laptop cannot stay on: a small VM in India

The same launcher runs on an Ubuntu VM in an India region, with a fixed public IP on both Delta keys:
- AWS Mumbai with an Elastic IP: new accounts get $100 of credit for six months, and AWS asks for a card;
- Azure for Students: $100 with a student email and no card, but a student subscription may deploy only to a few
  regions Microsoft picks, so check one of them is in India first.

On the VM, install Python 3.12 with uv, Node 20.19 or newer, git and Tailscale. Then run the same one-time setup and
`uv run python -m kavach.tools.serve` (in tmux, so it outlives your SSH session). A 2 vCPU, 2 to 4 GB machine is
enough. Delete it after the event.

## Check the link before you share it

- Open it on a phone on mobile data, not on your own Wi-Fi.
- On the Overview page, the sidebar must not say "Reconnecting to the server" for more than about 15 seconds.
- "Blocked request. This host is not allowed" means you started the web app yourself without `KAVACH_PUBLIC_HOSTS`.
  Use the launcher, which sets it.
- `uv run python -m kavach.tools.check_env` must say `ready`.

## Options that do not fit

| Option | Why not |
|---|---|
| ngrok, free plan | Shows a warning page before a visitor's first view, and allows 1 GB of traffic a month, which an open console can use up |
| Vercel | Functions run per request (at most 5 minutes on the free plan), with no always-on process for the live feed, the gate's state or Delta's WebSocket. A fixed IP for Delta's whitelist costs $100 a month on a paid plan |
| Render, free plan | Sleeps after 15 minutes without visitors (about a minute to wake, with the state lost), and has no region in India, so Delta refuses the key |
| Cloudflare named tunnel | Works and is free, but needs a domain on Cloudflare. Fine if you already own one |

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
