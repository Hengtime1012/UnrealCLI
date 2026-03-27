#!/usr/bin/env tsx
import { readFileSync } from "fs";
import { resolve, dirname } from "path";
import { fileURLToPath } from "url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(__dirname, "../..");

// Load registry
const registryPath = resolve(repoRoot, "generated-registry.json");
const registry = JSON.parse(readFileSync(registryPath, "utf-8"));
const commandCount = Object.keys(registry).length;

// Count per domain
const domains: Record<string, number> = {};
for (const key of Object.keys(registry)) {
  const domain = key.split(".")[0];
  domains[domain] = (domains[domain] || 0) + 1;
}

console.log(`Registry: ${commandCount} commands across ${Object.keys(domains).length} domains`);
for (const [d, c] of Object.entries(domains).sort((a, b) => b[1] - a[1])) {
  console.log(`  ${d}: ${c}`);
}

// Check CLAUDE.md
const claudeMd = readFileSync(resolve(repoRoot, "CLAUDE.md"), "utf-8");
const match = claudeMd.match(/(\d+) command definitions/);
if (!match) {
  console.error("ERROR: Could not find command count in CLAUDE.md");
  process.exit(1);
}

const docCount = parseInt(match[1]);
if (docCount !== commandCount) {
  console.error(`ERROR: CLAUDE.md says ${docCount} commands but registry has ${commandCount}`);
  process.exit(1);
}

console.log(`\nValidation passed: docs match registry (${commandCount} commands)`);
