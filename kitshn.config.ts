import { defineApp } from "kitshn";

// kitshn v3: a Compose app on a machine labelled "docker", open to everyone through its Room on the map. Pull request
// previews stay private. Its GitHub login stays inside the app (oauth2-proxy); the router service takes the place of
// the KitSHn 1 host Caddy.
export default defineApp({
  compose: { file: "compose.yml", hostname: "riffle.yarden-zamir.com", runsOn: ["docker"] },
  previews: { hostname: "riffle-pr-{pr}.yarden-zamir.com" },
});
