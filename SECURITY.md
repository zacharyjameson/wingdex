# Security policy

This is a small, non-commercial, unofficial fan-analytics hobby
project. There's no bug bounty and no dedicated security team -- just
one person maintaining it in their spare time -- but reports are
welcome and taken seriously.

## Reporting a vulnerability

**Preferred: GitHub's private vulnerability reporting**, on this
repository's Security tab ("Report a vulnerability"). This reaches the
maintainer privately, without disclosing the issue publicly before
there's a fix.

If that's not available to you, open a regular
[GitHub issue](../../issues) describing the problem in general terms
(without full exploit details, if the issue is serious) and ask for a
private way to share more.

## What's in scope

This site has no user accounts, no login, no database, no payment
processing, and no user-submitted content -- it's a static, read-only
site built from a scheduled pipeline. Realistic concerns worth
reporting include:

- A way to make the built site load or execute something it shouldn't
  (the site ships a strict Content-Security-Policy and no inline
  scripts/styles by design -- a bypass of that is worth reporting).
- A secret, credential, or private key accidentally present in this
  repository, its history, or a published build.
- A dependency (pipeline or site) with a known, exploitable
  vulnerability that actually affects how this project uses it.

## What's out of scope

- The upstream NHL/PWHL APIs this project reads from -- they're not
  this project's own infrastructure.
- Denial-of-service style reports against a $0, GitHub-Pages-hosted
  static site (there's no origin server to take down).
- Issues that require physical or account access to the maintainer's
  own machine.

## Response

No guaranteed SLA -- this is a one-person hobby project -- but reports
are read promptly and a real security issue will be prioritized over
feature work.
