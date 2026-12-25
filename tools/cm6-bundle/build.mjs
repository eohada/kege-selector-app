import * as esbuild from 'esbuild';
import { mkdirSync, statSync, writeFileSync, readFileSync } from 'node:fs';
import { brotliCompressSync, gzipSync, constants } from 'node:zlib';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '..', '..');
const outDir = path.join(repoRoot, 'static', 'vendor', 'cm6');
const outFile = path.join(outDir, 'boo-cm6.min.js');

mkdirSync(outDir, { recursive: true });

await esbuild.build({
  entryPoints: [path.join(__dirname, 'entry.js')],
  bundle: true,
  minify: true,
  format: 'iife',
  target: ['es2020'],
  platform: 'browser',
  outfile: outFile,
  legalComments: 'none',
  logLevel: 'info',
});

const rawBuf = readFileSync(outFile);
const brBuf = brotliCompressSync(rawBuf, {
  params: { [constants.BROTLI_PARAM_QUALITY]: 11 },
});
const gzBuf = gzipSync(rawBuf, { level: 9 });
writeFileSync(`${outFile}.br`, brBuf);
writeFileSync(`${outFile}.gz`, gzBuf);

const rawSize = statSync(outFile).size;
console.log(
  `Built ${path.relative(repoRoot, outFile)}: raw=${(rawSize / 1024).toFixed(1)} KB | gz=${(gzBuf.length / 1024).toFixed(1)} KB | br=${(brBuf.length / 1024).toFixed(1)} KB`
);
