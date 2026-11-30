# Going live on WhatsApp (Meta Cloud API, free test number)

OpenCounter's two lines (Order line for retailers, Owner line for the shop) also run over real WhatsApp through Meta's official WhatsApp Cloud API. One WhatsApp number serves both lines: the sender's phone number decides which line a message belongs to. The web dashboard keeps working as before and shows every WhatsApp message and reply live.

Nothing here costs money for the demo. You need a Meta developer account (free) and about 20 minutes.

## What the demo looks like

1. Your phone is mapped to Gupta Kirana Store. You send the test number a voice note: "Bhaiya, Maggi teen packet bhej do".
2. The dashboard's Order line chat shows the voice note and its transcript within a second or two.
3. Your phone gets the reply: a Hindi voice note, then a text bubble with up to 3 tap buttons ("Maggi 12 wala family", "Maggi single 15 wala", "Maggi chaar wala"). The same reply appears on the dashboard.
4. You tap a button. The read-back arrives with "Haan, sahi hai", "Badlo", "Cancel". You tap "Haan, sahi hai": the bill is made, the Tally voucher appears on the dashboard, and you get "Bill ban gaya".
5. Your teammate's phone is mapped as the owner. They send a photo of a supplier bill: the bill is read, the purchase appears on the dashboard, and they get the read-back with "Haan, chadha do". When a sale takes an item below its reorder point, the owner's phone gets the low-stock alert (see the 24 hour rule below).

When more than 3 choices are offered, WhatsApp shows a "Chuniye" list instead of buttons. Long button names are shortened at a word boundary (WhatsApp allows 20 characters on a button, 24 on a list row).

## Steps

### 1. Create the Meta app (Krish does this himself)
1. Go to developers.facebook.com and log in with your personal Facebook account. Accept the developer terms if asked.
2. My Apps, then Create App. Pick the use case for WhatsApp ("Connect with customers through WhatsApp"; on older screens choose "Other", then app type "Business").
3. Give it a name (for example "OpenCounter Demo") and your email. If asked for a business portfolio, create a new one with your own name.
4. In the app dashboard, add the **WhatsApp** product (Set up). Meta creates a test WhatsApp Business Account and a **test phone number** for you.

### 2. Note the ids
1. Open WhatsApp, then API Setup.
2. Copy the **Phone number ID** of the test number (a long number, not the phone number itself). This is `OC_WA_PHONE_ID`.
3. Copy the **Temporary access token**. This is `OC_WA_TOKEN`. It expires after 24 hours (see step 4 for one that does not).
4. Open App settings, then Basic, and click Show next to **App secret**. This is `OC_WA_APP_SECRET`. It lets OpenCounter reject webhook calls that did not come from Meta.

### 3. Add the recipient phones (up to 5)
1. In API Setup, under "To", click Manage phone number list and add your phone and your teammate's phone.
2. Each number gets a code on WhatsApp; enter it to verify.
3. The test number can only message these verified numbers (error 131030 otherwise).

### 4. Token: temporary or permanent
- **Temporary token** (from API Setup): fine for a same-day demo. It dies after 24 hours; paste a new one and restart.
- **System user token** (does not expire): go to business.facebook.com, Settings, Users, System users. Add a system user (Admin), then Assign assets: give it your app (full control) and your WhatsApp account. Click Generate new token, pick your app, expiry "Never", and tick `whatsapp_business_messaging` and `whatsapp_business_management`. Copy it once; Meta will not show it again.

Treat either token like a password. Put it in a `.env` file (already gitignored), never in code, a commit, a screenshot or a chat.

### 5. Start OpenCounter and a tunnel
Meta must reach your laptop over HTTPS. A Cloudflare quick tunnel does this with no account.
1. Install cloudflared once: `brew install cloudflared`.
2. Create `.env` in the repo root (step 7 lists the values) and start the app: `docker compose up --build` (or `scripts/dev.sh` with the variables exported).
3. In a second terminal: `cloudflared tunnel --url http://localhost:8080`
4. It prints a URL like `https://some-random-words.trycloudflare.com`. Keep this terminal open. The URL changes every time you restart the tunnel; if it changes, repeat step 6.

The tunnel makes the whole app reachable at that URL, dashboard included. The URL is random and hard to guess, but do not post it anywhere, and stop the tunnel after the demo.

### 6. Set the webhook
1. In the Meta app: WhatsApp, then Configuration, then Webhook, Edit.
2. Callback URL: `https://some-random-words.trycloudflare.com/webhook/whatsapp`
3. Verify token: any string you choose, the same as `OC_WA_VERIFY_TOKEN` in `.env`.
4. Click Verify and save. Meta calls the URL once; OpenCounter answers only if the verify token matches.
5. Under Webhook fields, click Manage and **subscribe to `messages`**. Without this no messages arrive.

