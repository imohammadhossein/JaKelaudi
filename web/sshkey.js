// Signs a text with an OpenSSH private key, entirely in the browser.
// The result is the same format as `ssh-keygen -Y sign`, so the server checks it with ssh-keygen.
import bcrypt from "./vendor/bcrypt-pbkdf.js";

const enc = new TextEncoder(), dec = new TextDecoder();
const COMMAND = "Use “Sign with a command” below instead.";

const concat = (...parts) => {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.length; }
  return out;
};
const u32 = (n) => new Uint8Array([n >>> 24, n >>> 16, n >>> 8, n]);
const str = (v) => { const b = typeof v === "string" ? enc.encode(v) : v; return concat(u32(b.length), b); };
const b64 = (bytes) => btoa(String.fromCharCode(...bytes));
const unb64 = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

function reader(bytes) {
  let at = 0;
  const take = (n) => { if (at + n > bytes.length) throw new Error("The key file is damaged."); at += n; return bytes.subarray(at - n, at); };
  const int = () => { const b = take(4); return ((b[0] << 24) | (b[1] << 16) | (b[2] << 8) | b[3]) >>> 0; };
  return { take, int, bytes: () => take(int()), text() { return dec.decode(this.bytes()); }, done: () => at === bytes.length };
}

export function readKey(file) {
  const m = /-----BEGIN OPENSSH PRIVATE KEY-----([\s\S]+?)-----END OPENSSH PRIVATE KEY-----/.exec(file);
  if (!m) {
    if (file.startsWith("PuTTY-User-Key-File")) throw new Error("This is a PuTTY key (.ppk). Open it in PuTTYgen, choose Conversions, then Export OpenSSH key, and pick the new file.");
    if (/^(ssh-|ecdsa-|sk-)/.test(file.trim())) throw new Error("That is the public key. Choose the file without “.pub”.");
    if (/PRIVATE KEY-----/.test(file)) throw new Error(`This is an older key format. ${COMMAND}`);
    throw new Error("That is not an SSH private key. It is usually called id_ed25519 or id_rsa.");
  }
  const raw = unb64(m[1].replace(/\s+/g, "")), r = reader(raw);
  if (dec.decode(r.take(15)) !== "openssh-key-v1\0") throw new Error("The key file is damaged.");
  const cipher = r.text(), kdf = r.text(), options = r.bytes();
  if (r.int() !== 1) throw new Error("The file holds more than one key.");
  const publicKey = r.bytes(), secret = r.bytes();
  return { cipher, kdf, options, publicKey, secret, encrypted: cipher !== "none" };
}

async function unlock(key, passphrase) {
  const r = reader(await unlockBytes(key, passphrase));
  r.int(); r.int();
  return r;
}

async function unlockBytes(key, passphrase) {
  let plain = key.secret;
  if (key.encrypted) {
    if (key.cipher !== "aes256-ctr" || key.kdf !== "bcrypt") throw new Error(`This key is protected with ${key.cipher}, which browsers can't open. ${COMMAND}`);
    const o = reader(key.options), salt = o.bytes(), rounds = o.int(), pass = enc.encode(passphrase), out = new Uint8Array(48);
    if (!pass.length || bcrypt.pbkdf(pass, pass.length, salt, salt.length, out, 48, rounds)) throw new Error("Enter the key’s passphrase.");
    const aes = await crypto.subtle.importKey("raw", out.slice(0, 32), "AES-CTR", false, ["decrypt"]);
    plain = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-CTR", counter: out.slice(32), length: 128 }, aes, plain));
  }
  const r = reader(plain);
  if (r.int() !== r.int()) throw new Error("That passphrase doesn’t open this key.");
  return plain;
}

const big = (b) => b.reduce((n, x) => (n << 8n) | BigInt(x), 0n);
const url64 = (n) => { let x = n.toString(16); if (x.length % 2) x = "0" + x; return b64(Uint8Array.from(x.match(/../g), (h) => parseInt(h, 16))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=/g, ""); };

async function signWith(r, data) {
  const type = r.text();
  if (type === "ssh-ed25519") { r.bytes(); return concat(str(type), str(window.nacl.sign.detached(data, new Uint8Array(r.bytes())))); }
  if (type === "ssh-rsa") {
    const [n, e, d, qi, p, q] = Array.from({ length: 6 }, () => big(r.bytes()));
    const jwk = { kty: "RSA", n: url64(n), e: url64(e), d: url64(d), p: url64(p), q: url64(q), dp: url64(d % (p - 1n)), dq: url64(d % (q - 1n)), qi: url64(qi) };
    const algo = { name: "RSASSA-PKCS1-v1_5", hash: "SHA-512" };
    return concat(str("rsa-sha2-512"), str(new Uint8Array(await crypto.subtle.sign(algo, await crypto.subtle.importKey("jwk", jwk, algo, false, ["sign"]), data))));
  }
  throw new Error(`Browsers can’t sign with a ${type} key here. ${COMMAND}`);
}

