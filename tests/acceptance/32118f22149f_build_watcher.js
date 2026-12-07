#!/usr/bin/env node
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
// M1-M3: index.html is a shell over webui/assets/app/. Read the page plus its
// assets as one source string (same contract as _read_spa()).
function readAssets(pageRel, prefixes) {
  const root = path.join(__dirname, "../..");
  const page = fs.readFileSync(path.join(root, pageRel), "utf8");
  const parts = [page];
  for (const m of page.matchAll(/<(?:script src|link rel="stylesheet" href)="(\/assets\/[^"]+)"/g)) {
    const rel = m[1];
    if (!prefixes.some(p => rel.startsWith(p))) continue;
    parts.push(fs.readFileSync(path.join(root, "webui", rel.slice(1)), "utf8"));
  }
  return parts.join("\n");
}
const html = readAssets("webui/index.html", ["/assets/app/"]);
const begin = html.indexOf("function _startBuildWatch()");
const end = html.indexOf("\nfunction connectFeed()", begin);
assert.ok(begin >= 0 && end > begin, "idempotent build watcher is missing");

let polls = 0, timers = 0;
const chip = { hidden: true };
const make = new Function("$", "api", "setInterval", "location",
  "let _buildWatchStarted = false;\n" + html.slice(begin, end) +
  "\nreturn _startBuildWatch;");
const start = make(() => chip, async () => { polls++; return {build: "one"}; },
  () => { timers++; }, {reload() {}});
start(); start(); start();
assert.equal(polls, 1, "reconnecting must not repeat the initial poll");
assert.equal(timers, 1, "reconnecting must not install multiple timers");
console.log("PASS build watcher starts only once");
