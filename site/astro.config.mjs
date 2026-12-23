import { readFileSync, readdirSync } from 'node:fs';
import { defineConfig } from 'astro/config';
import mdx from '@astrojs/mdx';
import sitemap from '@astrojs/sitemap';

// The dev server lets browsers keep a picture for a year under the same address, so a redrawn one would not show up.
// (In the built site every picture has its own address, and keeping it is right.)
const freshPictures = {
  name: 'fresh-pictures',
  hooks: {
    'astro:server:setup': ({ server }) => {
      server.middlewares.use((req, res, next) => {
        if (req.url?.startsWith('/_image')) {
          const writeHead = res.writeHead.bind(res), setHeader = res.setHeader.bind(res);
          const fix = (h) => (h && typeof h === 'object' && !Array.isArray(h) ? { ...h, 'cache-control': 'no-store' } : h);
          res.setHeader = (k, v) => setHeader(k, k.toLowerCase() === 'cache-control' ? 'no-store' : v);
          res.writeHead = (code, ...rest) => writeHead(code, ...rest.map(fix));
        }
        next();
      });
    },
  },
};

// The sitemap gives each post its own date; pages without one get none, rather than a made-up one.
const dates = Object.fromEntries(['research', 'blog', 'news'].flatMap((s) => readdirSync(new URL(`./src/content/${s}/`, import.meta.url)).map((f) => [
  `/${s}/${f.replace(/\.mdx$/, '')}/`, readFileSync(new URL(`./src/content/${s}/${f}`, import.meta.url), 'utf8').match(/^(?:updated|date): (\S+)/m)?.[1]])));
const withDate = (page) => ({ ...page, lastmod: dates[new URL(page.url).pathname] });

export default defineConfig({
  site: 'https://dupelabs.dev',
  integrations: [mdx(), sitemap({ serialize: withDate }), freshPictures],
  markdown: { syntaxHighlight: false },
});
