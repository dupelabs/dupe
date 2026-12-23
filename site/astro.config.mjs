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

export default defineConfig({
  site: 'https://dupelabs.dev',
  integrations: [mdx(), sitemap(), freshPictures],
  markdown: { syntaxHighlight: false },
});
