# Showcase Google login return repair — 2026-12-04

The owner reports entering their own Google account through the showcase on a
family iPad, completing a Google prompt in YouTube, and returning to the login
screen. Changing the iPad's Apple ID or the browser's default Google account is
not required. The precise failing stage was not recorded by the old flow and
has not been reproduced on the owner's iPad.

## Confirmed defects and changes

- Previously, missing/invalid identity cookies, denied accounts and origin
  failures all produced the same anonymous login screen.
- The old showcase return hint expired after five minutes. If absent, a valid
  callback could fall back to the private management UI. The hint now lasts
  fifteen minutes; a random OAuth state prefix also selects the fixed showcase
  destination. It cannot authenticate anyone and never replaces Authlib's full
  state, PKCE, nonce or identity verification.
- Showcase login explicitly requests Google's account chooser and clears stale
  app identity cookies when starting a fresh login.
- A successful showcase callback now commits all Streamlit identity/token cookie
  chunks on a no-store same-origin HTML page before navigating to an explicit
  completion route. That route verifies the browser's actual returned identity
  cookie, origin and verified owner email before showing any portfolio data.
- Completion failures stop with a specific reason and a manual retry/account
  chooser button. No automatic login retry loop is used.
- Callback errors stay in the showcase. State availability is checked for this
  specific callback instead of assuming any session cookie means token exchange
  failed. Logs contain only bounded reason/stage codes, no emails or OAuth data.
- The original private app callback destination and access checks are retained.

## Verification before deployment

49 relevant Python tests passed: original projection/privacy tests, private app
tests and new callback/identity-cookie round trips using the real Streamlit
callback with a synthetic identity provider. Covered owner versus family
account, missing cookies, missing return marker, invalid/replayed state,
preserved cookie chunks, longer verification and the original private callback.
These tests do not claim real Google sign-in or Safari/iPad acceptance.

No strategy, holdings, ledger, research or pricing logic was changed. A real
Google login on the affected iPad remains necessary for final acceptance. If it
fails, `cookie_issued` at callback and the completion reason identify whether
the identity was issued, returned and accepted.
