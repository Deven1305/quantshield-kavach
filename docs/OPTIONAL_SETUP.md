# Optional add-ons: your real Delta account and Telegram alerts

KAVACH works fully without either of these. Each is built and tested. To switch one on:
1. add its values to `.env`;
2. check with `uv run python -m kavach.tools.check_keys`;
3. restart KAVACH.

To switch one off, empty its lines in `.env` and restart.

## 1. Your real Delta India account, read-only

**What it is.** Delta has two separate sites, each with its own login:
- **demo.delta.exchange** (testnet): KAVACH places its orders here, with test money.
- **www.delta.exchange** (Delta India): the real exchange, with real rupees.

A read-only key lets KAVACH *read* your real account. It can never trade there.

**What it adds:**
- **Portfolio** opens with your real balances, positions, open orders and latest fills, marked read-only.
- **Check an order** gets a **Use my real Delta position** button, to check an order against what you really hold.
- KAVACH also makes signed calls to Delta's production API with your own key.

**Is it needed?** No. The organisers confirmed that real money is not required, and testnet orders with your own key
on live market data meet the rules.

**What it needs:**
- an account on www.delta.exchange with KYC done (PAN and Aadhaar through DigiLocker); Delta allows one account per
  email and per phone number;
- no balance: an empty account just shows as empty.

**Steps:**
1. Log in at www.delta.exchange and go to **AlgoHub → APIs** (or **API Keys** in the account menu).
2. Create a key named `kavach-read`:
   - tick **Read Data only**, never Trading;
   - add this laptop's public IP to its whitelist (the launcher prints it; only Indian IPs can be whitelisted).
3. Enter Delta's email and 2FA codes, then copy the key and the secret. The secret is shown only once.
4. In `.env`, in the project folder:
   ```
   DELTA_READ_API_KEY=<the key>
   DELTA_READ_API_SECRET=<the secret>
   ```
5. Run `uv run python -m kavach.tools.check_keys`. It should say "Your real Delta India account ... ACCEPTED".
6. Restart KAVACH. The launcher shows "Real account: connected, read-only".

**Why it cannot trade.** Three locks:
- Delta's own Read Data permission;
- KAVACH's client for this key refuses anything but a GET;
- the signer refuses every production request except a GET from that read-only client.

Tests prove the last two.

**To switch it off:** empty both lines, restart KAVACH, and delete the key at Delta.

## 2. Telegram alerts

**What it adds.** Every alert in the console also reaches your phone, in Hinglish, English or Hindi (`ALERT_LANG`):
- a bot behaving unusually;
- a bot slowed down, or limited to reducing risk;
- a frozen key;
- the crash close-out, with the day's loss against the owner's cap;
- a close-all waiting for 2FA;
- look-alike keys;
- a Marketplace strategy breaking its mandate.

Each message has three buttons: **Resume (2FA)** (then type your 6-digit code in the chat), **Paused rakho** and
**Report dekho**.

**What it needs.** Any Telegram account; your own is fine. You create a free bot for KAVACH with Telegram's
@BotFather, and it talks only to your chat.

**Steps:**
1. In Telegram, open **@BotFather** and send `/newbot`. Pick a name (such as "KAVACH alerts"), then a username ending
   in `bot`. Copy the token it sends.
2. In `.env`, add `TELEGRAM_BOT_TOKEN=<the token>`.
3. Stop KAVACH if it's running, then run:
   ```powershell
   uv run python -m kavach.tools.telegram_setup
   ```
   Open the link it prints and press **Start**. It saves `TELEGRAM_CHAT_ID` and sends you a test message.
4. Run `uv run python -m kavach.tools.check_keys`. It should say "Telegram alerts ... ACCEPTED".
5. Restart KAVACH. The launcher shows "Alerts: Telegram @your_bot and this console", and the Alerts page shows
   "connected".

**In the demo:**
1. Keep Telegram open next to the console, on web.telegram.org or your phone.
2. On **Bots & keys**, press **Fat-finger size**. The console blocks it, and the alert arrives within a second.
3. Press **Resume (2FA)** and send your code. The key is back to NORMAL.

**Alternatives:**
- **No setup:** every alert already shows in the console.
- **Slack:** also allowed by the organisers, but it would need new code.
- **WhatsApp or SMS:** these need paid business accounts.

**To switch it off:** empty both lines and restart KAVACH. Delete the bot with `/deletebot` in @BotFather.

## Check everything at once

```powershell
uv run python -m kavach.tools.check_keys
```

It checks every Delta key in `.env` and the Telegram bot. For each it prints ACCEPTED, REFUSED with Delta's or
Telegram's own reason and what to do (for example, which IP to whitelist), or "not set". It never prints a secret,
and it's safe to run while KAVACH runs.
