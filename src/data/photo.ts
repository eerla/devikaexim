// Keep the original URL as a fallback and preserve existing image selectors.
export const photoWidths = [480, 768, 1080];

export function photoAttrs(path: string, hero = false, cardPriority?: 'high' | 'auto' | 'low') {
  const name = path.split('/').pop();
  const card = cardPriority !== undefined;
  const priority = hero || cardPriority === 'high';
  return {
    srcset: photoWidths.map(w => `/photos/${card ? 'card-' : ''}${w}-${name}.webp ${w}w`).join(', '),
    sizes: hero ? '(max-width: 768px) 92vw, 46vw' : '(max-width: 580px) 92vw, (max-width: 960px) 46vw, min(30vw, 440px)',
    decoding: 'async' as const,
    loading: priority ? 'eager' as const : 'lazy' as const,
    fetchpriority: hero ? 'high' as const : cardPriority ?? 'auto' as const
  };
}
