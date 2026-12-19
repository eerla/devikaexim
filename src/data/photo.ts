// Keep the original URL as a fallback and preserve existing image selectors.
export function photoAttrs(path: string, hero = false) {
  const name = path.split('/').pop();
  return {
    srcset: '/photos/480-' + name + '.webp 480w, /photos/1080-' + name + '.webp 1080w',
    sizes: hero ? '(max-width: 768px) 92vw, 46vw' : '(max-width: 768px) 92vw, 30vw',
    decoding: 'async' as const,
    loading: hero ? 'eager' as const : 'lazy' as const,
    fetchpriority: hero ? 'high' as const : 'auto' as const
  };
}
