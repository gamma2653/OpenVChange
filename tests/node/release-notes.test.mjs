// scripts/release-notes.mjs takes one version's section out of CHANGELOG.md for the
// GitHub release. `npm test` runs these tests.

import assert from "node:assert/strict";
import { test } from "node:test";

import { sandbox } from "./sandbox.mjs";

// As Changesets writes it.
const CHANGELOG = [
  "# openvchange",
  "",
  "## 0.3.0",
  "",
  "### Minor Changes",
  "",
  "- abc1234: Add a thing.",
  "",
  "### Patch Changes",
  "",
  "- def5678: Fix a thing.",
  "",
  "## 0.3.0-beta.1",
  "",
  "- 1111111: Try a thing.",
  "",
  "## 0.2.0",
  "",
  "- 2222222: An older thing.",
  "",
].join("\n");

const NOTES_0_3_0 = "### Minor Changes\n\n- abc1234: Add a thing.\n\n### Patch Changes\n\n- def5678: Fix a thing.\n";

const notes = (t, changelog = CHANGELOG) =>
  sandbox(t, "release-notes.mjs", changelog === null ? {} : { "CHANGELOG.md": changelog });

test("without a version it says how to use it", (t) => {
  const result = notes(t).run();
  assert.equal(result.code, 1);
  assert.equal(result.stderr, "usage: node scripts/release-notes.mjs <version> [output-file]\n");
});

test("it prints the section of the version, up to the next version", (t) => {
  const result = notes(t).run("0.3.0");
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.stdout, NOTES_0_3_0);
});

test("a version must match its heading exactly", (t) => {
  // 0.3.0 does not take 0.3.0-beta.1's section, nor the other way round.
  assert.equal(notes(t).run("0.3.0-beta.1").stdout, "- 1111111: Try a thing.\n");
});

test("the last section runs to the end of the file", (t) => {
  assert.equal(notes(t).run("0.2.0").stdout, "- 2222222: An older thing.\n");
});

test("a version the changelog does not have gets a line of its own", (t) => {
  assert.equal(notes(t).run("9.9.9").stdout, "Release v9.9.9.\n");
});

test("a section with nothing in it gets that line too", (t) => {
  const changelog = CHANGELOG.replace("## 0.3.0\n", "## 0.4.0\n\n## 0.3.0\n");
  assert.equal(notes(t, changelog).run("0.4.0").stdout, "Release v0.4.0.\n");
});

test("without a changelog every version gets that line", (t) => {
  const result = notes(t, null).run("0.3.0");
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.stdout, "Release v0.3.0.\n");
});

test("a changelog with Windows line endings gives the same notes", (t) => {
  assert.equal(notes(t, CHANGELOG.replaceAll("\n", "\r\n")).run("0.3.0").stdout, NOTES_0_3_0);
});

test("spaces after a heading do not hide it", (t) => {
  assert.equal(notes(t, CHANGELOG.replace("## 0.2.0\n", "## 0.2.0   \n")).run("0.2.0").stdout, "- 2222222: An older thing.\n");
});

test("with an output file it writes the notes there", (t) => {
  const p = notes(t);
  const result = p.run("0.3.0", "release-notes.md");
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.stdout, "Wrote release notes for 0.3.0 to release-notes.md\n");
  assert.equal(p.read("release-notes.md"), NOTES_0_3_0);
});
