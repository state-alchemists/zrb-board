import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");
const srcFonts = path.join(root, "node_modules/@excalidraw/excalidraw/dist/prod/fonts");
const dstFonts = path.join(root, "src/board/static/dist/fonts");

// Skip Xiaolai (12MB CJK slice set) to keep the Python wheel lean; browsers fall back to system CJK fonts.
const SKIP_DIRS = new Set(["Xiaolai"]);

function copyDir(src, dst) {
  fs.mkdirSync(dst, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    if (SKIP_DIRS.has(entry.name)) continue;
    const from = path.join(src, entry.name);
    const to = path.join(dst, entry.name);
    if (entry.isDirectory()) {
      copyDir(from, to);
    } else if (entry.isFile()) {
      fs.copyFileSync(from, to);
    }
  }
}

if (fs.existsSync(srcFonts)) {
  copyDir(srcFonts, dstFonts);
  console.log("Copied Excalidraw fonts to", dstFonts);
} else {
  console.warn("Excalidraw fonts not found at", srcFonts);
}
