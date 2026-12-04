# Investment showcase — six-digit PIN login, 2026-12-04

The owner requested the same six-digit PIN login method and PIN as their FCN
website. The PIN was supplied directly for this task. It is not recorded here,
in source, in tests or in commit messages. Only a randomly salted PBKDF2-SHA256
verifier is configured in the existing Render service's secret environment.

## Resulting behavior

- `/showcase` presents a masked six-digit numeric password field and a login
  button. Google/YouTube sign-in is not part of the showcase flow.
- PIN verification happens on the server before any projection read. The
  anonymous projection, manual refresh cooldown and source cache are retained.
- A valid PIN grants only a showcase session: signed, Secure, HttpOnly,
  SameSite=Lax, scoped to `/showcase`, expiring after thirty minutes without
  activity. The signing salt and cookie name differ from Streamlit's Google
  login. A PIN change invalidates outstanding showcase sessions.
- Five failed attempts lock further attempts for fifteen minutes, matching
  FCN's current policy. The attempt counter is atomic and shared within the
  single web process; restarts reset the counter, as with FCN.
- Login and data POSTs require the exact same origin. Invalid forms, excessive
  bodies, invalid/expired cookies and missing server configuration fail closed.
- The private management app retains its existing verified-Google-owner gate.
  Its callback code is identical to the previous deployed version. Showcase
  login/logout never creates or removes the private app's Google login cookie.

## Acceptance before deployment

50 relevant Python tests passed: PIN access and session tests, anonymous
projection tests, original private app rules and private read-path tests.
Covered fresh browser login, wrong PIN, numeric format, cooldown, expiry,
PIN rotation, cookie tampering, Google/PIN isolation, logout, cross-origin
rejection, manual refresh and no source reads before successful login.

The deployed commit and real login/source-read result must still be verified
before reporting the change as live. No raw PIN, session cookie or private
account amount belongs in the acceptance receipt.
