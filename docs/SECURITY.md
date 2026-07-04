# art-ac-strip security model

> Threat models are like opinions: everyone controlling your outlets has one.

This is a power strip, not a vault. The goal: stop a stranger in radio range from flipping your
outlets, and otherwise stay out of the way. Every mode gates _who may change state_; what differs is
_who may look_. The `open` modes leave reads (device info, status, notifications) open to anyone in
range; `bonded` encrypts the link and hides them all — a passive scanner sees only the advertisement
(name plus an optional status byte you can disable).

`bonded` is the **default** (build flag `APP_BLE_SECURITY`); `open` and `open+hmac-cmd` are
opt-in. The trade in one table:

| Mode               | Link      | Control gated by               | Roams? | Confidential? | Reach for it when                      |
| ------------------ | --------- | ------------------------------ | ------ | ------------- | -------------------------------------- |
| `bonded`           | encrypted | holding a BLE bond             | No¹    | **Yes**       | most secure; one fixed controller      |
| `open+hmac-cmd`        | plaintext | a signed, replay-proof command | Yes    | No            | it must roam across adapters / proxies |
| `open`             | plaintext | nothing — anyone in range      | Yes    | No            | bench / everything in range is trusted |

¹ A bond lives on the one controller that paired, so it can't follow the strip across adapters; bond
each reachable controller to cover roaming. `open+hmac-cmd` carries its secret per-command, so it roams
for free.

Credentials are admitted only during a **button-gated enrollment window**: no button, no new
clients. What gets in persists across reboots; a factory reset is the great forgetting.

## `bonded` (default)

> The textbook answer. The textbook ends where the fun begins: keys that look saved tonight and
> are strangers by morning; a jilted client knocking three times a second, forever; an OS that
> tidies away subscriptions behind your back; a spec that bills a flash write for every promise the
> server must remember.

Control needs an encrypted link, so the stack turns away any unbonded peer. The **default**, the
strongest mode, and the only one with confidentiality (LE Secure Connections, Just Works — no MITM
protection, since a strip has no screen for a passkey). Home Assistant pairs it natively (the
integration includes a Just-Works agent) and drives it reliably. The one trade is host-side: a bond
lives on one controller and can't roam, so for a strip that moves between adapters, bond each one.

Why bonding is the hard mode — anywhere, not just under Home Assistant:

- **A bond is distributed state with no repair protocol.** Both sides hold keys that must agree
  forever, yet either side can forget alone (factory reset, "Forget device", pool eviction). The
  spec has no "your key is stale" message, so a half-bond never fails cleanly — it shows up as
  auth-failure reconnect storms, surprise re-pair prompts, or a client that encrypts happily while
  the strip refuses everything.
- **It drags a database into the firmware.** The server must persist keys, identity (IRK), and
  per-client subscription state (CCCD/CSFC) across reboots — so the peripheral inherits pools,
  sizing, eviction policy, flash wear, and a failure mode where a *full* store silently declines to
  save the bond it just made.
- **Identity is a moving target.** Privacy-minded centrals (iOS, Android) rotate their address;
  resolving a rotation back to a bond needs the IRK exchanged at pairing *and* controller-side
  resolution enabled. Miss either and a known phone is a stranger every morning.
- **Every client stack has opinions.** macOS multiplexes one link across apps and unsubscribes on
  an exiting app's behalf; BlueZ auto-reconnects anything marked trusted and wedges forever reading
  an encrypted characteristic over an unbonded link; and whether a returning peer *restores* or
  *re-pairs* depends on which side remembers what.

And if this mode gives you grief — don't grind on it: `open+hmac-cmd` exists for exactly this reason.

## `open`

> No lock on the door. Fine for a garden shed.

No security: plaintext, every characteristic open, nothing to enroll. A bench convenience, fine when
everything in range is trusted. Plenty of real non-lock gadgets ship exactly like this (SwitchBot's
Bot/Curtain/Plug Mini, many cheap plugs) — but "others do it" isn't a safety argument. Don't ship
your house on it.

## `open+hmac-cmd` (opt-in)

> The room is open — look all you like. But every _order_ must be signed in your own hand, and the
> bouncer keeps a tally, so he won't act on the same note twice.

`open`'s reach, with a signature on anything that changes state. Each control write carries:

```
command ‖ counter ‖ HMAC-SHA256(secret, command ‖ counter)
```

- The strip recomputes the tag; a match against an enrolled secret means genuine, else dropped. The
  command inside is byte-identical to `open` — the signature is a wrapper, not a new language.
- The counter must climb. The strip remembers the highest it honoured (across reboots) and refuses
  anything no higher — that's the whole anti-replay story.

Authorisation rides on each message, not the connection — no handshake, no session to re-establish
on every reconnect, which fits how often Home Assistant drops and reshuffles connections across its
Bluetooth proxies. A client need only remember its secret and last counter; revoking it is
forgetting its secret.

It stops the real threats — a neighbour can't toggle your strip without the secret, and a recorded
command can't be replayed. It deliberately shrugs at: **watching** (the link's plaintext — read all you like),
**hogging the slots** (a close-range DoS no open link can win), and **a wrench** (if they're in your
living room, Bluetooth was never the weak part). No confidentiality — it proves _who_ sent a
command, not _what_ it was, which for an outlet is fine.

---

So: `bonded` is strongest and the only confidential mode, but it rides one controller; `open+hmac-cmd`
signs every command and roams freely; `open` trusts the whole room. Pick your trade.
