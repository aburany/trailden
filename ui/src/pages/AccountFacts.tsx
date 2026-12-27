// The account's plain facts (they were Home's until it became the dashboard): who is signed in, how many workouts and
// files there are, and the release. A section of Settings; the zone and the thresholds have theirs above it.
import { useMe } from '../api/me'
import { DescriptionDetails, DescriptionList, DescriptionTerm } from '../catalyst/description-list'
import { Subheading } from '../catalyst/heading'
import { formatDay } from '../format/units'

export function AccountFacts() {
  const { data } = useMe()
  if (data === undefined) return null // the page says it is loading, or why it can't
  const { email, counts, first_workout_day, last_workout_day, release } = data
  const facts: [string, string][] = [
    ['Signed in as', email],
    ['Workouts', String(counts.workouts)],
    ['First workout', formatDay(first_workout_day)],
    ['Last workout', formatDay(last_workout_day)],
    // Only when there is something to know.
    ...(counts.files_waiting > 0 ? [['Files waiting', String(counts.files_waiting)] as [string, string]] : []),
    ...(counts.files_failed > 0 ? [['Files refused', String(counts.files_failed)] as [string, string]] : []),
    ['Release', release ?? 'unknown'],
  ]
  return (
    <section className="mt-12 max-w-md" data-account-facts="">
      <Subheading>Account</Subheading>
      <DescriptionList className="mt-2">
        {facts.map(([term, value]) => [
          <DescriptionTerm key={term}>{term}</DescriptionTerm>,
          <DescriptionDetails key={`${term}-value`} className="wrap-anywhere">{value}</DescriptionDetails>,
        ])}
      </DescriptionList>
    </section>
  )
}
