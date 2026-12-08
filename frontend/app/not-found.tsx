import Button from '@/components/ui/Button';

export default function NotFound() {
  return (
    <div className="grid min-h-[80vh] place-items-center px-6 pt-16 text-center">
      <div>
        <p className="label-mono">404</p>
        <h1 className="mt-3 font-display text-6xl text-white">This page was never <em className="text-lavender">written</em>.</h1>
        <p className="mt-4 text-lavender/60">The link may be old, or the paper was deleted.</p>
        <div className="mt-8"><Button href="/">Back home</Button></div>
      </div>
    </div>
  );
}
