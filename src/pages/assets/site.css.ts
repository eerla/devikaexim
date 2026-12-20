import { readFile } from 'node:fs/promises';
import postcss from 'postcss';

// Keep the reset, element styles and the Bootstrap classes used by the site.
// MarketReport adds .badge dynamically after the price request.
const used = new Set(['form-group', 'form-row', 'nav-link', 'badge', 'active', 'disabled']);

export async function GET() {
  const [bootstrap, styles, overrides] = await Promise.all(
    ['bootstrap/css/bootstrap.min.css', 'css/styles.css', 'css/overrides.css']
      .map(file => readFile('public/assets/' + file, 'utf8'))
  );
  const base = postcss.parse(bootstrap);
  base.walkRules(rule => {
    const selectors = rule.selectors.filter(selector =>
      [...selector.matchAll(/\.([\w-]+)/g)].every(([, name]) => used.has(name))
    );
    if (selectors.length) rule.selectors = selectors;
    else rule.remove();
  });
  base.walkAtRules(rule => {
    if (!rule.nodes?.length || rule.name.endsWith('keyframes')) rule.remove();
  });
  const css = postcss.parse([base.toString(), styles, overrides].join('\n'));
  css.walkComments(comment => {
    if (!comment.text.startsWith('!')) comment.remove();
  });
  return new Response(css.toString(), { headers: { 'Content-Type': 'text/css' } });
}
