import type { Metadata, Viewport } from 'next';
import { Geist, Geist_Mono, Instrument_Serif, Newsreader } from 'next/font/google';
import 'katex/dist/katex.min.css';
import './globals.css';
import Nav from '@/components/site/Nav';
import EngineBanner from '@/components/site/EngineBanner';
import MotionRoot from '@/components/fx/MotionRoot';

const geist = Geist({ subsets: ['latin'], variable: '--font-geist', display: 'swap' });
const mono = Geist_Mono({ subsets: ['latin'], variable: '--font-geist-mono', display: 'swap' });
const instrument = Instrument_Serif({ subsets: ['latin'], weight: '400', style: ['normal', 'italic'], variable: '--font-instrument', display: 'swap' });
const newsreader = Newsreader({ subsets: ['latin'], variable: '--font-newsreader', display: 'swap', style: ['normal', 'italic'] });

export const metadata: Metadata = {
  title: { default: 'Kraper · Research papers, written and made original', template: '%s · Kraper' },
  description: 'A dual-model research paper assistant. Model I drafts IEEE papers from grounded sources; Model II detects and rewrites anything too close to them.',
  icons: { icon: '/favicon.svg' },
};

export const viewport: Viewport = { themeColor: '#15131d' };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${geist.variable} ${mono.variable} ${instrument.variable} ${newsreader.variable}`}>
      <body className="grain min-h-screen">
        <MotionRoot>
          <Nav />
          <main className="relative">{children}</main>
          <EngineBanner />
        </MotionRoot>
      </body>
    </html>
  );
}
