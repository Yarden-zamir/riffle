import { action, compose, defineApp, param } from "kitshn";

const ops = ["/app/.venv/bin/python", "-m", "riffle.operations"];
const dump = [...ops, "export"];

// kitshn v3: a Compose app on a machine labelled "docker", open to everyone through its Room on the map. Pull request
// previews stay private. Its GitHub login stays inside the app (oauth2-proxy); the router service takes the place of
// the KitSHn 1 host Caddy.
export default defineApp(
  compose({
    previews: true,
    backup: { service: "app", dump },
    actions: {
      status: action({
        title: "Show refresh status",
        level: "control",
        service: "app",
        run: () => [...ops, "status"],
      }),
      refresh: action({
        title: "Refresh all enabled sources",
        level: "control",
        service: "app",
        params: { window: param.oneOf(["1d", "7d", "30d"]) },
        run: ({ window }) => [...ops, "refresh", `${window}`],
        timeoutMs: 3600000,
      }),
      export: action({
        title: "Export a DuckDB recovery copy",
        level: "control",
        service: "app",
        run: () => dump,
      }),
    },
  }),
);
