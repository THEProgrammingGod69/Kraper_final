'use client';

import Link from 'next/link';
import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';

type Variant = 'primary' | 'ghost' | 'outline' | 'subtle' | 'danger';
type Size = 'sm' | 'md' | 'lg';

const base = 'focus-ring relative inline-flex items-center justify-center gap-2 whitespace-nowrap font-medium transition-[background,color,box-shadow,transform,border-color] duration-300 ease-[cubic-bezier(.16,1,.3,1)] disabled:pointer-events-none disabled:opacity-45 select-none';
const sizes: Record<Size, string> = {
  sm: 'h-8 px-3 text-[13px] rounded-lg',
  md: 'h-10 px-4 text-sm rounded-xl',
  lg: 'h-12 px-6 text-[15px] rounded-2xl',
};
const variants: Record<Variant, string> = {
  primary: 'btn-shine bg-lavender text-ink-900 hover:bg-mist shadow-[0_0_0_1px_rgba(255,255,255,0.2)_inset,0_10px_30px_-12px_rgba(192,183,232,0.6)] hover:shadow-[0_0_0_1px_rgba(255,255,255,0.3)_inset,0_14px_40px_-12px_rgba(192,183,232,0.8)] active:scale-[0.98]',
  ghost: 'text-lavender-soft/80 hover:text-white hover:bg-white/[0.04]',
  outline: 'border hairline-strong text-lavender-soft hover:border-lavender/40 hover:text-white hover:bg-white/[0.03]',
  subtle: 'bg-ink-700/70 text-lavender-soft border hairline hover:bg-ink-600 hover:text-white',
  danger: 'text-copy/90 hover:text-copy hover:bg-copy/10',
};

type Props = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: Size; loading?: boolean; href?: string; icon?: ReactNode };

const Button = forwardRef<HTMLButtonElement, Props>(function Button(
  { variant = 'primary', size = 'md', loading, href, icon, className = '', children, ...rest }, ref,
) {
  const cls = `${base} ${sizes[size]} ${variants[variant]} ${className}`;
  const inner = (<>{loading ? <Loader2 className="h-4 w-4 animate-spin" /> : icon}{children}</>);
  if (href) return <Link href={href} className={cls}>{inner}</Link>;
  return <button ref={ref} className={cls} disabled={loading || rest.disabled} {...rest}>{inner}</button>;
});

export default Button;
