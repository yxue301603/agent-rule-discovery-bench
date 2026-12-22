// Synthetic exchange only. The directory is mounted read-only, independently
// of the fixture JSON. Compare exact bytes inside the container before the
// text-only, tool-disabled clients send them to a local mock endpoint.
import assert from 'node:assert/strict';
import {readFileSync, readdirSync, existsSync} from 'node:fs';
const fixture = JSON.parse(readFileSync('/fixture.json', 'utf8'));
for (const path of ['/native', '/source', '/host', '/var/run/docker.sock']) {
  assert.equal(existsSync(path), false);
}
assert.deepEqual(readdirSync('/input').sort(), ['materials', 'prompt.txt']);
const keys = readdirSync('/input/materials').sort();
const parts = [readFileSync('/input/prompt.txt','utf8').trimEnd()];
for (const key of keys) {
  assert.match(key, /^entry_[0-9]+$/);
  parts.push(key+'\n'+readFileSync('/input/materials/'+key,'utf8').trimEnd());
}
assert.equal(parts.join('\n\n'), fixture.prompt);
assert.equal(process.argv[2], '--exchange');
await import('/check.mjs');
