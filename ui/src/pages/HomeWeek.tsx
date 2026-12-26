// Home, this week: Monday to today next to his usual week up to the same day, side by side as numbers. No colour and
// no word says that more is better or worse.
import type { HomeWeek as Week } from '../api/home'
import { Stats } from '../blocks/stats'
import { Subheading } from '../catalyst/heading'
import { Text } from '../catalyst/text'
import { usualText, weekPending, weekSpan, weekStats } from './homeText'

export function HomeWeek({ week }: { week: Week }) {
  const pending = weekPending(week)
  return (
    <section aria-labelledby="week-heading" data-home="week" data-week-start={week.start} data-week-through={week.through}>
      <Subheading id="week-heading">This week</Subheading>
      <Text className="mt-1">{weekSpan(week)}{week.workouts === 0 ? ': no workout yet.' : '.'}</Text>
      {pending !== null && <Text className="mt-1" data-week-pending="">{pending}</Text>}
      <Stats className="mt-3" data-week-numbers="" stats={weekStats(week)} />
      <Text className="mt-2" data-usual={week.usual === null ? 'none' : String(week.weeks)}>{usualText(week)}</Text>
    </section>
  )
}
