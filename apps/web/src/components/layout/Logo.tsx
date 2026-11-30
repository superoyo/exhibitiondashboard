import { Link } from 'react-router-dom';

import { routes } from '@/config/routes';
import { cn } from '@/lib/utils';

/**
 * The Influencer Watch mark: a W drawn as a chart line that rises to end on
 * the Far East Fame Line gold dot. Inline rather than an <img> so it paints
 * with the page (no extra request, no flash) and is the same drawing as
 * /favicon.svg — change one, change the other.
 */
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" aria-hidden="true" className={className}>
      <rect x="2" y="2" width="60" height="60" rx="17" fill="#111111" />
      <polyline
        points="14,25 22.5,44 31.5,29 40.5,44 49.5,20.5"
        fill="none"
        stroke="#ffffff"
        strokeWidth="6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="49.5" cy="20" r="6.4" fill="#F6CB38" />
    </svg>
  );
}

/**
 * Brand lockup: the Far East Fame Line mark (the company), a hairline, then
 * the product — the Influencer Watch mark and wordmark. The company logo is
 * served from /logo.png (was /static/logo.png on the legacy pages).
 *
 * `stacked` puts the product under the company logo instead of beside it, for
 * the sign-in card: side by side the lockup is ~340px, wider than the card.
 */
export function Logo({
  className,
  asLink = true,
  stacked = false,
}: {
  className?: string;
  asLink?: boolean;
  stacked?: boolean;
}) {
  const content = (
    <span
      className={cn(
        'inline-flex whitespace-nowrap',
        stacked ? 'flex-col items-start gap-2' : 'items-center gap-2',
      )}
    >
      <img src="/logo.png" alt="Far East Fame Line" className="h-[52px] w-auto" />
      {!stacked && <span aria-hidden="true" className="h-7 w-px bg-border" />}
      <span className="inline-flex items-center gap-[7px] font-brand text-[1.3125rem] leading-none tracking-[-0.012em] text-[#111111]">
        <BrandMark className="h-[30px] w-[30px] shrink-0" />
        <span>
          <span className="font-medium">Influencer</span>{' '}
          <span className="font-extrabold">Watch</span>
        </span>
      </span>
    </span>
  );

  if (!asLink) {
    return <span className={cn('text-[0.95rem] font-bold', className)}>{content}</span>;
  }

  return (
    <Link
      to={routes.home}
      className={cn('mr-auto text-[0.95rem] font-bold text-foreground no-underline', className)}
    >
      {content}
    </Link>
  );
}
