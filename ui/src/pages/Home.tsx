// Home: what `GET me` says. The first page every visit loads.
import { DescriptionDetails, DescriptionList, DescriptionTerm } from '../catalyst/description-list'
import { Heading, Subheading } from '../catalyst/heading'
import { Text, TextLink } from '../catalyst/text'
import { useMe } from '../api/me'
import { formatDay } from '../format/units'
import { Problem, RefreshProblem } from './Problem'

export default function Home() {
  const me = useMe()
  if (me.isPending) return <Text>Loading…</Text>
  if (me.data === undefined) return <Problem error={me.error} retry={() => void me.refetch()} />
  const { email, home_zone, today, counts, first_workout_day, last_workout_day, release } = me.data
  return (
    <>
      <RefreshProblem query={me} />
      <Heading>Trailden</Heading>
      <Text className="mt-2">Signed in as {email}.</Text>
      {counts.workouts === 0 ? (
        <div className="mt-8 rounded-lg border border-dashed border-zinc-300 p-6 dark:border-zinc-700" data-empty="workouts">
          <Subheading>No workouts yet</Subheading>
          <Text className="mt-2">
            Workouts appear here once files are imported and processed.
            {counts.files_waiting > 0 && ` ${counts.files_waiting} file(s) are waiting for the worker.`}
          </Text>
        </div>
      ) : null}
      <DescriptionList className="mt-8">
        <DescriptionTerm>Today</DescriptionTerm>
        <DescriptionDetails>{formatDay(today)}</DescriptionDetails>
        <DescriptionTerm>Home time zone</DescriptionTerm>
        <DescriptionDetails>
          {home_zone} (<TextLink href="/settings">change</TextLink>)
        </DescriptionDetails>
        <DescriptionTerm>Workouts</DescriptionTerm>
        <DescriptionDetails>{counts.workouts}</DescriptionDetails>
        <DescriptionTerm>First workout</DescriptionTerm>
        <DescriptionDetails>{formatDay(first_workout_day)}</DescriptionDetails>
        <DescriptionTerm>Last workout</DescriptionTerm>
        <DescriptionDetails>{formatDay(last_workout_day)}</DescriptionDetails>
        <DescriptionTerm>Files waiting</DescriptionTerm>
        <DescriptionDetails>{counts.files_waiting}</DescriptionDetails>
        <DescriptionTerm>Files refused</DescriptionTerm>
        <DescriptionDetails>{counts.files_failed}</DescriptionDetails>
        <DescriptionTerm>Release</DescriptionTerm>
        <DescriptionDetails>{release ?? 'unknown'}</DescriptionDetails>
      </DescriptionList>
    </>
  )
}
