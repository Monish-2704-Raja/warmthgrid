import { rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

/** Per-run file holding enrolled TOTP secrets of the throwaway e2e accounts (never real users). */
export const STATE_FILE = join(tmpdir(), "warmthgrid-e2e-state.json");

export default function globalSetup() {
  rmSync(STATE_FILE, { force: true }); // the API server is fresh each run, so enrolments are too
}
