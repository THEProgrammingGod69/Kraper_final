import Link from 'next/link';
import { Logo } from './Logo';

export default function Footer() {
  return (
    <footer className="relative border-t hairline">
      <div className="mx-auto grid max-w-[1400px] gap-10 px-5 py-14 md:grid-cols-[1.4fr_1fr_1fr] md:px-8">
        <div>
          <Logo />
          <p className="mt-4 max-w-sm text-[13.5px] leading-relaxed text-lavender/55">
            A dual-model research paper assistant. Model I drafts from grounded sources; Model II makes every sentence your own.
          </p>
        </div>
        <div>
          <p className="label-mono mb-4">Product</p>
          <ul className="space-y-2.5 text-[13.5px] text-lavender/70">
            <li><Link href="/studio/" className="hover:text-white">Studio</Link></li>
            <li><Link href="/library/" className="hover:text-white">Library</Link></li>
            <li><Link href="/conferences/" className="hover:text-white">Conference radar</Link></li>
            <li><Link href="/journals/" className="hover:text-white">Journal finder</Link></li>
            <li><Link href="/recommend/" className="hover:text-white">Idea recommender</Link></li>
            <li><Link href="/#pipeline" className="hover:text-white">How the pipeline works</Link></li>
          </ul>
        </div>
        <div>
          <p className="label-mono mb-4">Team</p>
          <ul className="space-y-2.5 text-[13.5px] text-lavender/70">
            <li>Arnav Sirse</li>
            <li>Arya Ambekar</li>
            <li className="text-lavender/40">EDI, Semester V</li>
          </ul>
        </div>
      </div>
      <div className="mx-auto flex max-w-[1400px] items-center justify-between border-t hairline px-5 py-5 text-[12px] text-lavender/35 md:px-8">
        <span>© {new Date().getFullYear()} Kraper</span>
        <span className="font-mono">v3.0 · dual-model pipeline</span>
      </div>
    </footer>
  );
}
