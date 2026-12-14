// Regression checks execute the actual worker in a sandbox without sockets or host startup.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import crypto from 'node:crypto';
import os from 'node:os';
import net from 'node:net';

const workerUrl = new URL('../worker/index.mjs', import.meta.url);
let source = fs.readFileSync(workerUrl, 'utf8')
  .replace(/^import .*;$/gm, '')
  .replaceAll('import.meta.url', JSON.stringify(workerUrl.href))
  .replace(/^main\(\);$/m, '');
source += '\nglobalThis.testApi = { discoveryPaths, readDiscovery, resolveSessionMode, LOG_PATH, SESSION_RECORD_PATH };';
const reads = [];
const fakeFs = {
  ...fs,
  readFileSync(filename, encoding) {
    if (String(filename).endsWith('vokie.plugin.json')) return fs.readFileSync(filename, encoding);
    reads.push(String(filename));
    throw new Error('no discovery');
  },
};
const sandbox = {
  fs: fakeFs, path, crypto, os, net, fileURLToPath, Buffer,
  process: { env: { LOCALAPPDATA: '/private-test' }, on() {} },
  setTimeout, clearTimeout, setInterval, clearInterval,
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: fileURLToPath(workerUrl) });
const api = sandbox.testApi;
const privateRoot = path.join('/private-test', 'ClickPilot');
const legacyRoot = path.join('/private-test', 'MoteDeckMouseControlPrivate', 'RC003');
const discovery = [path.join(privateRoot, 'vokie-bridge.json'), path.join(legacyRoot, 'vokie-bridge.json')];
assert.deepEqual(Array.from(api.discoveryPaths()), discovery);
assert.equal(api.readDiscovery(), null);
assert.deepEqual(reads, discovery);
assert.ok(api.LOG_PATH.startsWith(privateRoot + path.sep));
assert.ok(api.SESSION_RECORD_PATH.startsWith(privateRoot + path.sep));
assert.equal(api.resolveSessionMode('renamed', 'vokie-quick-note').extra.outputRoute, 'quickNote');
assert.equal(api.resolveSessionMode('renamed', 'vokie-listen').mode, 'recording');
assert.equal(api.resolveSessionMode('闪记').extra.outputRoute, 'quickNote');
assert.equal(api.resolveSessionMode('旁听').mode, 'recording');
assert.equal(api.resolveSessionMode('普通输入').mode, 'ptt');
// Known IDs override even misleading user-renamed labels.
assert.equal(api.resolveSessionMode('闪记', 'vokie-ptt').mode, 'ptt');
assert.equal(api.resolveSessionMode('renamed', 'vokie-command').mode, 'command');
assert.equal(api.resolveSessionMode('指令', 'vokie-translation').mode, 'ptt'); // target unavailable
vm.runInContext("readTranslationTargetLanguage = () => 'en';", sandbox);
assert.equal(api.resolveSessionMode('renamed', 'vokie-translation').mode, 'translation');
assert.equal(api.resolveSessionMode('renamed', 'vokie-translation').extra.targetLanguage, 'en');
assert.equal(api.resolveSessionMode('翻译').mode, 'translation');
assert.equal(api.resolveSessionMode('语音指令').mode, 'command');
assert.equal(api.resolveSessionMode('闪记', 'unknown-mode').mode, 'ptt');
assert.equal(api.resolveSessionMode('闪记', {}).mode, 'ptt');
console.log('PASS: private discovery/log/session isolation and stable/legacy voice modes');
