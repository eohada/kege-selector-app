const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');

function validateBaseURL(raw, allowedHostsRaw = '') {
  const url = new URL(raw);
  if (url.username || url.password || url.search || url.hash) {
    throw new Error('Invalid visual test base URL');
  }

  const hostname = url.hostname.toLowerCase().replace(/^\[|\]$/g, '');
  const loopback = hostname === 'localhost'
    || (net.isIP(hostname) === 4 && hostname.startsWith('127.'))
    || hostname === '::1';
  if (loopback && url.protocol === 'http:') return url;

  const allowedHosts = new Set(String(allowedHostsRaw)
    .split(',')
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean));
  if (url.protocol !== 'https:' || !allowedHosts.has(hostname) || (url.port && url.port !== '443')) {
    throw new Error('Visual test host must be loopback HTTP or an allowlisted HTTPS host');
  }
  return url;
}

function ensurePrivateDirectory(directory) {
  const resolved = path.resolve(directory);
  let stat;
  try {
    stat = fs.lstatSync(resolved);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    fs.mkdirSync(resolved, { recursive: true, mode: 0o700 });
    stat = fs.lstatSync(resolved);
  }
  if (!stat.isDirectory() || stat.isSymbolicLink() || (stat.mode & 0o077) !== 0) {
    throw new Error('Visual storage-state directory must be a private non-symlink directory');
  }
  return resolved;
}

function writePrivateStorageState(outputPath, state) {
  const target = path.resolve(outputPath);
  ensurePrivateDirectory(path.dirname(target));
  const fd = fs.openSync(target, 'wx', 0o600);
  try {
    fs.writeFileSync(fd, state, { encoding: 'utf8' });
    fs.fsyncSync(fd);
    fs.fchmodSync(fd, 0o600);
  } finally {
    fs.closeSync(fd);
  }
  return target;
}

module.exports = { ensurePrivateDirectory, validateBaseURL, writePrivateStorageState };
