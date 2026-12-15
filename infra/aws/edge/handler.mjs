// CloudFront viewer-request check for the Command Center on AWS (infra/cc-aws): nothing, page or API, is served
// without a valid Cognito sign-in from an allowed email. The verified email goes to the API in x-sofo-email; any
// identity header the browser sent is removed first, so only this function can set it. config.json is written next
// to this file by deploy.sh (Lambda@Edge has no environment).
import { createHash, createPublicKey, createVerify, randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";

const C = JSON.parse(readFileSync(new URL("./config.json", import.meta.url)));
const SESSION = "sofo_cc";
const PENDING = "sofo_cc_login";
const ORIGIN = `https://${C.host}`;
const REDIRECT = `${ORIGIN}/auth/callback`;
const issuer = `https://cognito-idp.${C.region}.amazonaws.com/${C.poolId}`;
const allowed = new Set(C.emails.map((e) => e.toLowerCase()));
// The API paths behind this site (the Command Center: /admin/; the BWM portal: /bwm/). Anything else is the page.
const API = C.api ?? ["/admin/"];
const isApi = (uri) => API.some((p) => uri.startsWith(p));
// Static files by type, not "has a dot": portal pages are named by domain (/c/vtex.com).
const FILE = /\.(js|mjs|css|html|svg|png|jpe?g|webp|gif|ico|txt|json|webmanifest|woff2?|ttf)$/i;
const TITLE = C.title ?? "Sofo Command Center";

const b64url = (b) => Buffer.from(b).toString("base64url");
const fromB64url = (s) => Buffer.from(s, "base64url");

let jwks = null;
async function keyFor(kid) {
  if (!jwks?.has(kid)) {
    const res = await fetch(`${issuer}/.well-known/jwks.json`);
    if (!res.ok) return null;
    jwks = new Map((await res.json()).keys.map((k) => [k.kid, createPublicKey({ key: k, format: "jwk" })]));
  }
  return jwks.get(kid) ?? null;
}

/** The claims of a genuine, unexpired Cognito ID token for this app, or null. */
export async function verifyToken(token) {
  if (typeof token !== "string") return null;
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  try {
    const header = JSON.parse(fromB64url(parts[0]));
    if (header.alg !== "RS256") return null;
    const key = await keyFor(header.kid);
    if (!key) return null;
    const signed = createVerify("RSA-SHA256").update(`${parts[0]}.${parts[1]}`).verify(key, fromB64url(parts[2]));
    if (!signed) return null;
    const c = JSON.parse(fromB64url(parts[1]));
    if (c.iss !== issuer || c.aud !== C.clientId || c.token_use !== "id") return null;
    if (typeof c.exp !== "number" || c.exp <= Date.now() / 1000) return null;
    return c;
  } catch {
    return null;
  }
}

const isAllowed = (c) => !!c && typeof c.email === "string" && allowed.has(c.email.toLowerCase());

function cookies(request) {
  const out = {};
  for (const h of request.headers.cookie ?? []) {
    for (const part of h.value.split(";")) {
      const i = part.indexOf("=");
      if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim();
    }
  }
  return out;
}

function respond(status, headers, setCookies = [], body = undefined) {
  const h = { "cache-control": [{ key: "Cache-Control", value: "no-store" }] };
  for (const [k, v] of Object.entries(headers)) h[k.toLowerCase()] = [{ key: k, value: v }];
  if (setCookies.length) h["set-cookie"] = setCookies.map((value) => ({ key: "Set-Cookie", value }));
  return { status: String(status), headers: h, ...(body === undefined ? {} : { body }) };
}

const cookie = (name, value, path, maxAge) =>
  `${name}=${value}; Path=${path}; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Lax`;

const page = (status, text, setCookies = []) =>
  respond(
    status,
    { "Content-Type": "text/html; charset=utf-8" },
    setCookies,
    `<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>${TITLE}</title>` +
      `<body style="font:16px system-ui;max-width:32rem;margin:15vh auto;padding:0 16px">${text}</body>`,
  );

function startLogin() {
  const state = b64url(randomBytes(24));
  const verifier = b64url(randomBytes(48));
  const q = new URLSearchParams({
    response_type: "code",
    client_id: C.clientId,
    redirect_uri: REDIRECT,
    scope: "openid email",
    state,
    code_challenge: b64url(createHash("sha256").update(verifier).digest()),
    code_challenge_method: "S256",
  });
  return respond(302, { Location: `${C.authDomain}/oauth2/authorize?${q}` }, [cookie(PENDING, `${state}.${verifier}`, "/auth", 600)]);
}

async function finishLogin(request, jar) {
  const q = new URLSearchParams(request.querystring);
  const [state, verifier] = (jar[PENDING] ?? "").split(".");
  const retry = 'Please <a href="/">try signing in again</a>.';
  if (q.get("error") || !q.get("code") || !state || q.get("state") !== state) return page(400, `Sign-in did not finish. ${retry}`);
  const res = await fetch(`${C.authDomain}/oauth2/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      client_id: C.clientId,
      redirect_uri: REDIRECT,
      code: q.get("code"),
      code_verifier: verifier,
    }),
  });
  if (!res.ok) return page(400, `Sign-in did not finish. ${retry}`);
  const token = (await res.json()).id_token;
  const claims = await verifyToken(token);
  const clear = cookie(PENDING, "", "/auth", 0);
  if (!claims) return page(400, `Sign-in did not finish. ${retry}`, [clear]);
  if (!isAllowed(claims)) return page(403, "This email does not have access to this page.", [clear]);
  const maxAge = Math.max(0, Math.floor(claims.exp - Date.now() / 1000));
  return respond(302, { Location: "/" }, [cookie(SESSION, token, "/", maxAge), clear]);
}

function logout() {
  const q = new URLSearchParams({ client_id: C.clientId, logout_uri: `${ORIGIN}/` });
  return respond(302, { Location: `${C.authDomain}/logout?${q}` }, [cookie(SESSION, "", "/", 0)]);
}

const IDENTITY = ["x-sofo-email", "x-forwarded-email", "authorization", "x-stockgpt-token"];
// Public mode (config.public, set by `PUBLIC=1 deploy.sh web`): anyone may read; nobody who is not signed in
// with an allowed email may change anything. A visitor is passed on as "anonymous", which is not an email, so
// the API gives it no rights. Sign-in stays at /auth/login for the people in users.txt.
const READ = new Set(["GET", "HEAD"]);

export async function handler(event) {
  const request = event.Records[0].cf.request;
  for (const h of IDENTITY) delete request.headers[h];
  if (request.uri === "/healthz.txt") return request; // holds only "ok"; lets a monitor reach the storage path
  const jar = cookies(request);
  if (request.uri === "/auth/callback") return finishLogin(request, jar);
  if (request.uri === "/auth/logout") return logout();
  if (request.uri === "/auth/login") return startLogin();
  const claims = await verifyToken(jar[SESSION]);
  if (isAllowed(claims)) {
    delete request.headers.cookie;
    request.headers["x-sofo-email"] = [{ key: "X-Sofo-Email", value: claims.email.toLowerCase() }];
    // The page is a single-page app: any path that is not the API or a file is its index.html.
    if (!isApi(request.uri) && !FILE.test(request.uri)) request.uri = "/index.html";
    return request;
  }
  if (C.public) {
    if (!READ.has(request.method)) {
      return respond(403, { "Content-Type": "application/json" }, [], JSON.stringify({ detail: "read only" }));
    }
    delete request.headers.cookie;
    request.headers["x-sofo-email"] = [{ key: "X-Sofo-Email", value: "anonymous" }];
    if (!isApi(request.uri) && !FILE.test(request.uri)) request.uri = "/index.html";
    return request;
  }
  // An API call from a page whose session ran out gets 401 (the page shows it), not a redirect it cannot follow.
  if (isApi(request.uri)) {
    return respond(401, { "Content-Type": "application/json" }, [], JSON.stringify({ detail: "sign in again" }));
  }
  return startLogin();
}
