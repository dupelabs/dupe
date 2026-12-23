import { defineCollection } from 'astro:content';
import { glob } from 'astro/loaders';
import { z } from 'astro/zod';

// A plate from src/assets/art. They are drawn by scripts/art.mjs.
const art = z.enum(['shells', 'butterfly', 'leaf', 'rings', 'prints', 'moons', 'many', 'ripples', 'peaks', 'dunes', 'sea']);
const tone = z.enum(['ink', 'mist', 'stone']) /* ink only for moons and sea, which are drawn in white */.default('stone');

// What search engines show, when the headline alone would not say what the page is about. The page keeps its own headline.
const search = { searchTitle: z.string().max(60).optional(), searchSummary: z.string().max(160).optional() };

// Research, blog and news (releases): add an .mdx file and it shows up in its section, on the home page and in the feed.
const post = (folder: string) =>
  defineCollection({
    loader: glob({ pattern: '**/*.mdx', base: `./src/content/${folder}` }),
    schema: z.object({
      title: z.string(),
      summary: z.string(),
      ...search,
      date: z.coerce.date(),
      kind: z.enum(['Research', 'Benchmark', 'Release', 'Blog']),
      area: z.enum(['copies', 'measurement', 'learning']).optional(), // research only: see AREAS in src/entries.ts
      art,
      tone,
      featured: z.boolean().default(false),
      draft: z.boolean().default(false),
    }),
  });

const projects = defineCollection({
  loader: glob({ pattern: '**/*.mdx', base: './src/content/projects' }),
  schema: z.object({
    title: z.string(),
    summary: z.string(),
    ...search,
    kind: z.string(),
    status: z.string(),
    order: z.number(),
    art,
    tone,
    href: z.string().optional(), // for a project whose page lives elsewhere
  }),
});

export const collections = { research: post('research'), blog: post('blog'), news: post('news'), projects };
