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

## Production acceptance — completed

- Render deploy `dep-dc9b4gq0317s73bi9md0` became live at
  2026-12-04 20:31:48 Asia/Taipei.
- Deployed source: `db9e77076b5dc227deab4605a142e75e2b2615f5`.
- Public `/showcase` was verified in the browser: six-digit masked field and
  the login button, with no Google sign-in control.
- An independent new HTTP session successfully logged in with the authorized
  PIN, opened the presentation page and read its existing anonymous projection
  (HTTP 200, schema 1, three accounts; NAV dates 2026-12-03 and 2026-12-04).
- PIN login did not create the private management app's Google identity cookie.
- After logout, the same browser session's projection request returned HTTP 401.
- No new showcase traceback or OAuth error appeared in the queried runtime log.

The affected iPad itself was not remotely operated. The live PIN method avoids
the previous external Google/YouTube callback entirely. No raw PIN, session
cookie or private account amount is saved in this receipt.

## Native browser form correction

The owner subsequently supplied a screenshot showing the source-verification
error on native browser form submission. Password verification was never
reached. Live checks confirmed the configured PIN succeeds with a same-origin
request (HTTP 303), while `Origin: null` reproduces the exact screenshot (403).

Root cause: the shared `Referrer-Policy: no-referrer` response header causes a
native navigation POST to serialize its Origin as `null`, per the Fetch
standard's append-Origin algorithm. The strict same-origin login guard then
rejects the form. The first production acceptance used an HTTP client that
explicitly supplied the Origin and therefore missed this real browser path.

Changed the response policy to `same-origin`: native same-origin form POSTs
retain their Origin while cross-origin referrers remain suppressed. The
origin guard, PIN, verifier, cookies and attempt limit are unchanged. Twenty-
seven PIN/projection tests pass, including the form-policy regression and
continued rejection of missing, null and cross-origin request origins.

Reference: https://fetch.spec.whatwg.org/#append-a-request-origin-header

The correction became live at 2026-12-04 20:41:15 Asia/Taipei, deploy
`dep-dc9b958m7kps7380f4f0`, source
`379cfac3beef8fa0f19abb65cca063c0853a09bf`. A fresh production GET returned
HTTP 200 with `Referrer-Policy: same-origin`, and the refreshed browser showed
the PIN form. The secure browser credential request was declined; no native
browser submission or affected-device acceptance is claimed. Existing tabs
must refresh to pick up the corrected response policy before submitting again.
