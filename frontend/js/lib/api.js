// Talks to the server. Every change sends the CSRF token; a 401 calls onSignedOut.
export function makeApi(base, { onSignedOut = () => {} } = {}) {
  let csrf = null;
  async function call(path, { method = 'GET', body, query, raw, contentType } = {}) {
    let url = base + path;
    if (query) {
      const q = new URLSearchParams();
      for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== '' && v !== false) q.set(k, v);
      const s = q.toString();
      if (s) url += (url.includes('?') ? '&' : '?') + s;
    }
    const headers = { Accept: 'application/json' };
    if (body !== undefined) headers['Content-Type'] = contentType || 'application/json';
    if (method !== 'GET' && csrf) headers['X-CSRF-Token'] = csrf;
    let res;
    try {
      res = await fetch(url, { method, headers, credentials: 'same-origin',
        body: body === undefined ? undefined : (raw ? body : JSON.stringify(body)) });
    } catch {
      throw new Error("Can't reach the server. Check your connection and try again.");
    }
    const data = res.headers.get('content-type')?.includes('json') ? await res.json() : null;
    if (res.status === 401 && !/\/(login|pin|reset|forgot)$/.test(path)) { onSignedOut(); throw new Error(data?.detail || 'Please sign in.'); }
    if (!res.ok) {
      const e = new Error(data?.detail || `Something went wrong (${res.status}). Try again.`);
      e.status = res.status;
      throw e;
    }
    return data;
  }
  return {
    call,
    setCsrf: (t) => { csrf = t; },
    get: (p, query) => call(p, { query }),
    post: (p, body) => call(p, { method: 'POST', body: body ?? {} }),
    put: (p, body) => call(p, { method: 'PUT', body }),
    patch: (p, body) => call(p, { method: 'PATCH', body }),
    del: (p) => call(p, { method: 'DELETE' }),
    upload: (p, file, query) => call(p, { method: 'POST', body: file, raw: true, contentType: file.type || 'application/octet-stream', query }),
  };
}
