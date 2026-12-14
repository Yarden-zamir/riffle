# kitshn

This repository deploys with [kitshn v3](https://kitshn.yarden-zamir.com).

- `kitshn.recipe.ts` names the app and its deploys: a Compose app on a machine labelled `docker`.
- `.github/workflows/kitshn.yml` calls `kitshn-deploy.yml`. It signs in to kitshn with GitHub OIDC, so the repo needs no deploy secrets.
- A push to [the production branch](https://github.com/Yarden-zamir/riffle/tree/main) deploys `prod` at `riffle.yarden-zamir.com`. Each pull request deploys a private preview at `riffle-pr-<number>.yarden-zamir.com`, and kitshn removes it when the pull request closes.
- GitHub secrets and variables named `KITSHN_<NAME>` reach the app as `<NAME>`.

## This app

- Services: `app` (FastAPI and the built frontend) and `router` (Caddy on the kitshn socket, in the place of the KitSHn 1 host Caddy). The `github-auth` Compose profile adds `oauth2-proxy`.
- `app` keeps DuckDB at `/data/riffle.duckdb`, from `${KITSHN_DATA_DIR}/data`. Run one container with one Uvicorn worker only.
- Variables: `KITSHN_COMPOSE_PROFILES`, `KITSHN_RIFFLE_AUTH_ENABLED`, `KITSHN_OAUTH2_PROXY_CLIENT_ID`, and optional `KITSHN_RIFFLE_PUBLIC_ORIGIN`, `KITSHN_RIFFLE_CORS_ORIGINS`.
- Secrets: `KITSHN_OAUTH2_PROXY_CLIENT_SECRET`, `KITSHN_OAUTH2_PROXY_COOKIE_SECRET` (URL-safe base64).
- Prod login needs both `COMPOSE_PROFILES=github-auth` and `RIFFLE_AUTH_ENABLED=true`. Previews run without login by default.
- Sign-in uses the GitHub App `riffle-yarden-zamir`, made through the manifest flow. Its callback URL is `https://riffle.yarden-zamir.com/auth/callback`, and it has the account permission Email addresses: read, which oauth2-proxy needs.
- Turn off "Expire user authorization tokens" in the GitHub App settings. The proxy never refreshes a token (`--cookie-refresh=0`), and the app checks each token against GitHub `/user`. With expiring tokens, readers sign in again after 8 hours.
- `changelorg.yarden-zamir.com`, the old name, is a kitshn redirect address of this card: a 308 to the same path on `riffle.yarden-zamir.com`.
- The proxy session cookie lasts 30 days. The router removes client `Authorization` headers only on `/auth/*`, so agent tokens reach the app and never reach oauth2-proxy.
- Agent approval needs GitHub sign-in. A preview without login cannot approve agents.
- The news site syncs reader state from the browser. It has two hosts, `https://news.yarden-zamir.com` and `https://the-riffle.yarden-zamir.com`. `compose.yml` puts both in the default of `RIFFLE_CORS_ORIGINS`, and lets oauth2-proxy redirect to them (`--whitelist-domain`). A `KITSHN_RIFFLE_CORS_ORIGINS` value replaces that default, so it must list both news origins too.

## Operations

Set `CARD` to the Riffle card ID. Before deployment, compare its Actions with the recipe and check `kitshn op actions.schedules "{\"cardId\":\"$CARD\"}"`.
A Compose deployment replaces the entire Action list. Include any extra Actions and schedules that you need in the recipe first.

These manual Actions require `control`. They contact the one Uvicorn worker through a private socket inside `app`.

```sh
kitshn do "$CARD" status
kitshn do "$CARD" refresh window=7d
kitshn do "$CARD" export
```

- `status` reports refresh activity, timestamps, failure state and the source error count. It omits source names and error details.
- `refresh` fetches enabled sources for every owner. Choose `1d`, `7d` or `30d`. An overlap or any source error fails the command. Successful source updates stay in the database. The hourly task still fetches 30 days. If the command disconnects, check status before another attempt.
- `export` replaces `/data/riffle.backup.duckdb` with a complete database copy. The worker holds its store lock while it checkpoints and copies the file. The previous copy stays in place until the new one is complete.

## Recovery

Confirm that the administrator enabled Kitshn backups. Allow disk space for the live database, the previous copy and a new copy.
Kitshn calls the export before it backs up the data folder. A local export alone gives no off-machine protection.
Start a backup with `kitshn op backup.run "{\"cardId\":\"$CARD\"}"`. Check for success with `kitshn op backup.list "{\"cardId\":\"$CARD\"}"`.

For backups from this recipe, recover from the complete export. Older backups can lack that file.

1. Block public traffic before a restore. Kitshn restarts the services after it restores the `data` path.
2. Stop `app`. Keep the restored database and any WAL together in a separate private directory.
3. Copy `${KITSHN_DATA_DIR}/data/riffle.backup.duckdb` to `${KITSHN_DATA_DIR}/data/riffle.duckdb`. Preserve file ownership and permissions. The live file can change during a backup. Kitshn does not promote the export on restore.
4. Start `app` and check health, login, profiles and saved notes. Reconcile later deletions, share withdrawals and token revocations before you reopen traffic.
