# art-ac-strip security model

> Threat models are like opinions: everyone controlling your outlets has one.

This is a power strip, not a vault. The goal is modest and worth stating plainly: stop a stranger in
radio range from flipping your outlets, and otherwise stay out of the way. Three modes trade
security against how many Bluetooth hosts can actually talk to the thing — because the most secure
device is the one nobody can connect to, and that is also the most useless one.

Across all three, device-information reads and the advertised status byte stay open, and the command
format never changes. A mode decides only _who may send a command_ — not _what a command looks
like_.

| Mode               | Link      | A client is authorised by       | Where authorisation lives |
| ------------------ | --------- | ------------------------------- | ------------------------- |
| `bonding_required` | encrypted | holding a BLE bond              | BLE link layer            |
| `open`             | plaintext | nothing — anyone in range       | nowhere                   |
| `open+hmac`        | plaintext | a per-connection HMAC handshake | application layer         |

A credential — a bond or a secret — is admitted only while a **button-gated enrollment window** is
open. The window is the whole security story for enrollment: no button, no new clients. What gets in
during those few seconds persists across reboots; a factory reset is the great forgetting.

## `bonding_required` (default)

> The textbook answer. The textbook never met a USB Bluetooth dongle on Linux with Home Assistant.

The control characteristics demand an encrypted link, so the stack turns away any unbonded peer
before it can say a word. Bonding does the encrypting (LE Secure Connections, Just Works — no MITM,
because a power strip has no screen to show you a number). Cryptographically this is the strongest
of the three.

And it would be the only mode, except for an inconvenient truth: the encrypted link is exactly what
some hosts can't drive. Home Assistant can't initiate pairing, and a depressing number of adapters
freeze solid the moment a bonded link wants encryption. Security that your own software can't
connect to isn't security; it's a brick. That brick is why the next mode exists.

## `open`

> No lock on the door. Sometimes that's the right call for a garden shed.

No security at all. Plaintext link, every characteristic open to anyone in range, no credential, no
enrollment window — there's nothing to enroll. Honest about what it is: a development convenience
and a fine choice when the only things in range are trusted. Don't ship your house on it.

## `open+hmac`

> No door, no guest list, no velvet rope — just a bouncer who lets you in only if you can finish his
> sentence. He never remembers your face, so he asks again every single time.

Application-layer security over the same plaintext, host-friendly link `open` uses — the
compatibility of `open`, with a bouncer added at the door. Two independent pieces.

**Credentials** — a small set of client-held secrets, the no-bond analogue of the bond table. A
secret is enrolled only during the window; re-enrolling one you already have is a harmless no-op,
the same way re-bonding a known phone is. The secret that passes the handshake _is_ the client's
identity — there's no separate username on the wire, revoking a client is simply forgetting its
secret, and two clients that choose to share a secret are, by design, the same client as far as the
strip is concerned.

**Per-connection handshake** — authorisation binds to the connection, not to each message, so your
three-byte commands stay three bytes. Prove yourself once at the door, then talk normally:

1. On connect the device issues a fresh random nonce, kept only in memory for that one connection.
2. The client answers `HMAC-SHA256(secret, nonce)`.
3. A tag matching any enrolled secret opens the connection; anything else stays mute.
4. Control writes are honoured only on an authorised connection; status reads stay open to all.
5. Hang up and the nonce is gone — the next connection has to knock again.

The nonce is single-use, which buys two nice properties for free: a client only ever has to remember
its long-term secret, and a handshake recorded off the air is worthless on the next connection.

So what does this actually buy you? It stops the threat that's real for a home outlet — the
neighbour's phone (or a bored wardriver) trying to toggle your strip without ever knowing the secret
— and it stops replay of a recorded handshake. Everything else, it shrugs at, on purpose:

- **Sniffing which outlet you switched** — the status byte is already in the advertisement. Your
  light switch was never a state secret.
- **Hijacking a live, authorised link** — possible with a cheap radio, RF proximity, exact timing,
  and a good day. Anyone standing that close can just press the actual button.
- **A wrench and bad intentions** — explicitly out of scope. If the attacker is in your living room,
  Bluetooth was never the weak part.
