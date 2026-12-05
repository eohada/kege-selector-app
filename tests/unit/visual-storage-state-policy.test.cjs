const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {
  ensurePrivateDirectory,
  validateBaseURL,
  writePrivateStorageState,
} = require('../../scripts/visual_storage_state_policy.cjs');

test('allows loopback HTTP targets used by local visual QA', () => {
  for (const target of [
    'http://localhost:5000',
    'http://127.0.0.1:5000',
    'http://127.23.4.5:8080',
    'http://[::1]:5000',
  ]) {
    assert.equal(validateBaseURL(target).origin, new URL(target).origin);
  }
});

test('allows only allowlisted HTTPS hosts on the default port', () => {
  const allowed = 'admin.example.test, qa.example.test';
  assert.equal(validateBaseURL('https://admin.example.test', allowed).hostname, 'admin.example.test');
  assert.equal(validateBaseURL('https://qa.example.test:443', allowed).hostname, 'qa.example.test');
  assert.throws(() => validateBaseURL('https://attacker.example.test', allowed));
  assert.throws(() => validateBaseURL('https://admin.example.test:8443', allowed));
});

test('rejects remote HTTP and non-HTTPS protocols', () => {
  assert.throws(() => validateBaseURL('http://admin.example.test', 'admin.example.test'));
  assert.throws(() => validateBaseURL('ftp://admin.example.test', 'admin.example.test'));
});

test('rejects embedded credentials and URL query or fragment', () => {
  for (const target of [
    'https://user:pass@admin.example.test',
    'https://admin.example.test/?token=leak',
    'https://admin.example.test/#fragment',
  ]) {
    assert.throws(() => validateBaseURL(target, 'admin.example.test'));
  }
});

test('normalizes host case but does not broaden the allowlist', () => {
  assert.equal(validateBaseURL('https://Admin.Example.Test', ' admin.example.test ').hostname, 'admin.example.test');
  assert.throws(() => validateBaseURL('https://sub.admin.example.test', 'admin.example.test'));
});

test('creates a private storage directory and mode-0600 file', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'visual-state-policy-'));
  try {
    const target = writePrivateStorageState(path.join(root, 'private', 'state.json'), '{"cookies":[]}');
    assert.equal(fs.statSync(path.dirname(target)).mode & 0o777, 0o700);
    assert.equal(fs.statSync(target).mode & 0o777, 0o600);
    assert.equal(fs.readFileSync(target, 'utf8'), '{"cookies":[]}');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('refuses shared existing directories without changing their permissions', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'visual-state-policy-'));
  try {
    const shared = path.join(root, 'shared');
    fs.mkdirSync(shared, { mode: 0o755 });
    fs.chmodSync(shared, 0o755);
    assert.throws(() => ensurePrivateDirectory(shared));
    assert.equal(fs.statSync(shared).mode & 0o777, 0o755);
    assert.equal(fs.existsSync(path.join(shared, 'state.json')), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('refuses a symlink as the storage-state directory', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'visual-state-policy-'));
  try {
    const privateTarget = path.join(root, 'private-target');
    const alias = path.join(root, 'alias');
    fs.mkdirSync(privateTarget, { mode: 0o700 });
    fs.chmodSync(privateTarget, 0o700);
    fs.symlinkSync(privateTarget, alias, 'dir');
    assert.throws(() => writePrivateStorageState(path.join(alias, 'state.json'), '{}'));
    assert.equal(fs.existsSync(path.join(privateTarget, 'state.json')), false);
    assert.equal(fs.statSync(privateTarget).mode & 0o777, 0o700);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('does not overwrite an existing storage-state file', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'visual-state-policy-'));
  try {
    const target = path.join(root, 'private', 'state.json');
    writePrivateStorageState(target, 'original');
    assert.throws(() => writePrivateStorageState(target, 'replacement'));
    assert.equal(fs.readFileSync(target, 'utf8'), 'original');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
