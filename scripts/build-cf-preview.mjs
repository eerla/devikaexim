import { readFileSync, readdirSync, unlinkSync, writeFileSync } from 'node:fs';
import assert from 'node:assert/strict';

// Scope preview flags to this build. GitHub Pages continues to use the normal dist.
process.env.PUBLIC_CF_PREVIEW = 'true';
process.env.REQUIRE_MARKET_SNAPSHOT = 'true';
process.env.PUBLIC_API_URL = 'https://devikaexim-market-api-980117553890.asia-south1.run.app';
const dir = 'dist-cloudflare-preview';
const { build } = await import('astro');
await build({outDir: './' + dir});
await import('./check-seo.mjs');
for (const page of readdirSync(dir).filter(name => name.endsWith('.html'))) {
  const html = readFileSync(dir + '/' + page, 'utf8');
  assert(html.includes('data-preview="cloudflare"') && !html.includes('GTM-NTHMT6QT'), page);
}
unlinkSync(dir + '/CNAME');
writeFileSync(dir + '/_redirects', '/ /index.html 200\n/index.html / 301\n');
writeFileSync(dir + '/_headers', '/*\n  X-Robots-Tag: noindex, nofollow\n  X-Content-Type-Options: nosniff\n');
writeFileSync(dir + '/robots.txt', 'User-agent: *\nDisallow: /\n');
