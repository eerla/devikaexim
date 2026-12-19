import products from './products.json';

// Remove a slug here to restore its listing, detail page and sitemap entry.
const hidden = new Set(['turmeric', 'coriander-seeds']);
export default products.filter(product => !hidden.has(product.slug));