export async function sign(key, passphrase, text, namespace) {
  if (!window.isSecureContext) throw new Error("Open this page over HTTPS to use your key.");
  const secret = await unlock(key, passphrase);
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-512", enc.encode(text)));
  const about = concat(str(namespace), str(""), str("sha512"));
  const signature = await signWith(secret, concat(enc.encode("SSHSIG"), about, str(hash)));
  const blob = b64(concat(enc.encode("SSHSIG"), u32(1), str(key.publicKey), about, str(signature)));
  return `-----BEGIN SSH SIGNATURE-----\n${blob.match(/.{1,70}/g).join("\n")}\n-----END SSH SIGNATURE-----\n`;
}

// ---- signing SSH logins, for sessions on another server ----------------------------------
// The server makes the SSH connection; this page signs the login with the person's key, which never leaves the page.
// Before signing, the page checks that what it signs is an SSH login, for the expected user, with this very key, so it
// can't be used to sign anything else.

const hex = (b) => [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
export async function fingerprint(blob) {
  return "SHA256:" + b64(new Uint8Array(await crypto.subtle.digest("SHA-256", blob))).replace(/=+$/, "");
}
const NAMES = { "ssh-ed25519": "ED25519", "ssh-rsa": "RSA" };
const ALGS = { "ssh-ed25519": ["ssh-ed25519"], "ssh-rsa": ["rsa-sha2-512", "rsa-sha2-256"] };

// Opens the key once; the result signs logins until it is forgotten.
export async function openKey(key, passphrase) {
  if (!window.isSecureContext) throw new Error("Open this page over HTTPS to use your key.");
  const r = reader(await unlockBytes(key, passphrase));
  r.int(); r.int();
  const type = r.text();
  let signRaw;
  if (type === "ssh-ed25519") {
    r.bytes();
    const secret = new Uint8Array(r.bytes());
    signRaw = async (data) => window.nacl.sign.detached(data, secret);
  } else if (type === "ssh-rsa") {
    const [n, e, d, qi, p, q] = Array.from({ length: 6 }, () => big(r.bytes()));
    const jwk = { kty: "RSA", n: url64(n), e: url64(e), d: url64(d), p: url64(p), q: url64(q), dp: url64(d % (p - 1n)), dq: url64(d % (q - 1n)), qi: url64(qi) };
    const made = {};
    signRaw = async (data, alg) => {
      const algo = { name: "RSASSA-PKCS1-v1_5", hash: alg === "rsa-sha2-256" ? "SHA-256" : "SHA-512" };
      made[alg] ||= await crypto.subtle.importKey("jwk", jwk, algo, false, ["sign"]);
      return new Uint8Array(await crypto.subtle.sign(algo, made[alg], data));
    };
  } else {
    throw new Error(`Browsers can’t sign with a ${type} key here. Use an Ed25519 or RSA key.`);
  }
  const blob = key.publicKey;
  return {
    type: NAMES[type], line: `${type} ${b64(blob)}`, fingerprint: await fingerprint(blob),
    // data: what the server's SSH connection asks to sign; host: the fingerprint of the server key the person trusted.
    async signLogin(data, alg, user, host) {
      const r = reader(data);
      r.bytes();  // the connection's session id
      if (r.take(1)[0] !== 50 || r.text() !== user || r.text() !== "ssh-connection") throw new Error(`what the server asked to sign isn’t a login for ${user}.`);
      const method = r.text();
      if (!["publickey", "publickey-hostbound-v00@openssh.com"].includes(method) || r.take(1)[0] !== 1) throw new Error("what the server asked to sign isn’t a key login.");
      if (r.text() !== alg || !ALGS[type].includes(alg)) throw new Error(`the login asks for ${alg}, which this key doesn’t sign with.`);
      if (hex(r.bytes()) !== hex(blob)) throw new Error("the login names another key.");
      // OpenSSH servers bind the login to their own key: it must be the one the person trusted.
      if (method !== "publickey" && (await fingerprint(r.bytes())) !== host) throw new Error("the login is bound to another server key than the one you trusted.");
      if (!r.done()) throw new Error("what the server asked to sign has more in it than a login.");
      return b64(concat(str(alg), str(await signRaw(data, alg))));
    },
  };
}
