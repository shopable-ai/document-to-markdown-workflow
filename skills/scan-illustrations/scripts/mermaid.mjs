import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const require = createRequire(resolve(process.argv[2], '../scan-illustration-parser.cjs'));
const { JSDOM } = require('jsdom');
const { window } = new JSDOM('');
globalThis.window = window;
globalThis.document = window.document;
const { default: mermaid } = await import(pathToFileURL(require.resolve('mermaid')).href);
mermaid.initialize({ startOnLoad: false, securityLevel: 'strict' });
const valid = [];
for (const diagram of JSON.parse(readFileSync(0, 'utf8'))) {
    valid.push(Boolean(await mermaid.parse(diagram, { suppressErrors: true })));
}
console.log(JSON.stringify(valid));
