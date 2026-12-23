import type { APIContext } from 'astro';
import { everything } from '../entries';

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

export async function GET({ site }: APIContext) {
  const all = await everything();
  const items = all.map((p) => {
    const url = new URL(p.href, site).href;
    return `<item><title>${esc(p.title)}</title><link>${url}</link><guid>${url}</guid><pubDate>${p.date.toUTCString()}</pubDate><description>${esc(p.summary)}</description></item>`;
  });
  return new Response(
    `<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Dupe Labs</title><link>${site}</link><description>News, research and blog posts from Dupe Labs</description>${items.join('')}</channel></rss>`,
    { headers: { 'Content-Type': 'application/xml' } },
  );
}
