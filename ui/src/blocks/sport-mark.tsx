// A sport's mark: a small shape of its own in its colour (sport.ts), so it reads without the colour too; hollow for a
// workout entered by hand. Our own, not from Tailwind Plus.
import clsx from 'clsx'
import { SPORTS, type Sport } from '../sport'

export function SportMark({ sport, hollow = false, className }: { sport: Sport; hollow?: boolean; className?: string }) {
  const { mark, colour } = SPORTS[sport]
  return (
    <svg aria-hidden="true" viewBox="0 0 10 10" data-mark={sport} data-hollow={hollow ? '' : undefined}
      className={clsx(className, 'size-2 flex-none overflow-visible', colour)}>
      <path d={mark} fill={hollow ? 'none' : 'currentColor'} stroke="currentColor" strokeWidth={hollow ? 1.6 : 0.5} strokeLinejoin="round" />
    </svg>
  )
}
