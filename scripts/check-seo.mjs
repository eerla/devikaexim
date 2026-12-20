import { parse } from 'parse5';
import { readFileSync, readdirSync } from 'node:fs';
import assert from 'node:assert/strict';

const origin = 'https://devikaexim.in';
const read = file => readFileSync('dist/' + file, 'utf8');
const urls = [...read('sitemap.xml').matchAll(/<loc>([^<]+)<\/loc>/g)].map(m => m[1]);
assert.equal(new Set(urls).size, urls.length, 'Duplicate sitemap URL');
const robots = read('robots.txt');
assert(robots.includes('Sitemap: ' + origin + '/sitemap.xml'));
assert.match(robots, /^User-agent: \*$/m);
assert.match(robots, /^Allow: \/$/m);
const blocked = [...robots.matchAll(/^Disallow: (\S+)/gm)].map(m => m[1]);
const files = readdirSync('dist').filter(name => name.endsWith('.html'));
const ids = new Map(), links = [], titles = new Set();
const catalogue = new Set(), breadcrumbs = new Set();
// This is a quote-only catalogue. Market rates are not retail offers.
function checkSchema(value, file) {
  if (!value || typeof value !== 'object') return;
  for (const type of [value['@type']].flat()) {
    assert(!['Product', 'Offer', 'AggregateOffer'].includes(type), file + ' unexpected ' + type);
  }
  for (const child of Object.values(value)) checkSchema(child, file);
}
for (const file of files) {
  const path = file === 'index.html' ? '/' : '/' + file;
  const url = origin + path;
  const nodes = [];
  function walk(node) {
    if (node.tagName) nodes.push({ tag: node.tagName, content: node.childNodes[0]?.value,
      ...Object.fromEntries(node.attrs.map(a => [a.name, a.value])) });
    node.childNodes?.forEach(walk);
  }
  walk(parse(read(file)));
  if (file === 'products.html') {
    const photos = nodes.filter(n => n.tag === 'img' && n.srcset?.includes('/photos/card-'));
    assert(photos.length > 0, 'Catalogue thumbnails missing');
    assert.equal(photos[0].loading, 'eager');
    assert.equal(photos[0].fetchpriority, 'high');
    assert(photos.slice(1).every(n => n.loading === 'lazy'), 'Only the first catalogue photo should load eagerly');
  }
  const anchors = nodes.filter(n => n.id).map(n => n.id);
  ids.set(path, new Set(anchors));
  assert.equal(anchors.length, ids.get(path).size, file + ' duplicate ID');
  assert.deepEqual(nodes.filter(n => n.rel === 'canonical').map(n => n.href), [url]);
  const noindex = nodes.some(n => n.name === 'robots' && n.content.includes('noindex'));
  const admin = file === 'admin-parser.html';
  assert.equal(noindex, admin, file);
  assert.equal(urls.includes(url), !admin, file);
  assert.equal(blocked.some(rule => path.startsWith(rule)), admin, file);
  const title = nodes.find(n => n.tag === 'title')?.content;
  assert(title && !titles.has(title), file);
  titles.add(title);
  assert.equal(nodes.filter(n => n.tag === 'h1').length, 1, file);
  for (const node of nodes) {
    if (node.type === 'application/ld+json') {
      const schema = JSON.parse(node.content);
      checkSchema(schema, file);
      if (schema['@type'] === 'BreadcrumbList' && schema.itemListElement.at(-1)?.item === url) {
        breadcrumbs.add(url);
      }
      if (file === 'products.html' && schema['@type'] === 'ItemList') {
        const cards = nodes.filter(n => n.tag === 'article' && 'data-category' in n);
        assert.equal(schema.numberOfItems, cards.length);
        assert.equal(schema.itemListElement.length, cards.length);
        schema.itemListElement.forEach((item, i) => {
          assert.equal(item['@type'], 'ListItem');
          assert.equal(item.position, i + 1);
          assert(nodes.some(n => n.tag === 'a' && n.content === item.name && new URL(n.href, url).href === item.url), item.url);
          assert(!catalogue.has(item.url), item.url);
          catalogue.add(item.url);
        });
      }
    }
    for (const ref of [node.href, node.src, ...((node.srcset || '').split(',').map(s => s.trim().split(' ')[0]))]) {
      if (ref) links.push([file, new URL(ref, url)]);
    }
  }
  if (process.env.REQUIRE_MARKET_SNAPSHOT === 'true' && ['index.html', 'guntur-chilli-price-today.html'].includes(file)) {
    assert(nodes.find(n => n.id === 'reportDate')['data-snapshot'], file);
    assert(nodes.some(n => n.tag === 'td' && n.class === 'price'), file);
  }
}
assert.equal(urls.length, files.length - 1);
assert(catalogue.size, 'Missing catalogue ItemList');
for (const url of catalogue) assert(breadcrumbs.has(url), 'Missing product breadcrumb for ' + url);
const assets = new Set(readdirSync('dist', {recursive:true}).map(f => f.replaceAll('\\', '/')));
for (const [from, url] of links) {
  if (url.origin !== origin) continue;
  const path = decodeURIComponent(url.pathname);
  assert(assets.has(path.slice(1) || 'index.html'), from + ' → ' + path);
  if (url.hash) assert(ids.get(path)?.has(url.hash.slice(1)), from + ' → ' + url);
}
console.log(urls.length, 'public pages,', links.length, 'references checked');
