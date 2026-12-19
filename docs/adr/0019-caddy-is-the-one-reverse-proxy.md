# ADR 0019: Caddy is the one reverse proxy for self-host and hosted

- Status: accepted
- Date: 2026-12-17
- Issues: [#64](https://github.com/itskeKs/verwalino/issues/64) (owner decision of 2026-11-13)

## Context

Two reverse proxies were maintained: Traefik in the owner's local stack (`docker-compose.prod.yml`) and Caddy in
the portable install (`infra/Caddyfile`, `infra/docker-compose.yml`). An external review suggested Traefik as the
simpler choice, and the issue recommended it, with the Caddyfile's headers, body limits and timeouts to be ported.
Two proxies mean two TLS setups and two sets of headers, limits and timeouts, kept equal by hand. By now the hosted
server runs Caddy too: the hosted-proxy overlay (`infra/docker-compose.hosted-proxy.yml`) layers on the installer's
compose file, and its wrapper `infra/Caddyfile.hosted` imports the installer's Caddyfile as `Caddyfile.production`.

## Decision

Caddy is the one reverse proxy for self-host and hosted (owner decision of 2026-11-13: no longer an open question).
Traefik stays only in `docker-compose.prod.yml`, the owner's local stack that DEPLOY.md lists as retained; the
file's own header says it joins the host's existing Traefik network and manages no proxy itself.

- **One file, not two.** Hosted production mounts `infra/Caddyfile` itself, read-only, so the headers (HSTS,
  `nosniff`, `X-Frame-Options`, `Referrer-Policy`, the CSP, no `Server`), the 30 MB `request_body` limit and the
  `reverse_proxy app:8000` line exist once. Nothing is ported or copied.
- **Staging is the only second app site block.** `infra/Caddyfile.staging` repeats the header block and body limit,
  adds `X-Robots-Tag` and a `/robots.txt` handler, and proxies to `staging-app:8000`.
  `StagingLayoutTests` in `scripts/test-server-deploy.py` (part of `make test-installer`) holds it equivalent:
  `test_hosted_production_site_is_the_installers_caddyfile_itself` fails when hosted production stops mounting the
  installer's file. `test_staging_site_is_the_installers_site_block_plus_its_robots_rules` compares the whole
  staging site block with the installer's, matchers and nested blocks included, and allows exactly those three
  additions, so a header, body limit or proxy option that only one of them has fails.
  `test_no_hosted_caddyfile_changes_the_proxy_timeouts` fails when the wrapper does more than import the three
  snippets or when an `infra/Caddyfile*` sets a timeout, a transport, a `servers` block or global options: both
  app sites run with Caddy's default timeouts.
- **`infra/Caddyfile.site` is not part of the header and limit equivalence.** It serves the static website, not the app.
- **Why Caddy.** HTTPS comes automatically from one short file, which `caddy validate` checks in an isolated
  container before a release touches the running proxy (`scripts/deploy-server.sh`, the CI step guarded by
  `test_ci_validates_the_full_hosted_caddy_wrapper_with_the_required_capability`). Moving to Traefik would
  rewrite the installer, its contract tests and the hosted overlay for no difference a user sees. One small
  container fits the weight budget of a shared 12 GB server.

## Consequences

- A new app-facing site block keeps the headers and the body limit of `infra/Caddyfile`; the test guards the
  staging block, and a further block extends the test.
- The Traefik stack has a router for `/api/auth/login` with a rate-limit middleware (average 5 per minute, burst
  5). The stock Caddy configuration has none; DEPLOY.md says it relies on the application's persistent login
  limiter and does not replicate that middleware. This ADR leaves it so.
- The running production instance's proxy is not changed by this decision.
