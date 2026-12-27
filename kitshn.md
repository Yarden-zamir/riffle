# kitshn

This repository deploys with [kitshn v3](https://kitshn.yarden-zamir.com).

- `kitshn.recipe.ts` names the app and its deploys: a Compose app on a machine labelled `docker`.
- `.github/workflows/kitshn.yml` calls `kitshn-deploy.yml`. It signs in to kitshn with GitHub OIDC, so the repo needs no deploy secrets.
- A push to [the production branch](https://github.com/Yarden-zamir/riffle/tree/main) deploys `prod` at `riffle.yarden-zamir.com`. Each pull request deploys a private preview at `riffle-pr-<number>.yarden-zamir.com`, and kitshn removes it when the pull request closes.
- GitHub secrets and variables named `KITSHN_<NAME>` reach the app as `<NAME>`.

## This app

- Services: `app` (FastAPI and the built frontend) and `router` (Caddy on the kitshn socket, in the place of the KitSHn 1 host Caddy). `oauth2-proxy` runs too when `RIFFLE_AUTH_ENABLED` has a value.
- `app` keeps DuckDB at `/data/riffle.duckdb`, from `${KITSHN_DATA_DIR}/data`. Run one container with one Uvicorn worker only.
- Variables: `KITSHN_RIFFLE_AUTH_ENABLED`, `KITSHN_OAUTH2_PROXY_CLIENT_ID`, and optional `KITSHN_RIFFLE_PUBLIC_ORIGIN`, `KITSHN_RIFFLE_CORS_ORIGINS`.
- Secrets: `KITSHN_OAUTH2_PROXY_CLIENT_SECRET`, `KITSHN_OAUTH2_PROXY_COOKIE_SECRET` (URL-safe base64).
- Prod login needs `RIFFLE_AUTH_ENABLED=true` and the OAuth credentials. Leave it unset for a preview without login. Set no `COMPOSE_*` variable: kitshn refuses the deploy.
- Never use `kitshn rollback` for prod. The release starts without the variables and secrets of GitHub, so a release from before 27 December 2026 comes up without `oauth2-proxy`. Revert the commit on `main` instead, and keep the `scale` line of `oauth2-proxy`.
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

Kitshn backups are off globally as of 14 December 2026. The manual export works only while `app` runs and can open DuckDB.
The export gives no protection against disk loss. It stays indefinitely until another successful export replaces it or an operator removes it.
Keep it private. It contains every owner's data, shares and access records. Allow space for the live database and two copies.

### Restore a Kitshn snapshot

Once the administrator enables backups, use `kitshn op backup.run "{\"cardId\":\"$CARD\"}"`.
Check the result and mode with `kitshn op backup.list "{\"cardId\":\"$CARD\"}"`.
Kitshn copies the data folder, pauses Compose for the final pass, then resumes it. Requests wait during the pause.
If all containers are stopped, Kitshn copies once. There is no dump hook. A snapshot can include an older export or none.

1. Block traffic and outbound feed requests before recovery. Keep an independent record of deletions and revocations since the snapshot.
2. In Backups, choose a successful `two-pass` snapshot. Use a `live` snapshot only if all containers were stopped throughout the backup.
3. Choose **Restore…** and confirm. Kitshn saves the current state and replaces all recorded paths, including the `data` folder. Keep `data/riffle.duckdb` and any `data/riffle.duckdb.wal` from that same snapshot together.
4. Kitshn starts Compose automatically after the swap, even if the app was stopped. DuckDB replays its log. The hourly refresh loop starts too. Kitshn never promotes the export.
5. Check health, login, profiles and saved notes privately. Reapply later deletions, share withdrawals and agent token revocations before you allow traffic or feed requests.

If the snapshot used a `dump` hook, the database and log can disagree.
Keep that snapshot offline. Use only a verified export from it. If startup fails, keep traffic blocked and stop `app` before inspection.

### Promote a manual export

1. Block traffic and outbound fetches. Stop `app` and confirm that no process owns DuckDB. Do not run `export` over your recovery copy.
2. Check the copy's date. Open `riffle.backup.duckdb` read-only with the app's DuckDB version. Check the expected profiles, sources and changes. Reject a corrupt or incomplete copy.
3. In `${KITSHN_DATA_DIR}/data`, move `riffle.duckdb` and any `riffle.duckdb.wal` together to a separate private directory. Leave no old WAL at the destination.
4. Copy the verified export to `riffle.duckdb` without a WAL. Preserve ownership and permissions. Start `app` and repeat the private checks and reconciliation above.

If no valid copy exists, keep the originals and recover an earlier snapshot. Remove obsolete private copies after recovery.
