import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export function codeRoot() {
  if (process.env.TOOLBOX_CODE_ROOT) return path.resolve(process.env.TOOLBOX_CODE_ROOT);
  let dir = path.dirname(fileURLToPath(import.meta.url));
  for (;;) {
    if (fs.existsSync(path.join(dir, 'toolbox_shared', 'storage.py'))) return dir;
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../..');
}

export function toolDataRoot() {
  if (process.env.TOOLBOX_DATA_ROOT) return path.resolve(process.env.TOOLBOX_DATA_ROOT);
  return path.join(codeRoot(), 'data');
}

export function toolDataDir(toolId, ...parts) {
  return path.join(toolDataRoot(), toolId, ...parts);
}

export function dataPath(value) {
  if (!process.env.TOOLBOX_DATA_ROOT) return value;
  const relative = path.relative(codeRoot(), path.resolve(value));
  if (path.isAbsolute(relative) || relative === '..' || relative.startsWith(`..${path.sep}`)) return value;
  return path.join(process.env.TOOLBOX_DATA_ROOT, relative);
}
