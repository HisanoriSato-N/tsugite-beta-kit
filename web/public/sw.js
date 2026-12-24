// TSUGITE のサービスワーカー（オフライン再生）。
// - 「端末に保存したマニュアル」の画面（/offline）と、その画面を動かすファイル（/_next/static/…）を覚えておく。
// - 通信が無いときにマニュアルの画面を開こうとしたら、/offline（保存したものを開く画面）を出す。
// - マニュアルの中身（手順・図・動画）は、画面の側で会社ごとの箱（tsugite-offline-…）に保存する。ここでは触らない。
// - API（別のサーバー）の通信には触らない。ログインの印は覚えない。
const SHELL = "tsugite-shell-v1";
const OFFLINE_PAGE = "/offline";

async function precache() {
  const cache = await caches.open(SHELL);
  try {
    const res = await fetch(OFFLINE_PAGE, { cache: "reload", credentials: "same-origin" });
    if (!res.ok) return;
    await cache.put(OFFLINE_PAGE, res.clone());
    const html = await res.text();
    const assets = Array.from(html.matchAll(/(?:src|href)="(\/_next\/static\/[^"]+)"/g)).map((m) => m[1]);
    await Promise.all(Array.from(new Set(assets)).map((a) => cache.add(a).catch(() => undefined)));
  } catch (e) {
    /* 通信が無ければ次の機会に */
  }
}

self.addEventListener("install", (event) => {
  event.waitUntil(precache());
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(names.filter((n) => n.startsWith("tsugite-shell-") && n !== SHELL).map((n) => caches.delete(n)));
      await self.clients.claim();
    })(),
  );
});

function offlineRedirect(url) {
  // /manuals/<id> を開こうとした → 保存したものを開く画面へ（保存していなければ、そう伝える）
  const m = url.pathname.match(/^\/manuals\/([0-9a-fA-F-]{36})\/?$/);
  const to = m ? `${OFFLINE_PAGE}?id=${m[1]}` : OFFLINE_PAGE;
  return new Response(
    `<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=${to}">` +
      `<title>通信なし</title><p style="font-family:sans-serif;padding:16px">📴 通信がありません。<a href="${to}">端末に保存したマニュアル</a>を開きます…</p>`,
    { headers: { "Content-Type": "text/html; charset=utf-8" } },
  );
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return; // API・保存場所には触らない

  // 画面を動かすファイル（名前に版が入っていて変わらない）→ 覚えたものを先に使う
  if (url.pathname.startsWith("/_next/static/")) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(SHELL);
        const hit = await cache.match(req);
        if (hit) return hit;
        const res = await fetch(req);
        if (res.ok) cache.put(req, res.clone()).catch(() => undefined);
        return res;
      })(),
    );
    return;
  }

  // ページを開く → 通信を先に。だめなら覚えた /offline
  if (req.mode === "navigate") {
    event.respondWith(
      (async () => {
        try {
          const res = await fetch(req);
          if (res.ok && url.pathname === OFFLINE_PAGE) {
            const cache = await caches.open(SHELL);
            cache.put(OFFLINE_PAGE, res.clone()).catch(() => undefined);
          }
          return res;
        } catch (e) {
          const cache = await caches.open(SHELL);
          if (url.pathname === OFFLINE_PAGE) {
            const hit = await cache.match(OFFLINE_PAGE);
            if (hit) return hit;
          }
          return offlineRedirect(url);
        }
      })(),
    );
  }
});
