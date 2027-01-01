# Hosting options: restricted (not public) access

This document was researched and written as a discovery task, in parallel
with other work landing in `pipeline/`, `site/`, `config/`, `data/`,
`docs/DATA-SOURCES.md` and `docs/METRICS.md`. It does not depend on that
other work and nothing here was changed to accommodate it.

**Every price/limit below is cited with the vendor's own doc URL and the
date it was checked (2026-12-30).** Where a vendor page didn't state
something plainly, it's marked **UNVERIFIED** rather than guessed.

**Section 1's build/serve findings were taken against a pre-change
snapshot of the site's route structure**, in case the parallel task
landing elsewhere in this repo changed `/` and `/clutch/` from
player-leaders pages into team-home pages. **It didn't, this round** --
see the "Verified against the current routes" section at the end of
this document: the coordinator re-ran the build/serve/curl check
directly against the real, current `site/dist/` after both parallel
tasks finished, and the route set is unchanged from what this
document's section 1 already tested against (confirmed identical: same
59 built pages, same route list). Section 1's findings stand as
directly current, not just structurally-likely-to-hold.

---

## 1. What `dist/` needs to be served correctly

Tested against the snapshot only, per the task's own instructions --
**never built or served from the live repo**, which was being edited
concurrently by another task.

### 1.1 Base path

`site/astro.config.mjs`:

```js
const base = process.env.WINGDEX_BASE_PATH ?? "/";
```

Built the snapshot twice: once with no env var (default `/`), once with
`WINGDEX_BASE_PATH=/wingdex/` and `--outDir` set to a sibling directory
*inside* the snapshot's own `site/` folder (`./dist-basepath`, not
`/tmp` -- see 1.2). Both builds succeeded (59 pages each, ~1-2s).

Every internal link and asset `<link>`/`<script>`-equivalent path in the
output is **root-relative and base-aware** -- confirmed by diffing the
two builds' `index.html`:

```
default:    <a href="/players/">           <link href="/_astro/...">
base-path:  <a href="/wingdex/players/">   <link href="/wingdex/_astro/...">
```

