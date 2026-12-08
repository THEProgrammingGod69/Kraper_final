'use client';

import { useEffect, useRef, type InputHTMLAttributes, type ReactNode, type TextareaHTMLAttributes } from 'react';

export function Label({ children, hint, required, htmlFor }: { children: ReactNode; hint?: ReactNode; required?: boolean; htmlFor?: string }) {
  return (
    <div className="mb-2 flex items-baseline justify-between gap-4">
      <label htmlFor={htmlFor} className="text-[13px] font-medium text-lavender-soft">
        {children}{required && <span className="ml-1 text-violet">*</span>}
      </label>
      {hint && <span className="text-[12px] text-lavender/45">{hint}</span>}
    </div>
  );
}

const fieldCls = 'focus-ring w-full rounded-xl border hairline bg-ink-950/50 px-3.5 text-[14.5px] text-white placeholder:text-lavender/25 transition-[border-color,background] duration-200 hover:border-[var(--line-strong)] focus:border-lavender/40 focus:bg-ink-950/70';

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={`${fieldCls} h-11 ${props.className ?? ''}`} />;
}

/** Textarea that grows with its content. */
export function Textarea({ minRows = 3, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement> & { minRows?: number }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.max(el.scrollHeight, minRows * 24 + 22)}px`;
  }, [props.value, minRows]);
  return <textarea ref={ref} rows={minRows} {...props} className={`${fieldCls} resize-none py-3 leading-6 ${props.className ?? ''}`} />;
}

export function Counter({ value, soft = 400 }: { value: string; soft?: number }) {
  const n = value.trim() ? value.trim().split(/\s+/).length : 0;
  return <span className={`font-mono text-[11px] ${n > soft ? 'text-para' : 'text-lavender/35'}`}>{n} words</span>;
}
