import titles from '@/lib/corpus-titles.json';

/** The real papers the generator retrieves from, scrolling past. */
export default function TitleMarquee() {
  const list = (titles as string[]).filter((t) => t.length < 70);
  const row = [...list, ...list];
  return (
    <div className="relative overflow-hidden border-y hairline py-5 [mask-image:linear-gradient(90deg,transparent,#000_12%,#000_88%,transparent)]">
      <div className="flex w-max animate-marquee gap-10 whitespace-nowrap">
        {row.map((t, i) => (
          <span key={i} className="flex items-center gap-10 font-display text-[19px] italic text-lavender/40">
            {t}<span className="h-1 w-1 rounded-full bg-violet/50" />
          </span>
        ))}
      </div>
    </div>
  );
}