**Implication:** if you ever put this site behind a reverse proxy or
tunnel that rewrites the path (serves it at `https://host/wingdex/...`
instead of at the root), `WINGDEX_BASE_PATH` must be set to that exact
prefix at build time -- the site does not auto-detect a path prefix at
runtime (there's no client JS to do so, by design). If the site is
served at the root of whatever hostname reaches it (true for every
access-control option recommended below -- LAN IP, a Tailscale
MagicDNS name, a Cloudflare Tunnel hostname), leave `WINGDEX_BASE_PATH`
unset and nothing needs to change.

### 1.2 The EXDEV / `--outDir` finding (confirmed, matches what `scripts/refresh.sh` already works around)

`docs/OPERATIONS.md` already documents this: `astro build --outDir
<dir>` moves files with a filesystem rename internally, which fails with
`EXDEV` if `<dir>` is on a different filesystem/volume. The task's own
brief anticipated this (the snapshot already lives under `/private/tmp`,
itself a separate volume from a normal `/Users/...` checkout) and
specified keeping `--outDir` as a sibling of the snapshot's own `dist/`
rather than elsewhere. Done that way, both builds succeeded with no
`EXDEV`. This is the same reason `refresh.sh` always stages at
`site/dist.staging/` rather than anywhere under `/tmp` -- nothing new
found here, just reconfirmed against a second, unrelated checkout.

### 1.3 HTTPS / scheme assumptions

`site/src/components/Layout.astro`'s CSP meta tag:

```
default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self';
base-uri 'none'; form-action 'none'
```

**No scheme is hardcoded anywhere** -- `'self'` resolves to whatever
origin (scheme + host + port) actually served the page, so this works
identically over plain HTTP, HTTPS, on a `.local` mDNS name, a raw LAN
IP, or a Tailscale/Cloudflare hostname. No `Strict-Transport-Security`
meta-equivalent exists (can't be set via `<meta>` anyway), and nothing
in the page content assumes `https://`. **The site is HTTP-safe as-is;
HTTPS is a transport choice your access-control layer makes, not
something the site needs.**

### 1.4 Serve test (default build, snapshot only)

```sh
cd <snapshot>/site/dist
python3 -m http.server 18234 --bind 127.0.0.1 &
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/clutch/
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/lines/
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/trending/
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/players/
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/players/8481523/
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/clutch/players/196/
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/players          # no trailing slash
curl -s -L -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/players       # same, following redirects
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:18234/does-not-exist/
kill %1   # stop the server you started, by its own job/pid, nothing else
```

Results (all against the pre-change route set -- `/` and `/clutch/` were
leaders pages, `/players/`, `/lines/`, `/trending/` and their `/clutch/`
mirrors existed as today):

| Path | Status |
|---|---|
| `/` | 200 |
| `/clutch/` | 200 |
| `/lines/` | 200 |
| `/trending/` | 200 |
| `/players/` | 200 |
| `/players/8481523/` (NHL player) | 200 |
| `/clutch/players/196/` (PWHL player) | 200 |
| `/players` (no trailing slash) | **301** -> `/players/` |
| `/players` with `-L` | 200 (follows the 301) |
| `/does-not-exist/` | 404 |

No failures. The 301 on a non-slash URL is Astro's own `trailingSlash:
"always"` config choice baked into the build (every internal link
already has a trailing slash) combined with Python's `http.server`
normalizing directory requests -- **this is standard static-host
behavior, not a bug**, but it means whatever real server you pick must
also redirect (or directly serve) the non-slash form, or a bookmarked/
typed URL without a trailing slash will 404 instead of redirecting on a
server that doesn't do directory-style redirects by default (e.g. a
bare `python -m http.server` does this correctly out of the box, as
shown; a from-scratch nginx `location` block needs this behavior
confirmed explicitly, not assumed).

Response headers from the Python server carried no `Cache-Control` /
`ETag`/`Last-Modified`-based 304 behavior worth relying on (it does send
a `Last-Modified` but no `Cache-Control`) -- **fine for local testing,
not what you'd want in a real deployment.** Whatever server you choose
for real use should set a short-to-moderate `Cache-Control` (the site's
filenames are content-hashed under `_astro/` -- e.g.
`loadTeamSummary.a4Wgjojb.css` -- so those specific assets are safe to
cache aggressively/immutably; `index.html` and other un-hashed page
files should get a short or no-cache `Cache-Control` so a refresh is
visible promptly after the nightly swap).

The CSP meta tag, checked directly in the served HTML, is present and
intact; no inline `style="..."` or `<script>` tags anywhere in the
built output (the same two checks `scripts/refresh.sh`'s own
`smoke_check()` already runs before every atomic swap).

**Behind a reverse proxy/tunnel with a different hostname:** since every
link in the HTML is root-relative (not absolute with a hardcoded host),
a reverse proxy that simply forwards the Host header and doesn't rewrite
paths (Caddy, nginx `proxy_pass`, Cloudflare Tunnel, Tailscale Serve) at
the root needs **zero site changes**. A reverse proxy that strips or
rewrites a path *prefix* needs `WINGDEX_BASE_PATH` set to match that
prefix at build time (1.1) -- there is no way to make the static build
adapt to an unknown prefix at request time.

---

## 2. Access-control options

The owner's requirement: **restricted, not public** -- reachable only
by people on his home Wi-Fi and/or a short invited list, enforced by
the network/server/edge, not by obscurity. A fully public GitHub Pages
launch is a possible *later* phase (section 6's closing note).

### 2a. LAN-only on his Mac

Bind a static file server to the Mac's LAN IP (or `0.0.0.0`, which is
equivalent in practice once the Mac's firewall/router don't forward the
port) instead of `127.0.0.1`:

```sh
# from site/dist/
python3 -m http.server 8080 --bind 0.0.0.0
# or, for local testing of the build (NOT a smoke-check path -- preview reads dist/ directly):
cd site && npm run preview -- --host
```

`astro preview --host` binds to all interfaces by default when passed
that flag -- confirm the exact bound address it prints before trusting
it; "LAN-only" is only true if your router/firewall also doesn't forward
that port to the internet (see 2a's own security note below). A
dedicated static server (Caddy or nginx, not `astro preview`, which is a
dev-convenience tool not meant for sustained use) is the better choice
for anything left running unattended -- see section 4 for the
atomic-swap implications.

**What actually restricts access here** -- say this plainly because it's
easy to get backwards: **DNS (an mDNS `.local` name, or a router/Pi-hole
local DNS entry) only gives the site a memorable name. It does not
restrict who can reach it.** What restricts access is (1) the bind
address (LAN interface, not a public one), (2) the fact that the
Mac/router sit behind NAT with no port forwarded, and (3) the macOS
firewall, if you choose to also scope it there. Someone with a laptop on
the same Wi-Fi can reach the IP directly whether or not they know the
`.local` name.

Real failure modes:

- **Sleeping Mac:** the site is simply unreachable while asleep. No
  workaround on a laptop-as-server; this is the main argument for an
  always-on Pi/mini PC later (see section 4).
- **Changing IP:** DHCP can reassign the Mac's LAN IP on reboot/lease
  renewal, breaking a bookmarked IP (not a `.local` name, which survives
  this). Fix with either a DHCP reservation in the router (tie the
  Mac's MAC address to a fixed IP -- router-model-specific, see open
  questions) or by relying on the mDNS `.local` name instead of an IP.
- **mDNS (`<hostname>.local`):** works out of the box on macOS-to-Apple-
  device and most modern OS combinations on the same L2 network; some
  Android devices and some routers' guest-network configurations don't
  propagate mDNS reliably. Not a given across every invited person's
  device.
- **macOS firewall prompts:** the first time a server binds and listens,
  macOS's Application Firewall (System Settings > Network > Firewall)
  will prompt to allow incoming connections for that binary (python3,
  caddy, node, whatever you run) -- a one-time per-binary prompt, not a
  per-connection one.
  **UNVERIFIED (not tested this task, no live network changes made):**
  exact prompt wording/flow on the current macOS version -- confirm
  on-device, since this task made no network/firewall changes.
- **Guest-network client isolation:** many consumer routers' "guest"
  Wi-Fi network enables client isolation by default (devices on the
  guest network can reach the internet but not each other) -- an
  invited person connecting to the home Wi-Fi's *guest* SSID specifically
  (rather than the main one) would likely be unable to reach a LAN-bound
  server even though they're "on the Wi-Fi." Router-model-specific; see
  open questions.

### 2b. LAN host + HTTP basic auth

`caddy`'s `basic_auth` directive or nginx's `auth_basic` adds a
real username/password challenge in front of 2a's bind. Worth it even on
a "trusted" home network for two reasons: it survives someone else's
device getting compromised or a guest you didn't mean to invite walking
in, and it gives you a clean on/off switch (change the password) instead
of needing to touch network config to revoke access.

**Storing the credential without committing it:** generate the bcrypt
hash on the host itself and put only the *hash* in the webserver config
file, which lives outside the repo (e.g. `/usr/local/etc/Caddyfile` or
`/etc/caddy/Caddyfile`, never in `wingdex/`):

```sh
caddy hash-password --plaintext 'a-real-passphrase'
# paste the resulting hash into basic_auth { ... } in the Caddyfile, not into the repo
```

**Brute-force exposure:** basic auth has no built-in rate limiting or
lockout. On a LAN-only bind this is low-stakes (an attacker needs to
already be on the network); if this host is ever reachable from outside
the LAN (e.g. a tunnel, 2c/2d below) basic auth alone is a weak sole
defense -- pair it with something that rate-limits or does real identity
checks (Cloudflare Access, 2c) rather than relying on a password alone
once it's internet-reachable.

### 2c. Cloudflare Tunnel + Cloudflare Access

**Cloudflare Tunnel** (`cloudflared`) makes outbound-only connections
from the host to Cloudflare -- confirmed no inbound listener is needed
and you can block all inbound traffic in your own firewall
([developers.cloudflare.com/cloudflare-one/connections/connect-networks/](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/),
checked 2026-12-30). *(Note: that page's text included an unrelated,
non-actionable "agent" block referencing a search endpoint -- not
followed, flagging it here since any embedded content on a fetched page
that reads like an instruction is worth calling out rather than silently
acting on.)*

**Cloudflare Access** sits in front of a tunneled (or any Cloudflare-
proxied) hostname and enforces per-person login before traffic reaches
your origin -- supports email one-time-PIN and real identity providers
(Google, GitHub, Microsoft Entra, Okta, generic SAML/OIDC)
([developers.cloudflare.com/cloudflare-one/policies/access/](https://developers.cloudflare.com/cloudflare-one/policies/access/),
checked 2026-12-30).

**Free tier, confirmed:** Cloudflare's Zero Trust **Free plan is $0
forever, up to 50 users**, and explicitly includes both "Customizable
access policies" (Access) and "App connector (tunnels)" (Tunnel)
([cloudflare.com/plans/zero-trust-services/](https://www.cloudflare.com/plans/zero-trust-services/),
checked 2026-12-30). Far more than the "a short invited list" the owner
described.

**Requirements:** a Cloudflare account (free) and, for Access to
protect a hostname, **that hostname's domain must already be an active
Cloudflare zone you own** -- confirmed from Cloudflare's own self-hosted-
app setup docs, which list "An active domain on Cloudflare" as a
prerequisite and state "Domains must belong to an active zone in your
Cloudflare account"
([developers.cloudflare.com/cloudflare-one/applications/configure-apps/self-hosted-public-app/](https://developers.cloudflare.com/cloudflare-one/applications/configure-apps/self-hosted-public-app/),
checked 2026-12-30). That page never mentions `pages.dev`/`workers.dev`
as valid Access targets. **Inference, not explicitly confirmed on any
single page fetched this task: a bare `*.pages.dev` Cloudflare Pages
site, with no custom domain added, likely CANNOT be put behind Access**
-- Access appears to require a real domain you've onboarded to
Cloudflare, not a Cloudflare-owned subdomain. **This means a domain is
required to use Access at all**, including to protect a Cloudflare
Pages deployment -- not just for the Tunnel path.

**Privacy trade-off:** your traffic's metadata (which hostnames, when,
how much) passes through Cloudflare's network, and your visitors
authenticate through Cloudflare Access (email OTP or an identity
provider) rather than directly with your own server -- a real third
party now sits in the request path, unlike 2a/2b.

**Running the daemon:** `cloudflared` runs as a long-lived background
process (a `launchd` service on macOS via `cloudflared service install`,
a `systemd` service on Linux/Pi via the same pattern) -- **not separately
verified this task** (no live tunnel was created; this task made no
network changes). **UNVERIFIED:** the exact update mechanism/cadence on
each platform -- check `cloudflared update` and the vendor's own install
docs before relying on it unattended.

**If the tunnel is down:** the origin becomes unreachable through
Cloudflare while `cloudflared` isn't running (your own LAN-local access
in 2a is unaffected if you keep that bind too) -- the docs fetched
didn't state this explicitly; it follows from the tunnel being the only
path in once your firewall blocks direct inbound traffic, which is the
whole point of using it.

### 2d. Tailscale (mesh VPN)

**Free "Personal" plan: $0 forever, up to 6 users, unlimited devices per
user**, described as "only suitable for non-commercial use" (fine for a
fan site)
([tailscale.com/pricing](https://tailscale.com/pricing), checked
2026-12-30). Each invited person installs the Tailscale app on their own
device(s) (phone, laptop) and joins the same tailnet (or is invited as a
shared-node guest, depending on how you configure sharing) -- **the
install step is real friction**: everyone who wants access needs an app,
not just a link, unlike 2b/2c.

Once on the tailnet, a device's MagicDNS name (e.g.
`gimli-mac.tailnet-name.ts.net`) reaches the Mac directly and privately
-- no port forwarding, no public exposure. Phones work (Tailscale ships
iOS/Android apps).

**Tailscale Funnel is NOT private -- call this out explicitly, since
it's easy to mistake for just "sharing within Tailscale":** Funnel
makes a port "available within the tailnet **and to the public**"
([tailscale.com/kb/1223/funnel](https://tailscale.com/kb/1223/funnel),
checked 2026-12-30) -- it's Tailscale's own public-internet-exposure
feature (public, TLS-only, limited to ports 443/8443/10000, currently
in beta, available on all plans including free). **Never use Funnel for
this project's "restricted" requirement** -- use plain Tailscale
sharing/Serve (private, tailnet-only) instead.

### 2e. Static hosts with built-in password protection

**Vercel:** Deployment Protection's "Password Protection" method is
confirmed **not available on Hobby (free)** -- "available on Pro for $20
per month per protected project," included at the team level on
Enterprise
([vercel.com/docs/deployment-protection](https://vercel.com/docs/deployment-protection),
checked 2026-12-30). Enforcement is server-side/edge (a real
authentication gate in front of the deployment, not a client-side
check) -- but it costs real money per project per month and isn't
available on the plan this project would use for free.

**Netlify:** free/Personal/Pro plan pages fetched this task
(netlify.com/pricing) didn't list password protection as a named
feature on any tier, and the specific password-protection doc page
couldn't be loaded (404 on the URLs tried). **UNVERIFIED this task** --
Netlify has historically offered a "password-protected deploys" feature
gated to a paid plan; don't rely on this without checking
netlify.com's current docs directly before counting on it.

**Bottom line for this option category:** real, server-side password
protection on a static host costs money on every vendor checked here,
and still requires deploying to a third party (vs. the owner's own
LAN/Mac). Lower priority than 2a-2d for this project's $0/self-hosted
preference.

### 2f. GitHub Pages as the later public option

Confirmed from GitHub's own docs (checked 2026-12-30):

- **URL format:** a project site is served at
  `http(s)://<owner>.github.io/<repositoryname>`
  ([docs.github.com/.../about-github-pages](https://docs.github.com/en/pages/getting-started-with-github-pages/about-github-pages)).
  **This means the owner's GitHub username appears directly in the
  public URL of a project-site Pages deployment** -- not just in commit
  metadata. This is a real, structural conflict with "keep his name out
  of anything public" if his username is his real name (see section 3)
  and he uses his personal account's Pages feature directly -- a
  dedicated organization (3, option ii) sidesteps this, since the URL
  becomes `<org-name>.github.io/<repo>` instead.
- **No built-in access restriction on the Free plan, confirmed by
  omission across three docs pages checked:** the pages covering what
  GitHub Pages is, its usage limits, and changing a site's visibility
  never describe IP allowlisting or password protection as a feature at
  any plan tier. The one stated gate found: **privately-published Pages
  sites require the organization to use GitHub Enterprise Cloud**
  ([docs.github.com/.../changing-the-visibility-of-your-github-pages-site](https://docs.github.com/en/pages/getting-started-with-github-pages/changing-the-visibility-of-your-github-pages-site),
  checked 2026-12-30) -- not available on Free, Pro, or Team.
- **Usage limits (Free, and generally, confirmed):** "soft" 100GB/month
  bandwidth, "soft" 10 builds/hour (not counting a custom Actions
  workflow), 1GB max published site size, 10-minute deploy timeout
  ([docs.github.com/.../github-pages-limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits),
  checked 2026-12-30).
- **Why "a password in front of GitHub Pages" isn't real protection:**
  GitHub Pages has no server-side auth hook of its own to attach a
  password check to -- any "password gate" would have to be client-side
  JavaScript, which (a) this project's strict CSP with zero inline/
  external scripts structurally forbids anyway, and (b) wouldn't be real
  protection even if it existed: the HTML/data is still served in full
  to anyone who requests the URL directly, a password prompt rendered
  by JS is trivially bypassed (view source, or just disable JS), and the
  JSON data files under `data/` would still be fetchable directly at
  their own URLs regardless of what the HTML does. A real gate has to
  sit in front of the HTTP response (Cloudflare Access in front of a
  Cloudflare-proxied custom domain pointed at Pages, for instance) --
  GitHub Pages itself can't do this on Free/Pro/Team.

---

## 3. GitHub identity and name exposure

**Read-only local checks only -- nothing in this section changed
anything in the repo.** Run against the **real repo**
(`/Volumes/Earth/Code/wingdex`), per the task's instructions, since the
build/serve snapshot has no `.git` at all.

### 3.1 What's actually in the repo right now

```sh
git log --format='%an <%ae>' | sort -u
```

**Finding:** 17 commits total, under **two different author display
names**, both sharing **exactly one** email address (confirmed: `git log
--format='%ae' | sort -u | wc -l` returns `1`). 11 commits carry one
display name; 6 carry a second display name that reads as a real full
name (not a nickname/handle). **This matters for a public launch either
way** -- whichever of the two names is or resembles the owner's real
identity, it's already baked into 6 (or, depending on which one you
consider "the real one," potentially all 17, since they share one
email) commits' author metadata, and a plain `git log` on a public
repo shows all of it, unredacted, to anyone.

**Files containing the owner's name or email, by content (not
metadata):** `git grep` (tracked files) and a full-tree `rg` search
(tracked + untracked, excluding `.git`/`node_modules`) for both the
exact full name and the email's local-part found **zero matches**.
**The name/email exist only in git commit metadata and in
`.git/config`'s remote URL (see below) -- not in any file's contents.**
This is good news: there's no README/comment/docstring/config value to
hand-edit before a public push, only history to rewrite (3.3) and the
one config file to be mindful of.

**`.git/config`'s remote URL is itself a name-exposure location** --
confirmed it contains `github.com:<his-username>/wingdex.git`. This
doesn't get pushed anywhere (it's local-only, `.git/` is never part of
what GitHub serves), but it's worth remembering as one of the "where
does his name live" locations when auditing a clone/backup of the repo,
not just the pushed history.

### 3.2 Where a username/name can surface, by scenario

| Scenario | What's visible |
|---|---|
| **Private repo on his existing account, as a code backup only** | Only GitHub itself (and anyone he explicitly grants repo access to) sees anything -- no public URL, no public commit log, no public Pages site. The account's existence and its repos are not enumerable by others unless he adds collaborators. **Lowest risk option, but doesn't host anything public-facing** -- this is a backup strategy, not a hosting strategy; combine it with one of section 2's self-hosted options for actually serving the site. |
| **Free GitHub organization, neutral name** | Repo URL becomes `github.com/<org-name>/wingdex` -- no personal username in the URL. **His personal account is still listed as the org's owner/member unless org membership visibility is set to private** (GitHub supports hiding your organization membership from your own public profile, and setting per-member visibility within the org) -- **UNVERIFIED this task which default applies and exactly how to set it**; check Settings > Organizations on the owner's account and the org's own People page before relying on this. Commit author name/email are governed independently (3.3/3.4) -- creating an org does nothing to existing or future commit metadata by itself. |
| **Commit identities not linked to his account (noreply address)** | GitHub's docs confirm the "Keep my email addresses private" setting makes future web-UI commits use a no-reply address automatically ([docs.github.com/.../setting-your-commit-email-address](https://docs.github.com/en/account-and-profile/setting-up-and-managing-your-personal-account-on-github/managing-email-preferences/setting-your-commit-email-address), checked 2026-12-30), and there's a separate setting to **block a `git push` from the command line if its most recent commit's author email isn't a private one on the account** ([docs.github.com/.../blocking-command-line-pushes](https://docs.github.com/en/account-and-profile/setting-up-and-managing-your-personal-account-on-github/managing-email-preferences/blocking-command-line-pushes-that-expose-your-personal-email-address), checked 2026-12-30). **Critically, both settings are forward-only**: GitHub's own docs state "Any commits you made prior to changing your commit email address are still associated with your previous email address" -- **turning on noreply-only settings does nothing to the 17 commits already in this repo's history.** They would need a history rewrite regardless (3.3). The exact noreply address format (commonly `ID+username@users.noreply.github.com`) **was not confirmed from a live doc fetch this task (404 on the reference page)** -- confirm on the account's own Settings > Emails page before using it in `git config`. |
| **A separate GitHub account** | **GitHub's Terms of Service, confirmed: "One person or legal entity may maintain no more than one free Account"** ([docs.github.com/.../github-terms-of-service](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service), checked 2026-12-30, Section B.3). A second **free** personal account is against GitHub's ToS. The ToS does permit one free *machine account* in addition to a free personal account, but only "for performing automated tasks" (e.g. a bot that runs Actions) -- not a general-purpose second identity to publish under. **A separate human-identity account would need to be a paid account, or this option should be dropped in favor of the free-org path (ii), which accomplishes the same "no personal username in the URL" goal without a ToS question.** |
| **Renaming his existing account** | Out of scope per the owner's own constraint (he will not). Noted for completeness only. |

### 3.3 Pre-launch "name scan" checklist

Run this before the **first** public push, not after:

1. **History:** `git log --format='%an <%ae>' | sort -u` -- confirm
   every author identity that will become public. If any should be
   scrubbed, rewrite history with `git filter-repo` (the actively
   maintained, GitHub-recommended tool -- NOT the older, officially
   deprecated `git filter-branch`, and NOT BFG unless you specifically
   need its speed on a huge repo, which this one isn't) **before the
   first push to any new public remote**, never after -- once pushed,
   old commits can be cached/forked/mirrored by others within minutes.
2. **File contents:** `git grep -il '<name>'`, `git grep -il
   '<email-local-part>'` across the full tracked tree (this task found
   zero hits -- re-run it yourself as a final check, since it's cheap
   and this doc's finding could go stale as the parallel pipeline/site
   work lands more files).
3. **`.git/config`:** never pushed, but check it if you ever hand a
   zip/tarball of the repo (including `.git/`) to anyone, or restore
   from a backup onto a shared machine.
4. **`pyproject.toml` / `package.json` author fields:** confirmed empty
   in both `pipeline/pyproject.toml` and `site/package.json` as of this
   check -- re-check after the parallel pipeline/site work lands, since
   either file could grow an `authors`/`author` field later.
5. **`LICENSE`:** none exists in this repo currently -- if one is added
   before a public launch, most open-source license templates have a
   "Copyright (c) <year> <name>" line; use the org name or a
   project name there, not a personal name, if staying anonymous
   matters.
6. **`http.py`'s `USER_AGENT`:** currently
   `"wingdex-fan-analytics/0.1 (+https://github.com/wingdex/wingdex;
   nightly fan analytics pipeline)"` -- a **placeholder URL that is not
   his real account or repo**, confirmed by reading the constant
   directly. Fine to leave as-is for now; **before going live
   (public or restricted-but-internet-reachable), point it at a URL
   that actually resolves** -- the org/project URL (option ii), not a
   personal one, keeps this consistent with the rest of this section.
7. **Built `dist/`:** `grep -rIl '<name>\|<email>' site/dist/` -- this
   project's `site/tests/` already runs
   `scripts/check-external-refs.mjs` as part of `npm test`, which scans
   for external references generally; a name-specific grep is a cheap
   addition to run once, by hand, before a public launch, not something
   this task is adding as permanent tooling.
8. **GitHub Actions logs:** `.github/workflows/nightly.yml` exists now
   (see `docs/PAGES-LAUNCH.md`) -- a workflow run's log output can
   itself leak things (environment dumps, checkout output showing the
   full clone URL) -- review one real run's log in the Actions UI
   before making the repo public, not just the code that
   produced it.

---

## 4. Hosting the job: `scripts/refresh.sh` review

(Reviewed only -- **not edited**, per the task's instructions.)

### 4.1 Does the atomic swap work with a chosen server?

`atomic_swap()` (refresh.sh) does a `mv` (rename) of three directories:
old `dist/` -> `dist.prev.incoming/`, `dist.staging/` -> `dist/`, then
`dist.prev.incoming/` -> `dist.prev/`. All three renames stay within
`site/`, so they're on one filesystem and atomic at the OS level (no
EXDEV risk here -- same reasoning as 1.2).

**Server-specific implications, by choice:**

- **A static file server that opens files per-request and doesn't cache
  file descriptors across requests** (Python's `http.server`, Caddy,
  nginx in its normal configuration) -- the rename is transparent: the
  next request after a swap simply opens the new `dist/index.html`.
  **No reload/restart needed.** This is the common case and the reason
  `refresh.sh`'s swap design works without coordinating with whatever
  serves `dist/`.
- **A server that holds an open file handle or directory handle across
  requests, or that was pointed at `dist/`'s *inode* rather than its
  path** (unusual, but worth naming since it's the one case that
  breaks): would keep serving the **old** content after a swap until
  restarted. Neither Caddy nor nginx do this in a default static-file
  config. **Not something this task tested live** (no server was left
  running unattended across a real refresh cycle) -- if you pick a
  less common server, confirm this once by touching a file in `dist/`
  and checking it's visible without a restart.
  - **A symlink-based alternative** (`dist` as a symlink to a versioned
    directory, swapped with `ln -sfn`) would be more robust against
    this specific failure mode than a `mv`-based rename, at the cost of
    extra complexity `refresh.sh` doesn't currently have. **Not a
    recommended change** given the chosen servers below don't need it --
    noted here only because the task asked about rename-vs-symlink
    explicitly.
- **Caching:** this doc's own serve test (1.4) found the file server
  used for testing sends no `Cache-Control` header. Whatever you deploy
  for real, set a `Cache-Control` that's short (or `no-cache`) for
  `index.html`/other page files so a browser or intermediate cache
  doesn't keep showing a pre-refresh page for longer than intended; the
  content-hashed `_astro/*` assets are safe to cache long/immutably,
  since their filenames change whenever their content does.

### 4.2 Are the nightly call caps sensible?

Cross-checked `config/refresh.json`'s `normal_max_calls`/
`catchup_max_calls` against `docs/DATA-SOURCES.md`'s own per-endpoint
call counts (section 1.5-1.11 for NHL, 2.1-2.16 for PWHL) and
`docs/OPERATIONS.md`'s "Call budget derivation" table, which already
derives these same numbers from the same evidence:

| League | Fixed overhead/run | Per new game | normal cap | catchup cap |
|---|---|---|---|---|
| NHL | ~28 (schedule 1 + peer refresh 19 + bio up to 8) | 3 (boxscore + play-by-play/shots + shift chart) | 60 | 150 |
| PWHL | ~8 (season+team+schedule 3 + peer refresh 2 + bio up to 3) | 3 (gamesummary + gameshifts + shot events) | 20 | 40 |

**These numbers check out against `docs/DATA-SOURCES.md`'s own observed
costs** -- 1.5's confirmed 19-call league-wide peer refresh (9+9
paginated + 1), 1.10.1/1.4/1.2's 3-call-per-game NHL breakdown, 2.6/2.7's
2-call PWHL peer refresh, 2.4/2.11.1/2.13's 3-call-per-game PWHL
breakdown -- nothing in the config contradicts the doc's own math, and
both normal caps (60, 20) comfortably cover the fixed overhead plus
several new games with real headroom for HTTP retries (which count
against the cap, per `http.py`). Both stay far under `http.py`'s
absolute `DEFAULT_MAX_CALLS_PER_RUN=300` backstop.

**One real-world data point worth flagging, not a config problem:**
`docs/DATA-SOURCES.md`'s own Phase 3 rollout log records a **62-call NHL
run** (against a 60-call authorized cap for that one-time backfill task,
owner-accepted after the fact) when backfilling shift data across many
games at once. The *nightly* caps (60/150) are sized for a
*normal single night's* new-game volume, not a backfill -- **this is
already the explicit purpose of `--catch-up`'s larger cap (150)**, and
the config's own comments say so. Nothing to change; just confirming
the caps' sizing logic holds up against a real historical case, not
just the documented math.

### 4.3 Is 04:30 local sensible? Sleep/reboot behavior

`docs/OPERATIONS.md` already documents this precisely (summarized, not
re-derived, per the task's instructions): a `launchd`
`StartCalendarInterval` job missed because the Mac was asleep **does**
run once the Mac wakes -- launchd remembers a missed calendar job.
launchd does **not** wake a sleeping Mac to run it on time. If the Mac
is reliably asleep at 04:30 every night, the refresh runs shortly after
it next wakes instead, and the existing `min_hours_between_refreshes`
gate (6h) keeps this from piling up multiple runs if the Mac wakes and
sleeps repeatedly before a human checks on it. 04:30 Eastern is a
reasonable choice for an NHL/PWHL site (games run late evening Eastern;
04:30 gives a comfortable buffer after even a West Coast late game
without colliding with the owner's likely waking hours) -- no change
recommended.

**If the Mac is the long-term host:** the sleep gap is a real, recurring
gap in freshness (a laptop that sleeps overnight may simply never catch
the 04:30 window on its own clock) -- this is the single strongest
functional argument for eventually moving the job (not necessarily the
whole site) to an always-on Pi/mini PC, independent of the
access-control questions in section 2.

### 4.4 How does the owner learn of failures?

Already built, per `docs/OPERATIONS.md`: `data/last-refresh.json` (the
machine-readable status file, per-league calls-used/cap/games-ingested/
fail_step), `logs/LAST-FAILURE.txt` (exists only when something's
currently broken, auto-removed on the next clean run -- a fast
"is anything wrong right now" check), and a local macOS notification via
`osascript` on any non-ok outcome. No network/email/webhook integration
exists or is planned, consistent with the project's no-secrets,
no-network-dependency-for-alerting stance.

**A tiny static status page, optionally added later:** feasible and
low-effort (render `data/last-refresh.json` as a one-page static HTML
fragment, written by `refresh.sh` itself or a follow-up step, served
from the same host behind the **same** access control as the main
site -- never a separately-exposed path) -- **not built, not
recommended as urgent**; the existing local-notification + status-file
combination already answers "did last night's run work" without a
phone needing network access to the host. Worth doing only once the
owner actually wants to check status away from the Mac itself.

### 4.5 Can it run on a Pi, or in Docker?

**Pi, native (no Docker):**

- **Python:** `pipeline/pyproject.toml` requires `>=3.12` -- confirmed
  current via `docs/ARCHITECTURE.md`'s own environment notes. Raspberry
  Pi OS (Bookworm, current as of this writing) ships Python 3.11 by
  default on some images and 3.12+ on others depending on exact image/
  update level -- **UNVERIFIED this task** (no Pi was available to test
  against; check `python3 --version` on the actual target Pi, or install
  3.12+ via `pyenv`/`uv python install`, which `uv` can do without a
  system package).
- **Node:** `docs/ARCHITECTURE.md` requires Node >=22.22.0. Raspberry Pi
  OS's default apt-provided Node is typically far older than this --
  **plan to install Node via `nvm` or the NodeSource ARM64 build**, not
  the distro package, on a Pi.
  **UNVERIFIED this task:** exact current Raspberry Pi OS default Node
  version (not tested against a live Pi).
- **RAM/disk:** this is a static-site build (Astro, no server-side
  rendering at runtime) plus a Python data pipeline making a few dozen
  HTTP calls a night -- modest by any Pi's standards (a Pi 4/5 with 2GB+
  RAM should have ample headroom; the heaviest moment is `astro build`
  itself, which is still a small site -- tens of pages, no images). **Not
  benchmarked on real Pi hardware this task.**
- `scripts/refresh.sh` itself is already Pi-compatible by design --
  `docs/OPERATIONS.md` explicitly documents it has no macOS/TTY
  assumptions outside the one launchd-specific section, and ships a
  ready `cron`/`systemd` example for Linux.

**Docker (one option, not required):** two containers, cleanly
separable along the project's own boundary:

1. **A one-shot "refresh" container** -- `pipeline/` + `site/` +
   `scripts/refresh.sh`, run on a schedule (the container's own cron, or
   the *host's* cron/systemd-timer invoking `docker run` or `docker
   compose run` against this image nightly) -- writes to a bind-mounted
   `data/` and `site/dist/` on the host (or a named volume shared with
   container 2) so the output survives the container exiting.
2. **A static-file-serving container** (nginx or Caddy, official
   images, tiny) -- mounts that same `dist/` volume read-only and just
   serves it continuously, restarted independently of container 1's
   schedule.

This split matches `refresh.sh`'s own atomic-swap contract cleanly
(container 1 does the swap on the shared volume; container 2 never
needs restarting across a swap, same reasoning as 4.1) and keeps the
"thing that makes outbound API calls" and "thing that's
network-reachable to serve pages" as genuinely separate processes/
images -- a reasonable security boundary on its own (see section 5).
**Not built or tested this task** (no Docker images were created or run)
-- a real next step if Docker is the owner's preference, not something
this discovery task produced.

---

## 5. Security checklist (per recommended design)

Applies to the Mac-today / Pi-later self-hosted design this doc
recommends in section 6 -- a LAN bind plus, if remote/invited access is
wanted, Tailscale or a Cloudflare Tunnel in front of it.

- **Bind addresses:** the static-file server should bind to the LAN
  interface (or `127.0.0.1` with Tailscale/cloudflared forwarding to it
  -- see section 6's setup plan) -- **never `0.0.0.0` on a host that also
  has a public IP or a port forwarded**, since that's the one
  combination that actually exposes it to the whole internet.
- **No port forwarding:** the whole point of Tailscale/Cloudflare Tunnel
  (2c/2d) is that neither needs an inbound port opened on the home
  router at all -- confirm the router's port-forwarding/DMZ/UPnP
  settings have nothing pointed at this host's serving port, both now
  and after any router firmware reset.
- **File permissions:** `data/` and `site/dist/` should be owned by (and
  only writable by) the non-root user that runs `refresh.sh` -- the
  script already refuses to run as root (`check_not_root`), so this is
  mostly "don't `sudo` it yourself, and don't run the serving process as
  root either" (a static file server has zero legitimate reason to run
  as root; both Caddy and nginx can bind even privileged ports as a
  non-root user via `setcap`/systemd's `AmbientCapabilities` if a port
  <1024 is ever wanted, without running the whole process as root).
- **Not root:** confirmed already enforced for the refresh job
  (`check_not_root`, exit code 3). Apply the same rule to whatever serves
  `dist/` -- run it as a dedicated low-privilege user/service account,
  not root, not your own login user if you can avoid it (a compromised
  static file server shouldn't have your full account's file access).
- **Patching:** macOS/Pi OS updates, Node/npm updates, and
  Tailscale/cloudflared binary updates are all separate update surfaces
  -- none of them are covered by this project's own tooling. Whatever
  scheduler runs `refresh.sh` nightly is a reasonable trigger to also
  periodically check `cloudflared update` / `tailscale update` /
  `brew upgrade` (roughly monthly, not nightly) rather than letting any
  of them drift indefinitely unpatched.
- **What a malicious device on the LAN could do (2a/2b, no
  Tailscale/Tunnel):** read every page and every published JSON file
  under `data/` the build embeds (none of it is secret -- it's public
  sports stats by design) -- there is genuinely nothing sensitive to
  steal from this site's own content. The real risk is **not data
  theft, it's impersonation/defacement-adjacent**: if the server has any
  writable path reachable from the network (it shouldn't, since it only
  serves static files) or if basic-auth credentials are weak/reused, a
  LAN attacker could pivot to using those credentials elsewhere. Keep
  the serving credential (if using 2b) unique to this project.
- **What a leaked invitation could do:** for Tailscale, a leaked
  tailnet-join link/key lets that person's device join the tailnet
  permanently until removed -- **revoke by removing the device from the
  tailnet in the Tailscale admin console**, not just by changing a
  password. For Cloudflare Access, a leaked one-time-PIN email link is
  single-use and short-lived by design; a leaked identity-provider
  session is revoked by that IdP's own session management, not
  Cloudflare's. For basic auth (2b), a leaked password is valid until
  changed -- **rotate the hash in the Caddyfile and restart the server**.
- **Revoking access:** Tailscale -- remove the device/user from the
  tailnet admin console. Cloudflare Access -- remove the person's email
  from the Access policy's allow list. Basic auth -- change the
  password. **None of these require touching this repo** (the
  credential/policy lives in Tailscale's or Cloudflare's dashboard, or
  the Caddyfile outside the repo -- see 2b) -- consistent with "no
  secrets in the repo."
- **Rollback:** `./scripts/refresh.sh --rollback` already exists and is
  the mechanism for a bad *data/site* build. It has nothing to do with
  access-control rollback (above) -- the two are independent: a bad
  refresh doesn't affect who can log in, and revoking a person's access
  doesn't touch `dist/`.
- **What is NOT protected, stated plainly:** none of these options
  protect against (1) a compromised invited person's own device after
  they've legitimately authenticated -- once someone's in, they're in,
  same as any shared-access system; (2) the Mac itself being
  compromised by something unrelated to this project (this project adds
  no new local attack surface beyond "a process listens on a LAN port,"
  but doesn't harden the Mac generally); (3) Cloudflare or Tailscale
  themselves being compromised or compelled to disclose traffic/identity
  data -- using either means trusting that vendor with metadata about
  who accesses the site and when, which 2a/2b (no third party at all)
  avoid entirely at the cost of being LAN-only.

---

## 6. Recommendation

| Option | Cost | Effort | Who can reach it | Protects against | Failure modes | GitHub exposure |
|---|---|---|---|---|---|---|
| **2a. LAN-only (Caddy, bound to LAN IP)** | $0 | Low | Anyone on the home Wi-Fi (incl. guest SSID, unless isolated) | Internet-wide access | Mac asleep = site down; IP can change without a DHCP reservation | None (no GitHub involvement at all) |
| **2b. LAN + basic auth** | $0 | Low | Same as 2a, but needs a password | A casual guest-device user on the same Wi-Fi | Same as 2a, plus: no lockout on repeated guesses | None |
| **2c. Cloudflare Tunnel + Access** | $0 (Zero Trust Free, <=50 users) | Medium (needs a domain) | Anyone you add to the Access policy, anywhere on the internet | Internet-wide access by anyone NOT on the allow list; LAN-location dependency | Tunnel daemon down = unreachable via Cloudflare; requires owning a domain | Only if the domain/org name chosen reveals it |
| **2d. Tailscale** | $0 (Personal, <=6 users) | Medium (everyone installs an app) | Only people added to the tailnet, on any network | Internet-wide access; no domain needed | Daemon/app not running on either end = unreachable; Funnel would make it fully public if ever misused | None |
| **2e. Vercel/Netlify password** | $20+/mo (Vercel Pro) or unverified (Netlify) | Low | Anyone with the password, from anywhere | Internet-wide access by the password-less | Real money, third-party hosting of the whole site | Depends on repo visibility if deployed via GitHub integration |
| **2f. GitHub Pages (public, later)** | $0 | Low | Literally anyone | Nothing -- fully public by design | None (that's the point, later) | Full: username in the URL unless using an org (section 3) |

**Recommendation: start with 2a (LAN-only) today, add 2d (Tailscale) as
soon as anyone outside the house needs access.** Reasoning:

- The owner's stated access need ("home Wi-Fi and/or a short invited
  list") is close to a textbook Tailscale use case, and its free tier
  (6 users) comfortably covers "a short list."
- Tailscale needs no domain and no third party sitting in the direct
  request path the way Cloudflare does (closer to the "no new party in
  the data path" feel of a pure LAN setup) -- a materially better fit
  than 2c unless the owner already wants a domain for other reasons
  (open question 7).
- 2c (Cloudflare) is the better choice **specifically if** the owner
  wants invited people to access the site **without installing
  anything** (just a link + an email OTP), which Tailscale cannot do --
  worth revisiting once "who needs access and how many" (open question
  7) is answered, since that's the actual deciding factor between 2c and
  2d, not cost (both are free at this scale).
- Keep the plain LAN bind (2a) running alongside Tailscale regardless --
  it costs nothing extra and means the site is still reachable from
  inside the house even if Tailscale's own infra has a bad day.

### Setup plan: LAN-only today + Tailscale for invited access

1. **Install a real static file server** (Caddy is simpler to configure
   for this than nginx):
   ```sh
   brew install caddy
   ```
2. **Create a Caddyfile** (outside the repo, e.g.
   `/usr/local/etc/Caddyfile` or `~/Caddyfile`) bound to the LAN
   interface only:
   ```
   :8080 {
     root * /Volumes/Earth/Code/wingdex/site/dist
     file_server
   }
   ```
   (Caddy's default bind is all interfaces on the port given; to
   restrict to the LAN address specifically, bind the explicit IP
   instead of a bare port, e.g. `192.168.1.50:8080` -- find the Mac's
   current LAN IP with `ipconfig getifaddr en0`, and set a DHCP
   reservation for it in the router so it doesn't change -- see open
   question on router model.)
3. **Run it as a background service**, not an interactive terminal:
   ```sh
   sudo caddy start --config ~/Caddyfile   # or: brew services start caddy
   ```
4. **Verify from a phone on the same Wi-Fi:** open
   `http://<mac-lan-ip-or-.local-name>:8080/` in the phone's browser --
   should load the site. From a phone on cellular (Wi-Fi off), the same
   URL **must fail to connect** (no response, not a 403 -- there's
   nothing to block it from reaching, it should simply be unreachable
   off the LAN) -- confirms no accidental port forwarding exists.
5. **Install Tailscale on the Mac:**
   ```sh
   brew install --cask tailscale
   ```
   Sign in (creates the tailnet on first use), then invite the small
   number of people via Tailscale's admin console (Settings > Users,
   or the sharing flow for a single shared node, depending on how many
   people and whether they need their own full tailnet access vs. just
   this one site).
6. **Each invited person installs the Tailscale app** on their phone/
   laptop and logs in with the invite.
7. **Point them at the Mac's Tailscale MagicDNS name**, e.g.
   `http://gimli-mac.<tailnet-name>.ts.net:8080/` -- reachable from
   their device on ANY network (home Wi-Fi, cellular, another Wi-Fi)
   once Tailscale's own app is running and connected, never otherwise.
8. **Verify from a phone on cellular, Tailscale app running and
   connected:** the MagicDNS URL should load the site. **With the
   Tailscale app disconnected/not running**, the same URL should fail --
   confirming access genuinely depends on being authenticated into the
   tailnet, not just "having the URL."
9. **Set up the nightly refresh scheduler** per `docs/OPERATIONS.md`
   (`./scripts/install-launchd.sh`) -- independent of the serving setup
   above; the atomic swap (section 4.1) means Caddy never needs
   restarting when `refresh.sh` updates `dist/`.
10. **Revoking access later:** remove the person/device from the
    Tailscale admin console -- no repo or server config change needed.

### Later, if public (GitHub Pages)

- Set `WINGDEX_BASE_PATH=/wingdex/` (or whatever the chosen repo name
  is) at build time -- see section 1.1; confirmed the site's own links/
  assets already handle this correctly.
- Decide the GitHub identity question (section 3) **before**, not after,
  the first public push -- a free organization with a neutral name
  sidesteps both the username-in-URL problem (3.2) and, if its member
  visibility is set to private, keeps the owner's personal account from
  being the obviously-attached identity.
- Run the full name-scan checklist (3.3), including a history rewrite if
  the existing 17 commits' author identities need scrubbing -- do this
  **before** the first push to the new public remote, never after.
- Flip the repo to public (or create it fresh, already public, under the
  org) only once both of the above are done.

---

## 7. Open questions (owner only)

1. **Mac vs. Pi:** is the Mac meant to be the long-term host, or is a
   Pi/mini PC already planned? (Affects whether the sleep-gap problem in
   4.3 is worth solving now vs. later.)
2. **Always-on:** does the Mac stay powered on and awake overnight
   today, or does it sleep? (Directly determines how often the 04:30
   job actually runs on schedule vs. catches up late.)
3. **Router model:** needed to give exact instructions for a DHCP
   reservation and to confirm whether the home network's guest SSID (if
   any) has client isolation enabled (2a).
4. **Desired hostname:** a preference between an mDNS `.local` name, a
   Tailscale MagicDNS name, or (if a domain is ever bought) a real
   subdomain -- affects which of section 2's options feels most natural
   day to day.
5. **Who needs access, and how many people:** the actual number and
   whether they're willing to install an app (Tailscale) vs. preferring
   a plain link (favors Cloudflare Access + a domain instead) is the
   single biggest factor in choosing between 2c and 2d -- this doc
   recommends 2d provisionally, but that recommendation flips if the
   answer is "more people than want to install anything."
6. **Are they on his Wi-Fi:** if every intended viewer is a household
   member or frequent in-person guest, 2a/2b alone may already be
   enough, and Tailscale/Cloudflare become unnecessary complexity.
7. **Will he buy a domain:** required for Cloudflare Access (2c) and for
   a "later, if public" custom domain on GitHub Pages; not required for
   Tailscale (2d) or plain LAN (2a/2b).
8. **Tolerance for invitees installing an app:** directly decides 2c vs.
   2d (see question 5) -- worth asking plainly rather than assuming.

---

## Verified against the current routes (coordinator, post-merge)

Run after both parallel tasks (the team-home-page/faceoffs pipeline work,
and this document itself) finished, directly against the real repo at
`/Volumes/Earth/Code/wingdex` -- not the snapshot section 1 used, since
both other tasks were done by then and the real repo was safe to build.

**Route-structure finding: unchanged this round.** The parallel task's
own final report states Task 3 (moving the player-leaders content to
`/leaders/`/`/clutch/leaders/` and building a new team-home page at `/`
and `/clutch/`) was explicitly **not attempted** this round -- only the
pipeline-side team-record data model was built (see `CLAUDE.md`'s
updated "Open items" for what landed). Confirmed independently, not just
taken on the other task's word:

```sh
cd site && npm run build
```

Built **59 pages**, identical count to the snapshot build section 1
already tested against. `find site/src/pages -type f` shows the same ten
route files as before (`index.astro`, `clutch/index.astro`,
`lines/index.astro`, `clutch/lines/index.astro`, `trending/index.astro`,
`clutch/trending/index.astro`, `players/index.astro`,
`players/[id].astro`, `clutch/players/index.astro`,
`clutch/players/[id].astro`) -- no `leaders/` directory exists yet,
either league.

```sh
cd site/dist && python3 -m http.server 8111 --bind 127.0.0.1 &
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/clutch/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/leaders/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/clutch/leaders/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/lines/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/clutch/lines/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/trending/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/clutch/trending/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/players/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/clutch/players/
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/players/8475279/   # one real NHL player
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/clutch/players/129/   # one real PWHL player
curl -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8111/does-not-exist/
kill %1   # stopped the server by its own pid once done
```

| Path | Status |
|---|---|
| `/` | 200 |
| `/clutch/` | 200 |
| `/leaders/` | **404** (confirms the route move hasn't happened yet) |
| `/clutch/leaders/` | **404** (same) |
| `/lines/` | 200 |
| `/clutch/lines/` | 200 |
| `/trending/` | 200 |
| `/clutch/trending/` | 200 |
| `/players/` | 200 |
| `/clutch/players/` | 200 |
| `/players/8475279/` (NHL player) | 200 |
| `/clutch/players/129/` (PWHL player) | 200 |
| `/does-not-exist/` | 404 |

Also confirmed: `cd pipeline && uv run pytest` (820 passed) and
`uv run ruff check .` (clean) both pass against the real, merged
pipeline code -- matching the parallel task's own report exactly,
independently re-run rather than taken on faith. The real on-disk
`data/nhl/det/` and `data/pwhl/det/` directories do **not** yet contain
a `team_record.json` -- the new schema/parsing code exists and is
tested (against fixtures and live-probed cached responses), but no full
`--source live` pipeline run has been done against the real `data/`
tree since it landed, so the site has nothing new to read yet and none
of this round's new capability flags (`team_standings`/`team_vitals`)
have changed what any page actually renders. Every finding in section 1
above (base path, CSP, trailing-slash 301, caching headers, the
`EXDEV`/staging-build note) is therefore confirmed to still apply
as-is, unchanged, to the real current site -- nothing in this round's
pipeline-only work touched `site/` at all.

**Net effect on this document's recommendations: none.** The access-
control, name-exposure, and job-scheduling sections above don't depend
on which routes exist -- they were already written to be route-agnostic
(no page-specific access rule was proposed anywhere in this doc), and
that holds up now that it's been checked against the real, current
build rather than inferred.
