import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptPath = fileURLToPath(import.meta.url);

function findRepoRoot(startDir) {
  let cursor = startDir;
  while (true) {
    const candidate = path.join(cursor, "VERSION");
    if (fs.existsSync(candidate)) {
      return cursor;
    }
    const parent = path.dirname(cursor);
    if (parent === cursor) {
      if (fs.existsSync("/VERSION")) {
        return "/";
      }
      throw new Error("VERSION file not found");
    }
    cursor = parent;
  }
}

function writeFileAtomically(filePath, content) {
  const tempPath = `${filePath}.tmp-${process.pid}-${Date.now()}`;
  fs.writeFileSync(tempPath, content);
  fs.renameSync(tempPath, filePath);
}

function writeIfChanged(filePath, content) {
  if (fs.existsSync(filePath) && fs.readFileSync(filePath, "utf8") === content) {
    return;
  }
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  writeFileAtomically(filePath, content);
}

function replaceIfFileExists(filePath, replacements) {
  if (!fs.existsSync(filePath)) {
    return;
  }
  let content = fs.readFileSync(filePath, "utf8");
  for (const [pattern, replacement] of replacements) {
    content = content.replace(pattern, replacement);
  }
  writeFileAtomically(filePath, content);
}

const repoRoot = findRepoRoot(path.dirname(scriptPath));
const version = fs.readFileSync(path.join(repoRoot, "VERSION"), "utf8").trim();
const webRoot = path.join(repoRoot, "apps", "web");

writeIfChanged(
  path.join(webRoot, "src", "lib", "generatedVersion.ts"),
  `export const generatedVersion = "${version}";\n`,
);

const packagePath = path.join(webRoot, "package.json");
if (fs.existsSync(packagePath)) {
  const packageJson = JSON.parse(fs.readFileSync(packagePath, "utf8"));
  packageJson.version = version;
  writeIfChanged(packagePath, `${JSON.stringify(packageJson, null, 2)}\n`);
}

const packageLockPath = path.join(webRoot, "package-lock.json");
if (fs.existsSync(packageLockPath)) {
  const packageLock = JSON.parse(fs.readFileSync(packageLockPath, "utf8"));
  packageLock.version = version;
  if (packageLock.packages?.[""]) {
    packageLock.packages[""].version = version;
  }
  writeIfChanged(packageLockPath, `${JSON.stringify(packageLock, null, 2)}\n`);
}

replaceIfFileExists(path.join(repoRoot, "apps", "api", "pyproject.toml"), [
  [/^version = ".*"$/m, `version = "${version}"`],
]);
