import { cp, mkdir, rm, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(scriptDir, "..");
const nextDir = path.join(projectRoot, ".next");
const standaloneDir = path.join(nextDir, "standalone");

async function copyIfExists(sourcePath, destinationPath) {
  try {
    await stat(sourcePath);
  } catch {
    return false;
  }

  await rm(destinationPath, { force: true, recursive: true });
  await mkdir(path.dirname(destinationPath), { recursive: true });
  await cp(sourcePath, destinationPath, { force: true, recursive: true });
  return true;
}

await copyIfExists(path.join(nextDir, "static"), path.join(standaloneDir, ".next", "static"));
await copyIfExists(path.join(projectRoot, "public"), path.join(standaloneDir, "public"));
