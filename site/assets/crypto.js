// Decrypt digests written by pipeline/crypto.py (PBKDF2-SHA256 + AES-256-GCM).
// Runs fully in the browser. The password never leaves this device.
const _keyCache = new Map();

function _b64(s) {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function _deriveKey(password, salt, iterations) {
  const id = salt + "|" + iterations + "|" + password;
  if (_keyCache.has(id)) return _keyCache.get(id);
  const subtle = globalThis.crypto.subtle;
  const base = await subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]);
  const key = await subtle.deriveKey(
    { name: "PBKDF2", hash: "SHA-256", salt: _b64(salt), iterations },
    base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  _keyCache.set(id, key);
  return key;
}

async function decryptBlob(blob, password) {
  if (blob.v !== 1) throw new Error("Unknown digest format v" + blob.v);
  const key = await _deriveKey(password, blob.salt, blob.iter);
  const pt = await globalThis.crypto.subtle.decrypt({ name: "AES-GCM", iv: _b64(blob.iv) }, key, _b64(blob.ct));
  return new TextDecoder().decode(pt);
}
