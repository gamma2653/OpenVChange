// Runs one of the scripts in scripts/ on files of a test's own.
//
// The scripts find the repository relative to themselves (`new URL("../",
// import.meta.url)`), so each test copies the script into a new temporary folder
// laid out the same way, with the files it needs, and runs it there with the folder
// as its working directory. The real package.json, pyproject.toml and CHANGELOG.md
// are never read or written.

import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const scripts = fileURLToPath(new URL("../../scripts/", import.meta.url));

/**
 * A temporary repository holding `scripts/<script>` and `files` ({ path: text }).
 * It is removed when the test `t` ends.
 */
export function sandbox(t, script, files = {}) {
  const root = mkdtempSync(join(tmpdir(), "openvchange-scripts-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));

  const path = (name) => join(root, ...name.split("/"));
  const write = (name, text) => {
    mkdirSync(dirname(path(name)), { recursive: true });
    writeFileSync(path(name), text);
  };

  write(`scripts/${script}`, readFileSync(join(scripts, script)));
  for (const [name, text] of Object.entries(files)) write(name, text);

  return {
    /** Runs the script with `args`, and gives its exit code and output. */
    run(...args) {
      const result = spawnSync(process.execPath, [path(`scripts/${script}`), ...args], {
        cwd: root,
        encoding: "utf8",
      });
      if (result.error) throw result.error;
      return { code: result.status, stdout: result.stdout, stderr: result.stderr };
    },
    read: (name) => readFileSync(path(name), "utf8"),
    exists: (name) => existsSync(path(name)),
    /** The text of every file the sandbox was made with, to show that none changed. */
    snapshot: () => Object.fromEntries(Object.keys(files).map((name) => [name, readFileSync(path(name), "utf8")])),
  };
}
