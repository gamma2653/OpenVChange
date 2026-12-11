// scripts/sync-version.mjs copies the version in package.json into pyproject.toml,
// openvchange/__init__.py and package-lock.json, or with --check fails when one of
// them differs. `npm test` runs these tests.

import assert from "node:assert/strict";
import { test } from "node:test";

import { sandbox } from "./sandbox.mjs";

const packageJson = (version) => `${JSON.stringify({ name: "openvchange", version, private: true }, null, 2)}\n`;

const pyproject = (version) =>
  `[tool.poetry]\nname = "openvchange"\nversion = "${version}"\ndescription = ""\n\n` +
  `[tool.poetry.dependencies]\npython = ">=3.10,<3.15"\n`;

const init = (version) => `"""OpenVChange - Virtual audio input with filters."""\n\n__version__ = "${version}"\n`;

const lock = (version, rootVersion = version) =>
  `${JSON.stringify(
    {
      name: "openvchange",
      version,
      lockfileVersion: 3,
      requires: true,
      packages: { "": { name: "openvchange", version: rootVersion } },
    },
    null,
    2,
  )}\n`;

// A project whose package.json has 1.2.3, with each other file as given. A lock of
// null leaves package-lock.json out.
function project(t, { python = pyproject("1.2.3"), app = init("1.2.3"), packageLock = lock("1.2.3") } = {}) {
  const files = { "package.json": packageJson("1.2.3"), "pyproject.toml": python, "openvchange/__init__.py": app };
  if (packageLock !== null) files["package-lock.json"] = packageLock;
  return sandbox(t, "sync-version.mjs", files);
}

test("--check passes when every file has the version of package.json", (t) => {
  const p = project(t);
  const result = p.run("--check");
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.stdout, "Versions are in step at 1.2.3\n");
  assert.equal(result.stderr, "");
});

test("--check names each file that is out of step, and changes nothing", (t) => {
  const p = project(t, { python: pyproject("1.0.0"), app: init("1.1.0"), packageLock: lock("1.0.0", "1.0.1") });
  const before = p.snapshot();

  const result = p.run("--check");
  assert.equal(result.code, 1);
  assert.equal(
    result.stderr,
    [
      "Version mismatch: package.json has 1.2.3, but:",
      "  - pyproject.toml has 1.0.0",
      "  - openvchange/__init__.py has 1.1.0",
      "  - package-lock.json has 1.0.0 and 1.0.1",
      "Run `node scripts/sync-version.mjs` to fix.",
      "",
    ].join("\n"),
  );
  assert.deepEqual(p.snapshot(), before);
});

test("a lock file whose two versions agree is named once", (t) => {
  const p = project(t, { packageLock: lock("1.0.0") });
  const result = p.run("--check");
  assert.equal(result.code, 1);
  assert.match(result.stderr, /^ {2}- package-lock\.json has 1\.0\.0$/m);
});

test("writing copies the version into every file", (t) => {
  const p = project(t, { python: pyproject("1.0.0"), app: init("1.0.0"), packageLock: lock("1.0.0") });

  const result = p.run();
  assert.equal(result.code, 0, result.stderr);
  assert.equal(
    result.stdout,
    "Synced version 1.2.3 (was: pyproject.toml has 1.0.0; openvchange/__init__.py has 1.0.0; " +
      "package-lock.json has 1.0.0)\n",
  );
  assert.equal(p.read("pyproject.toml"), pyproject("1.2.3"));
  assert.equal(p.read("openvchange/__init__.py"), init("1.2.3"));
  assert.equal(p.read("package-lock.json"), lock("1.2.3"));
  assert.equal(p.read("package.json"), packageJson("1.2.3"));

  assert.equal(p.run("--check").code, 0);
});

test("writing changes only the version line of [tool.poetry], line endings included", (t) => {
  const text = [
    "# Packaging",
    "[tool.other]",
    'version = "9.9.9"',
    "",
    "[tool.poetry]  # the app",
    'name = "openvchange"',
    "version = '1.0.0'  # written by sync-version",
    "",
    "[tool.poetry.dependencies]",
    'python = ">=3.10,<3.15"',
    "",
  ].join("\r\n");
  const p = project(t, { python: text });

  const checked = p.run("--check");
  assert.equal(checked.code, 1);
  assert.match(checked.stderr, /pyproject\.toml has 1\.0\.0/);

  assert.equal(p.run().code, 0);
  assert.equal(p.read("pyproject.toml"), text.replace("'1.0.0'", "'1.2.3'"));
});

test("[project] holds the version when there is no [tool.poetry]", (t) => {
  const p = project(t, { python: '[project]\nname = "openvchange"\nversion = "1.0.0"\n' });
  assert.equal(p.run().code, 0);
  assert.equal(p.read("pyproject.toml"), '[project]\nname = "openvchange"\nversion = "1.2.3"\n');
});

test("a version under another table is not taken for the project's", (t) => {
  const p = project(t, { python: '[tool.other]\nversion = "1.0.0"\n' });
  const before = p.snapshot();
  for (const args of [["--check"], []]) {
    const result = p.run(...args);
    assert.equal(result.code, 1);
    assert.equal(result.stderr, "sync-version: no version field found in pyproject.toml\n");
  }
  assert.deepEqual(p.snapshot(), before);
});

test("__init__.py without __version__ is an error", (t) => {
  const p = project(t, { app: '"""OpenVChange."""\n' });
  const result = p.run();
  assert.equal(result.code, 1);
  assert.equal(result.stderr, "sync-version: no __version__ found in openvchange/__init__.py\n");
});

test("package-lock.json is optional", (t) => {
  const p = project(t, { python: pyproject("1.0.0"), packageLock: null });
  assert.equal(p.run().code, 0);
  assert.equal(p.read("pyproject.toml"), pyproject("1.2.3"));
  assert.equal(p.exists("package-lock.json"), false);
  assert.equal(p.run("--check").code, 0);
});

test("a lock file without a root package entry gets only its own version", (t) => {
  const p = project(t, { packageLock: `${JSON.stringify({ name: "openvchange", version: "1.0.0" }, null, 2)}\n` });
  assert.equal(p.run().code, 0);
  const written = JSON.parse(p.read("package-lock.json"));
  assert.deepEqual(written, { name: "openvchange", version: "1.2.3" });
});

test("nothing is written when everything is in step", (t) => {
  // Formatted unlike JSON.stringify would write it, so a rewrite would show.
  const p = project(t, { packageLock: '{"name":"openvchange","version":"1.2.3","packages":{"":{"version":"1.2.3"}}}' });
  const before = p.snapshot();
  const result = p.run();
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.stdout, "Version 1.2.3 already in step\n");
  assert.deepEqual(p.snapshot(), before);
});
