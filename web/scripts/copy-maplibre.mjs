// MapLibre 6 runs its worker as an ES module that must be served as a static file.
import { copyFileSync, mkdirSync } from "node:fs";
const out = "public/maplibre";
mkdirSync(out, { recursive: true });
for (const f of ["maplibre-gl-worker.mjs", "maplibre-gl-shared.mjs"]) copyFileSync(`node_modules/maplibre-gl/dist/${f}`, `${out}/${f}`);
