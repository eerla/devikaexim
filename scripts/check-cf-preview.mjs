import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';

const base = new URL(process.argv[2]);
assert(['127.0.0.1','localhost'].includes(base.hostname) ||
  (base.protocol === 'https:' && base.hostname.endsWith('.workers.dev')));
const pages = readdirSync('dist-cloudflare-preview').filter(file => file.endsWith('.html'));
assert(pages.includes('index.html') && pages.includes('admin-parser.html'));
for (const file of pages) {
  const path = file === 'index.html' ? '/' : '/' + file;
  const res = await fetch(new URL(path, base), {redirect:'manual'});
  assert.equal(res.status, 200, path);
  assert.match(res.headers.get('x-robots-tag') || '', /noindex/, path);
  const html = await res.text();
  assert(html.includes('data-preview="cloudflare"') && !html.includes('GTM-NTHMT6QT'), path);
}
const index = await fetch(new URL('/index.html', base), {redirect:'manual'});
assert.equal(index.status, 301);
assert.equal(new URL(index.headers.get('location'), base).href, base.origin + '/');
for (const path of ['/missing-preview-test.html','/CNAME']) {
  assert.equal((await fetch(new URL(path, base), {redirect:'manual'})).status, 404, path);
}
console.log(pages.length, 'preview pages verified including noindex, redirect and 404 checks');
