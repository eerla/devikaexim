import sharp from 'sharp';
import products from '../../data/products.json';

export function getStaticPaths() {
  const photos = new Set([...products.flatMap(p => p.images), '/assets/images/334_1.jpeg']);
  return [...photos].flatMap(path => [480, 1080].map(width => ({
    params: { file: width + '-' + path.split('/').pop() },
    props: { path, width }
  })));
}

export async function GET({ props }: { props: { path: string; width: number } }) {
  const bytes = await sharp('public' + props.path).rotate()
    .resize({ width: props.width, withoutEnlargement: true })
    .webp({ quality: 80 }).toBuffer();
  return new Response(new Uint8Array(bytes), { headers: { 'Content-Type': 'image/webp' } });
}
