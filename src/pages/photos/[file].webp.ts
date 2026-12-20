import { photoWidths } from '../../data/photo';
import sharp from 'sharp';
import products from '../../data/catalogue';

export function getStaticPaths() {
  const photos = new Set([...products.flatMap(p => p.images), '/assets/images/334_1.jpeg']);
  return [...photos].flatMap(path => [false, true].flatMap(card =>
    photoWidths.map(width => ({
      params: { file: (card ? 'card-' : '') + width + '-' + path.split('/').pop() },
      props: { path, width, card }
    }))
  ));
}

export async function GET({ props }: { props: { path: string; width: number; card: boolean } }) {
  // Match the centre crop of #catalogue img without sending the offscreen pixels.
  const bytes = await sharp('public' + props.path).rotate()
    .resize({ width: props.width, height: props.card ? Math.round(props.width / 1.68) : undefined, withoutEnlargement: true })
    .webp({ quality: 74, effort: 5 }).toBuffer();
  return new Response(new Uint8Array(bytes), { headers: { 'Content-Type': 'image/webp' } });
}
