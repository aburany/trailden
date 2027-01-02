// The line about the night shown: what was unusual in it, for him, and the hard days before it. On the page "Sleep" and on its
// card on Home, in a file of its own: Home is in the entry chunk, the rest of the page isn't. No colour that judges.
import type { SleepRemark } from '../api/sleep'
import { remarkText } from './sleepText'

export function Remark({ remark, className = '' }: { remark: SleepRemark | null; className?: string }) {
  if (remark === null) return null
  return (
    <p className={`max-w-xl text-base/7 text-pretty text-zinc-950 sm:text-sm/6 dark:text-white ${className}`}
      data-remark={remark.far === null ? 'few' : remark.far.map(({ sign }) => sign).join(' ') || 'nothing'} data-hard-days={remark.hard_days}>
      {remarkText(remark)}
    </p>
  )
}