### 7. Environment variables
Put these in `.env` next to `docker-compose.yml` (docker compose reads it automatically):

```
OC_WA_TOKEN=<access token from step 2 or 4>
OC_WA_PHONE_ID=<phone number id from step 2>
OC_WA_VERIFY_TOKEN=<the string you typed in step 6>
OC_WA_APP_SECRET=<app secret from step 2>
OC_WA_PARTY_PHONES=gupta=+91XXXXXXXXXX
OC_WA_OWNER_PHONES=owner=+91YYYYYYYYYY
```

| Variable | Meaning |
|---|---|
| `OC_WA_TOKEN` | Cloud API access token. Channel is off without it. |
| `OC_WA_PHONE_ID` | Phone number id of the sending number. Channel is off without it. |
| `OC_WA_VERIFY_TOKEN` | Your own string for the webhook handshake. |
| `OC_WA_APP_SECRET` | App secret; webhook signatures are checked with it. If unset, signatures are not checked and a warning is logged once. Always set it when live. |
| `OC_WA_GRAPH` | Graph API base, default `https://graph.facebook.com/v21.0`. Only change it for the local mock. |
| `OC_WA_PARTY_PHONES` | Which real phone is which party: `gupta=+91...,sharma=+91...`. Party ids: `gupta`, `sharma`, `jaiambe`, `verma`. |
| `OC_WA_OWNER_PHONES` | Owner line phones. `owner=+91...,staff=+91...`, or a plain list (first is the owner, then staff). Extra numbers become extra staff. |

Restart the app after changing the phone mapping (it is applied at start and on demo reset). One number should be either a party or owner line, not both; if it is in both, it is treated as owner line.

Open `http://localhost:8080/api/health`: it should say `"whatsapp": "on"`.

### 8. Test
1. From your mapped phone, open a chat with the test number and send "Maggi teen packet". You should get buttons within a few seconds, and the message shows on the dashboard under Gupta Kirana Store.
2. Tap a button, then "Haan, sahi hai". The bill and the Tally voucher show on the dashboard.
3. Send a voice note. It is transcribed on the laptop, same as the demo phone.
4. From the owner phone send "Maggi kitni bachi hai", then a photo of a bill.
5. From a number that is not mapped, any message gets "Yeh number abhi hamare paas registered nahi hai" and a toast on the dashboard.

## Limits and rules to know
- **24 hour window.** You can reply free-form only within 24 hours of the person's last message to you. Every demo phone should send something (even "hi") before the demo starts.
- **Templates for proactive messages.** A message you start outside that window (the owner's low-stock alert) needs a template approved by Meta. This build sends the alert free-form; if the window is closed Meta answers error 131047, OpenCounter logs it, shows a toast, and the alert stays on the dashboard. Approved templates are the next step for production.
- **Test number.** Sends only to the up to 5 verified recipients, shows as a test business, and is meant for development. A real number needs business verification and a display name review.
- **Voice replies** are sent as an OGG/Opus audio message, converted from the Hindi voice on the laptop. If the conversion is not possible, the reply goes as text only. The text bubble with the buttons is always sent too.
- **Messages typed on the dashboard's demo phone** are not mirrored to WhatsApp (a business cannot send as the user), but the bot's replies to a mapped phone do go to that phone.
- **Pricing.** Since 1 Oct 2026 Meta gives each business number 1,000 free service (reply) messages a month; after that each is charged (reported at about 11.5 paise in India), and template messages are always charged. A payment method is needed beyond the free tier. Check Meta's pricing page before any real use.
- **Placeholder numbers** in the sample data (+910000000xxx) are never sent to Meta. Only numbers that wrote to the test number, or that you mapped in, receive messages.

## Troubleshooting
- "Verify and save" fails: the app or tunnel is not running, the URL is missing `/webhook/whatsapp`, or the verify token differs from `OC_WA_VERIFY_TOKEN`.
- Messages arrive in Meta but nothing on the dashboard: `messages` is not subscribed (step 6.5), or the app logs "bad signature" (wrong `OC_WA_APP_SECRET`).
- Dashboard shows the message but the phone gets no reply: check the app log for `WhatsApp send failed: ... code N`. 190 means the token expired, 131030 means the phone is not in the recipient list, 131047 means the 24 hour window is closed.

## Trying it without Meta
`mockwa/` is a small fake of the Graph API used by the tests. To click through locally:

```
.venv/bin/python -m mockwa.server serve        # fake Graph API on port 9100
OC_WA_GRAPH=http://127.0.0.1:9100/v21.0 OC_WA_TOKEN=dev OC_WA_PHONE_ID=PNID scripts/dev.sh
.venv/bin/python -m mockwa.server send --from +910000000101 --text "Maggi teen packet"
curl http://127.0.0.1:9100/_sent               # what would have gone to WhatsApp
```

Not affiliated with Meta or WhatsApp.
