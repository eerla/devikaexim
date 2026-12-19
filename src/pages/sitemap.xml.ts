import products from '../data/catalogue';

export function GET() {
  const pages = ['about', 'blog', 'contact', 'products', 'prices', 'variety',
    'guntur-chilli-price-today', 'wholesale', 'exports', 'compare', ...products.map(p => p.slug)];
  const paths = ['/', ...pages.map(name => '/' + name + '.html')];
  return new Response('<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
    paths.map(path => '<url><loc>https://devikaexim.in' + path + '</loc></url>').join('\n') +
    '\n</urlset>', { headers: { 'Content-Type': 'application/xml' } });
}
