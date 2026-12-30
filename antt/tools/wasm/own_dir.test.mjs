// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

// node --test tools/wasm/own_dir.test.mjs
import assert from "node:assert";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { newFile, ownDir } from "./own_dir.mjs";

test("a cache folder that others can write, or a link, is refused", { skip: process.platform === "win32" }, () => {
  const top = fs.mkdtempSync(path.join(os.tmpdir(), "own-dir-"));
  const at = path.join(top, "cache");
  assert.strictEqual(ownDir(at), at);
  assert.strictEqual(fs.statSync(at).mode & 0o777, 0o700);
  assert.strictEqual(ownDir(at), at);
  fs.chmodSync(at, 0o777);
  assert.throws(() => ownDir(at), /alone/);
  fs.symlinkSync(top, path.join(top, "link"));
  assert.throws(() => ownDir(path.join(top, "link")), /alone/);
  fs.rmSync(top, { recursive: true });
});

test("a new file is not written over one that is there, nor through a link", { skip: process.platform === "win32" }, () => {
  const top = fs.mkdtempSync(path.join(os.tmpdir(), "own-file-"));
  fs.writeFileSync(path.join(top, "kept"), "kept");
  fs.symlinkSync(path.join(top, "kept"), path.join(top, "link"));
  assert.throws(() => newFile(path.join(top, "link")), /EEXIST/);
  assert.throws(() => newFile(path.join(top, "kept")), /EEXIST/);
  assert.strictEqual(fs.readFileSync(path.join(top, "kept"), "utf8"), "kept");
  fs.closeSync(newFile(path.join(top, "new")));
  fs.rmSync(top, { recursive: true });
});
