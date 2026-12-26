import { getCollection } from 'astro:content';

export const REPO = 'https://github.com/dupelabs/dupe';
export const X = 'https://x.com/Garvit1000';

// The line above the header on every page. Set to null to take it down.
export const ANNOUNCE: { tag: string; text: string; href: string; link: string } | null = {
  tag: 'New research',
  text: 'Practice on an AI-built copy carried over to the real shop: 126 → 161 of 237 test runs.',
  href: '/research/practice-on-a-copy/',
  link: 'Read how',
};

export const showDate = (d: Date) =>
  d.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
export const isoDate = (d: Date) => d.toISOString().slice(0, 10);

// DupeBench has a page of its own, but it is listed with the research.
export const DUPEBENCH = {
  href: '/dupebench/',
  title: 'DupeBench: which model rebuilds an app best?',
  summary: 'Four models, the same recordings of three apps, and exams on a store that is not published. Scores run from 64.1% to 99.5%.',
  searchTitle: 'DupeBench: an AI coding benchmark for rebuilding apps',
  date: new Date('2026-12-23'),
  kind: 'Benchmark',
  area: 'measurement',
  art: 'peaks',
  tone: 'mist',
  featured: false,
} as const;

export async function posts(section: 'research' | 'blog' | 'news') {
  const found = (await getCollection(section, (p) => !p.data.draft)).map((p) => ({ href: `/${section}/${p.id}/`, ...p.data }));
  return [...found, ...(section === 'research' ? [DUPEBENCH] : [])].sort(
    (a, b) => +b.date - +a.date || +b.featured - +a.featured || a.title.localeCompare(b.title),
  );
}

export async function projects() {
  return (await getCollection('projects'))
    .sort((a, b) => a.data.order - b.data.order)
    .map((p) => ({ ...p.data, href: p.data.href ?? `/projects/${p.id}/` }));
}

/** Everything the lab has published, newest first: the News page and the feed. */
export async function everything() {
  return (await Promise.all([posts('research'), posts('blog'), posts('news')])).flat().sort((a, b) => +b.date - +a.date || +b.featured - +a.featured);
}

export const AREAS = [
  { id: 'copies', name: 'Faithful copies', text: 'Can an AI rebuild real software when it has only seen how that software behaves?', art: 'butterfly', tone: 'stone' },
  { id: 'measurement', name: 'Measurement', text: 'How do you know a copy is right? We look for the tests that expose a wrong one.', art: 'ripples', tone: 'stone' },
  { id: 'learning', name: 'Learning', text: 'Does an agent that practises on a copy get better at the real thing?', art: 'dunes', tone: 'stone' },
] as const;
