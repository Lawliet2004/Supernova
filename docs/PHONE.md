# Phone line: call Jarvis from your phone's dialpad

A phone call travels over the mobile carrier's network, so it can only reach a real phone
number. Jarvis uses a voice platform, **Vapi**, for that part: Vapi owns the number and turns
the caller's speech into text and Jarvis's replies back into speech. Jarvis does the thinking,
with a small read-only tool set, as a Vapi "Custom LLM".

```
your phone ──call──▶ Vapi number ──speech-to-text──▶ POST /phone/vapi/chat/completions
                                                        (Authorization: Bearer <line key>)
your phone ◀──speech── Vapi ◀──text-to-speech── Jarvis streams its answer (OpenAI SSE format)
```

Everything is set up in the app's **Phone line** tab: no `.env` changes.

## Setup

1. **Make Jarvis reachable over public HTTPS.** Vapi refuses `localhost` and private
   addresses. Either deploy Jarvis (see the README's Docker section), or, from your PC, run
   `cloudflared tunnel --url http://localhost:8000` (free) and open Jarvis from the
   `https://….trycloudflare.com` address it prints. A quick tunnel's address changes on every
   start; a named Cloudflare tunnel keeps it fixed.
2. In the **Phone line** tab, select **Create line key** and copy the key. It is shown once;
   Jarvis stores only its SHA-256 fingerprint.
3. In the Vapi dashboard: **Integrations → Custom LLM**, paste the key as the API key, save.
4. **Assistants → create one → Model → Custom LLM.** Model name `jarvis`. Custom LLM URL: the
   address the tab shows, `https://<your host>/phone/vapi` (Vapi adds `/chat/completions`).
   First message: "Hi, this is Jarvis. How can I help?". If there is a request timeout
   setting, raise it from the default 20 s to 60 s, because some tools take a while. Publish.
5. **Phone Numbers → Create Phone Number → Free Vapi Number** (US area codes only), and under
   *Inbound Settings* pick the assistant.
6. In the tab, add your mobile number under **Allowed callers** (international format, such
   as `+91 98765 43210`), then dial the Vapi number.

From outside the US, calling a free Vapi number is an international call at your carrier's
rates. A local number has to be bought from a telephony provider and imported into Vapi.
Vapi bills per minute.

## How a call is handled

- The **line key** decides which Jarvis account the call runs as. A wrong key gets HTTP 401.
- The **caller's number** must be on the line's allowlist. Anyone else hears "Sorry, this line
  is private" and the tab shows the refused number with an *Allow this number* button. If Vapi
  sends no caller number (for example the dashboard's browser **Talk** button), the caller is
  refused and the tab says so.
- A line that is switched **off** answers "This Jarvis line is switched off right now".
- Each call is one Jarvis conversation, titled "Phone call <time> from <number>", in the
  Assistant history. Jarvis keeps its own memory of the call; from Vapi's request it takes
  only the caller's newest words.
- When a tool runs before any words are spoken, Jarvis first says "One moment." so the caller
  is not left in silence.
- The usual limits apply: the account's daily AI allowance and the per-account rate limit.

## Security notes

- Caller ID can be spoofed. The allowlist keeps out wrong numbers and strangers, not a
  determined attacker who knows both the Vapi number and your number. Keep the number
  private, and switch the line off when you are not using it.
- Phone tools are limited to calculator, time and business days. Phone calls cannot run
  account tools or Security Lab checks. The owner must be active; Firebase phone lines need
  a service account capable of checking owner status.
- **Replace key** revokes the old key at once. **Delete line** removes the key and the
  allowlist.
- Vapi receives the call audio, the transcript and Jarvis's replies. Review its data
  retention settings and terms before using the line for sensitive business information.

## Code

- `backend/app/phone.py`: line store (hashed keys, allowlist), Vapi request parsing, OpenAI
  completion and chunk builders.
- `backend/app/phone_api.py`: `POST /phone/vapi/chat/completions` (line-key auth) and the
  signed-in user's `/api/phone` settings routes.
- `backend/alembic/versions/0008_phone_lines.py`: the `phone_lines` table.
- `frontend/src/components/PhoneView.tsx`: the Phone line tab.
- Tests: `backend/tests/test_phone.py`, `frontend/src/components/PhoneView.test.tsx`.
