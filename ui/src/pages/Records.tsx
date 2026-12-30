// The records page, `/records` (step 7c, phase B): what is new (the last 7 days), each sport's records (each effort's
// best three, all-time or in one year, each with its day and a link to its workout), the streaks of days and of weeks,
// the milestones (round numbers reached, the Eddington number, the best month and year: RecordsMilestones.tsx),
// and the totals of the last weeks, months or years, all sports or one. The address says the view
// (`/records?sport=run&year=2026&period=week`): the sport counts for the records and the totals, the year for the
// records, the period for the totals, which can be turned back 12 weeks or months at a time to the first workout's
// (`back`, page fixes S5). Every number is the server's (the cleaned ones); the page says when they may
// change (pending: the records being worked out) and when they come from older maths (outdated).
//
// Swim records fix, part 2: "Check these records", the all-time swim record holders that look wrong (the server's
// `records/check`), each with why and the records it holds, a link to its workout, and two buttons: "Leave out"
// (out of every record; the next holder comes once the records are worked out again) and "It's fine" (off the
// list, a record still). The records come first (report B, B5): the check is one line, "6 workouts to check", and opens
// to a line for each workout, which opens to its records; `/records#check` (Home's note) comes with it open. After it, the workouts left out of the records, each with "Put back". The list to check
// is shown for all sports and for the sports checked (swimming for now), whatever the year; the workouts left out,
// for all sports and for their own (page fixes, C1).
import { TrophyIcon } from '@heroicons/react/20/solid'
import { useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router'
import { useFreshnessAnswer } from '../api/freshness'
import { useMe } from '../api/me'
import {
  PERIODS, RECENT_PERIODS, checkShown, periodCount, recordsHref, totalsPages, useMilestones, useNewRecords, useRecords, useRecordsCheck, useStreaks, useTotals, viewOf,
  type PeriodTotals, type Records as RecordsAnswer, type RecordsCheck, type RecordsView, type StreakDays, type Streaks,
  type TotalsPeriod,
} from '../api/records'
import { useSetRecordsChoice } from '../api/workout'
import { ButtonGroup } from '../blocks/button-group'
import { EmptyState } from '../blocks/empty-state'
import { Fold, HowItWorks } from '../blocks/fold'
import { Stats } from '../blocks/stats'
import { Badge } from '../catalyst/badge'
import { Button } from '../catalyst/button'
import { Field, Label } from '../catalyst/fieldset'
import { Heading, Subheading } from '../catalyst/heading'
import { Link } from '../catalyst/link'
import { Select } from '../catalyst/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../catalyst/table'
import { Text } from '../catalyst/text'
import { duration, formatDay, formatMonth, km, metres, points } from '../format/units'
import { CHECK_REASONS, CHECK_REASONS_SHORT, checkNotice, checkedRecordText, clocksValue, effortName, ordinalPlace, placeText } from '../records'
import { SPORTS, type Sport } from '../sport'
import { saveProblemText } from './editFields'
import { Problem, SaveProblem } from './Problem'
import { MilestonesSection } from './RecordsMilestones'

/** The sport of a totals scope (`sport:run`), or null for all sports. */
function sportOfScope(scope: string): Sport | null {
  const name = scope.startsWith('sport:') ? scope.slice('sport:'.length) : ''
  return Object.hasOwn(SPORTS, name) ? (name as Sport) : null
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`
}

/** Pending and outdated, from any of the page's answers: each said once, at the top (both can hold: a records
 * job waiting while a workout's records are not worked out yet). */
function StateNotices({ answers, updating }: { answers: ({ pending: boolean; outdated: boolean } | undefined)[]; updating: boolean }) {
  const outdated = answers.some((a) => a?.outdated === true)
  const pending = answers.some((a) => a?.pending === true)
  const box = 'mt-6 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10'
  return (
    <>
      {pending && (
        <p data-records-state="pending" className={box}>
          The records are being worked out: what is shown may still change.
        </p>
      )}
      {outdated && (
        <p data-records-state="outdated" className={box}>
          Some records aren&apos;t up to date: they come from an older version of the app&apos;s maths, or a workout
          isn&apos;t worked out yet. {updating ? 'They are being worked out again.' : 'The next update works them out again.'}
        </p>
      )}
    </>
  )
}

function span(streak: StreakDays): string {
  if (streak.first_day === null || streak.last_day === null) return 'none yet'
  return streak.first_day === streak.last_day ? formatDay(streak.first_day) : `${formatDay(streak.first_day)} to ${formatDay(streak.last_day)}`
}

function StreaksSection({ found, sport }: { found: Streaks; sport: Sport | null }) {
  return (
    <section className="mt-10" aria-labelledby="streaks-heading" data-streaks="">
      <Subheading id="streaks-heading">Streaks{sport !== null && ', all sports'}</Subheading>
      <Stats className="mt-3" data-streak-numbers="" stats={[
        { key: 'days-current', name: 'Days in a row now', value: plural(found.days_current.length, 'day', 'days') },
        { key: 'days-longest', name: 'Most days in a row', value: plural(found.days_longest.length, 'day', 'days') },
        { key: 'weeks-current', name: 'Weeks in a row now', value: plural(found.weeks_current.length, 'week', 'weeks') },
        { key: 'weeks-longest', name: 'Most weeks in a row', value: plural(found.weeks_longest.length, 'week', 'weeks') },
      ]} />
      <Text className="mt-2">
        {!found.today_counts && 'Today doesn’t count yet. '}
        {!found.this_week_counts && 'This week doesn’t count yet. '}
        The longest run of days: {span(found.days_longest)}; of weeks: {span(found.weeks_longest)}.
      </Text>
    </section>
  )
}

function WorkoutLink({ id, sport, day }: { id: number; sport: Sport; day: string }) {
  return (
    <Link href={`/workouts/${id}`} className="font-medium text-zinc-950 underline decoration-zinc-950/30 hover:decoration-zinc-950 dark:text-white dark:decoration-white/30">
      {SPORTS[sport].label}, {formatDay(day)}
    </Link>
  )
}

/** What is new in the last 7 days: of every sport, or of the one chosen. */
function NewSection({ sport }: { sport: Sport | null }) {
  const found = useNewRecords()
  const listed = found.data?.records.filter((record) => sport === null || record.sport === sport) ?? []
  return (
    <section className="mt-10" aria-labelledby="new-heading">
      <Subheading id="new-heading">New</Subheading>
      {found.isError && <div className="mt-2"><Problem error={found.error} retry={() => void found.refetch()} /></div>}
      {found.data !== undefined && (
        listed.length === 0 ? (
          <Text className="mt-1" data-new-records="0">
            No new {sport === null ? '' : `${SPORTS[sport].label.toLowerCase()} `}records in the last 7 days.
          </Text>
        ) : (
          <ul className="mt-3 space-y-2 text-sm/6" data-new-records={listed.length}>
            {listed.map((record) => (
              <li key={`${record.workout_id} ${record.effort} ${record.year}`} data-new-record="" className="flex flex-wrap gap-x-2">
                <Badge color="amber">New</Badge>
                <span className="text-zinc-950 dark:text-white">{placeText(record.effort, record.rank_now, record.year)}:</span>
                <span className="tabular-nums text-zinc-700 dark:text-zinc-300">{clocksValue(record)}</span>
                <WorkoutLink id={record.workout_id} sport={record.sport} day={record.day} />
              </li>
            ))}
          </ul>
        )
      )}
    </section>
  )
}

type Suspect = RecordsCheck['suspects'][number]

/** One workout to check: a line with its two buttons, and its records behind a click. Why it is here is said once, for
 * the workout; a record says it again only when there are two reasons. */
function SuspectRow({ suspect, busy, choose }: { suspect: Suspect; busy: boolean; choose: (id: number, choice: 'left_out' | 'fine') => void }) {
  const both = suspect.reasons.length > 1
  return (
    <li data-check-workout={suspect.workout_id} className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 py-3">
      <div className="min-w-0 text-sm/6">
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <WorkoutLink id={suspect.workout_id} sport={suspect.sport} day={suspect.day} />
          {suspect.reasons.map((reason) => <Badge key={reason} color="amber" data-check-reason={reason}>{CHECK_REASONS[reason]}</Badge>)}
        </p>
        <Fold title={plural(suspect.records.length, 'record', 'records')} data-check-records="">
          <ul className="mt-1 space-y-0.5 pl-5 text-zinc-700 tabular-nums dark:text-zinc-300">
            {suspect.records.map((record) => (
              <li key={record.effort} data-check-record={record.effort} data-check-record-reasons={record.reasons.join(' ')}
                className={record.reasons.length === 0 ? 'text-zinc-500 dark:text-zinc-400' : undefined}>
                {checkedRecordText(record)}
                {record.reasons.length === 0 && ' (looks right)'}
                {both && record.reasons.length > 0 && (
                  <span className="text-amber-700 dark:text-amber-400"> ({record.reasons.map((reason) => CHECK_REASONS_SHORT[reason]).join(', ')})</span>
                )}
              </li>
            ))}
          </ul>
        </Fold>
      </div>
      <div className="flex shrink-0 gap-2">
        <Button aria-disabled={busy} data-check-leave-out="" onClick={() => choose(suspect.workout_id, 'left_out')}>Leave out</Button>
        <Button outline aria-disabled={busy} data-check-fine="" onClick={() => choose(suspect.workout_id, 'fine')}>It&apos;s fine</Button>
      </div>
    </li>
  )
}

/** The workouts to check, and the ones left out of the records: a line each, folded shut. */
function CheckSection({ sport }: { sport: Sport | null }) {
  const check = useRecordsCheck()
  const choose = useSetRecordsChoice()
  const { hash } = useLocation()
  const [open] = useState(hash === '#check')
  const [acted, setActed] = useState(false)
  const section = useRef<HTMLElement>(null)
  const found = check.data
  // The last one answered: the section stays for the moment, to say so.
  const shown = found === undefined ? null
    : checkShown(found, sport) ?? (acted && found.sports.length > 0 ? { checked: true, suspects: [], left_out: [] } : null)
  const listed = (shown?.suspects.length ?? 0) + 1000 * (shown?.left_out.length ?? 0)
  // The row he pressed a button of is gone: the focus moves to the section's first line, not to nowhere.
  useEffect(() => {
    if (acted && document.activeElement === document.body) {
      section.current?.querySelector<HTMLElement>('summary, [data-check-none]')?.focus({ preventScroll: true })
    }
  }, [acted, listed])
  if (found === undefined) {
    return check.isError ? <div className="mt-6"><Problem error={check.error} retry={() => void check.refetch()} /></div> : null
  }
  if (shown === null) return null
  const only = sport === null ? '' : `Only ${SPORTS[sport].label}: ` // a count behind the picker says so
  // Busy: said (`aria-disabled`), and a second press does nothing; `disabled` would take the focus away.
  const busy = choose.isPending
  const set = (id: number, choice: 'left_out' | 'fine' | 'none') => {
    if (busy) return
    setActed(true)
    choose.mutate({ id, choice })
  }
  const notice = shown.checked ? checkNotice({ suspects: shown.suspects, pending: found.pending }) : null
  return (
    <section ref={section} id="check" className="mt-6 scroll-mt-4 space-y-2" aria-label="Records to check" data-records-check="">
      {shown.suspects.length > 0 && (
        <Fold open={open} data-check-fold="" title={(
          <Badge color="amber">{only}{plural(shown.suspects.length, 'workout', 'workouts')} to check</Badge>
        )}>
          <Text className="mt-2 max-w-3xl">
            These swim records may come from a wrong recording. Leave a workout out if it is wrong: your next best takes its
            place. Keep it if it is real.
          </Text>
          <ul className="mt-2 divide-y divide-zinc-950/5 dark:divide-white/5" data-check-list={shown.suspects.length}>
            {shown.suspects.map((suspect) => <SuspectRow key={suspect.workout_id} suspect={suspect} busy={busy} choose={set} />)}
          </ul>
        </Fold>
      )}
      {choose.isError && <SaveProblem error={choose.error} what={saveProblemText(choose.error)} shows="the list shows" />}
      {notice === 'pending' && acted && (
        <Text data-check-pending="">The records are being worked out: once they are, your next best is checked the same way.</Text>
      )}
      {notice === 'nothing' && acted && <Text data-check-none="" tabIndex={-1}>Nothing left to check.</Text>}
      {shown.left_out.length > 0 && (
        <Fold title={`${only}${plural(shown.left_out.length, 'workout', 'workouts')} left out of the records`} data-left-out-fold="">
          <ul className="mt-2 space-y-2 pl-5" data-left-out-list={shown.left_out.length}>
            {shown.left_out.map((workout) => (
              <li key={workout.workout_id} data-left-out={workout.workout_id} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 text-sm/6">
                <WorkoutLink id={workout.workout_id} sport={workout.sport} day={workout.day} />
                <Button outline aria-disabled={busy} data-put-back="" onClick={() => set(workout.workout_id, 'none')}>Put back</Button>
              </li>
            ))}
          </ul>
        </Fold>
      )}
    </section>
  )
}

function SportRecordsList({ records, sport, year, titled }: {
  records: RecordsAnswer['sports'][number]
  sport: Sport
  year: number | null
  titled: boolean
}) {
  const twoClocks = records.efforts.some((effort) => effort.entries.some((entry) => entry.race_clock_s !== null))
  return (
    <section className="mt-6" aria-label={`${SPORTS[sport].label} records`} data-record-sport={sport}>
      {titled && <h3 className="text-sm/6 font-semibold text-zinc-950 dark:text-white">{SPORTS[sport].label}</h3>}
      {twoClocks && (
        <Text className="mt-1" data-two-clocks="">
          Two times on a pool swim: swim time is without the rests at the wall, and ranks the swims; the race clock is
          with them.
        </Text>
      )}
      <dl className="mt-2 divide-y divide-zinc-950/5 dark:divide-white/5">
        {records.efforts.map((effort) => (
          <div key={effort.effort} className="grid gap-x-6 gap-y-1 py-3 sm:grid-cols-[11rem_1fr]" data-record-effort={effort.effort}>
            <dt className="text-sm/6 font-medium text-zinc-950 dark:text-white">{effortName(effort.effort)}</dt>
            <dd>
              <ol className="space-y-1 text-sm/6">
                {effort.entries.map((entry) => (
                  <li key={entry.workout_id} className="flex flex-wrap items-baseline gap-x-2" data-record-entry={entry.rank_now}
                    aria-label={placeText(effort.effort, entry.rank_now, year)}>
                    <span className="w-5 text-zinc-500 tabular-nums dark:text-zinc-400">{entry.rank_now}.</span>
                    <span className="min-w-16 font-semibold text-zinc-950 tabular-nums dark:text-white"
                      data-record-clocks={entry.race_clock_s === null ? undefined : 'both'}>
                      {clocksValue({ effort: effort.effort, value: entry.value, unit: entry.unit, race_clock_s: entry.race_clock_s })}
                    </span>
                    <WorkoutLink id={entry.workout_id} sport={sport} day={entry.day} />
                    {entry.new && <Badge color="amber">New</Badge>}
                    {entry.rank_at_time !== entry.rank_now && (
                      <span className="text-zinc-500 dark:text-zinc-400" title="Its place when you did it">was {ordinalPlace(entry.rank_at_time)}</span>
                    )}
                  </li>
                ))}
              </ol>
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

/** A period's name; a week's is its Monday, on a phone the date alone, so the table fits the screen. */
function PeriodName({ period, firstDay }: { period: TotalsPeriod; firstDay: string }) {
  if (period === 'month') return formatMonth(firstDay.slice(0, 7))
  if (period === 'year') return firstDay.slice(0, 4)
  const [weekday, ...date] = formatDay(firstDay).split(' ')
  return <><span className="max-sm:hidden">Week of {weekday} </span>{date.join(' ')}</>
}

function TotalsTable({ rows, period }: { rows: PeriodTotals[]; period: TotalsPeriod }) {
  return (
    <Table dense className="mt-3 [--gutter:--spacing(1)] max-sm:[&_td]:px-1 max-sm:[&_th]:px-1" data-totals-rows={rows.length}>
      <TableHead>
        <TableRow>
          <TableHeader>{period === 'week' ? 'Week' : period === 'month' ? 'Month' : 'Year'}</TableHeader>
          <TableHeader className="text-right">Workouts</TableHeader>
          <TableHeader className="text-right">Distance</TableHeader>
          <TableHeader className="text-right whitespace-normal">Moving time</TableHeader>
          <TableHeader className="text-right max-sm:hidden">Climb</TableHeader>
          <TableHeader className="text-right">Load</TableHeader>
        </TableRow>
      </TableHead>
      <TableBody>
        {[...rows].reverse().map((row) => (
          <TableRow key={row.first_day} data-total={row.first_day}>
            <TableCell><PeriodName period={period} firstDay={row.first_day} /></TableCell>
            <TableCell className="text-right tabular-nums">{row.workouts}</TableCell>
            <TableCell className="text-right tabular-nums">{row.workouts === 0 ? '–' : km(row.distance_m, 1)}</TableCell>
            <TableCell className="text-right tabular-nums">{row.workouts === 0 ? '–' : duration(row.moving_s)}</TableCell>
            <TableCell className="text-right tabular-nums max-sm:hidden">{row.workouts === 0 ? '–' : metres(row.climb_m)}</TableCell>
            <TableCell className="text-right tabular-nums">
              {row.workouts === 0 ? '–' : points(row.load_points)}
              {row.without_points > 0 && <span className="text-zinc-500 dark:text-zinc-400"> *</span>}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

/** The 12 weeks or months after and before the ones shown (the table's newest is on top), back to the first
 * workout's (page fixes, S5). While a page loads its buttons lead nowhere new: the rows shown are the old ones. */
function TotalsPager({ view, oldest, firstWorkout, loading }: {
  view: RecordsView
  oldest: string
  firstWorkout: string | null
  loading: boolean
}) {
  const pages = totalsPages(view, oldest, firstWorkout)
  if (pages === null) return null
  const what = `${RECENT_PERIODS} ${view.period === 'week' ? 'weeks' : 'months'}`
  const button = (key: 'later' | 'earlier', href: string | null, text: string) => (href === null
    ? <Button plain disabled data-totals-page={key}>{text}</Button>
    : <Button plain href={loading ? recordsHref(view) : href} data-totals-page={key}>{text}</Button>)
  return (
    <nav aria-label="Pages of the totals" className="mt-3 flex justify-between gap-x-2" data-totals-back={view.back}>
      {button('later', pages.later, `Later ${what}`)}
      {button('earlier', pages.earlier, `Earlier ${what}`)}
    </nav>
  )
}

export default function Records() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const view = viewOf(params)
  const go = (change: Partial<RecordsView>) => void navigate(recordsHref({ ...view, ...change }))
  const me = useMe()
  const records = useRecords(view.sport, view.year)
  const streaks = useStreaks()
  const milestones = useMilestones()
  const count = me.data === undefined ? null : periodCount(view.period, me.data.today, me.data.first_workout_day)
  const totals = useTotals(view.period, count, view.sport, view.back * RECENT_PERIODS)
  const freshness = useFreshnessAnswer()

  if (me.data?.first_workout_day === null) {
    return (
      <>
        <Heading>Records</Heading>
        <EmptyState icon={TrophyIcon} title="No workouts yet" className="mt-10" data-empty="records">
          Records, streaks, milestones and totals come from the workouts: once there are some, they show here.
        </EmptyState>
      </>
    )
  }
  const index = records.data?.index ?? []
  const sports = [...new Set<Sport>([...index.map((item) => item.sport), ...(view.sport === null ? [] : [view.sport])])]
  const years = [...new Set<number>([
    ...index.filter((item) => view.sport === null || item.sport === view.sport).flatMap((item) => item.years),
    ...(view.year === null ? [] : [view.year]),
  ])].sort((a, b) => b - a)
  const anyWithoutPoints = totals.data?.totals.some((row) => row.without_points > 0) ?? false
  // The headings name the answer shown, never the new choice over the old answer while it loads (the answers
  // keep the previous one meanwhile): review of 7c, C6. "Loading…" says a new one is coming.
  const shownRecords = records.data
  const shownTotals = totals.data
  const totalsSport = shownTotals === undefined ? view.sport : sportOfScope(shownTotals.scope)
  // The year of the records shown: the answer's (null: all-time), not `??` the address's (an all-time answer is
  // null too).
  const recordsYear = shownRecords === undefined ? view.year : shownRecords.year
  return (
    <div data-records-page={view.sport ?? 'all'} data-records-year={view.year ?? 'all'} data-records-period={view.period}>
      <Heading>Records</Heading>
      <HowItWorks className="mt-2">
        <p>Best times run on the clock, pauses included. Only a pool swim with recorded lengths leaves out the rests at the wall.
          Its race clock counts them, and may come from another part of the same swim.</p>
        <p>The longest time, the streaks, the milestones and the totals count moving time.</p>
        <p>A stretch by car or lift never counts, except the lifts of a ski day.</p>
        <p>&ldquo;Was 1st&rdquo; is the place a workout had when you did it.</p>
        <p>A day counts for a streak with 10 minutes of moving time, all sports together; a week with one such day.</p>
        <p>A milestone&apos;s day is the day of the workout that brought the sum to it: an older workout that comes in later can move it.</p>
      </HowItWorks>
      <StateNotices answers={[records.data, streaks.data, milestones.data, totals.data]} updating={freshness.data?.pending === true} />

      <Field className="mt-6 w-full sm:w-72">
        <Label>Sport</Label>
        <Select name="sport" value={view.sport ?? ''} onChange={(event) => go({ sport: (event.target.value || null) as Sport | null, back: 0 })}>
          <option value="">All sports</option>
          {sports.map((sport) => <option key={sport} value={sport}>{SPORTS[sport].label}</option>)}
        </Select>
      </Field>

      <CheckSection sport={view.sport} />

      <NewSection sport={view.sport} />

      <section className="mt-10" aria-labelledby="records-heading"
        data-records-of={shownRecords === undefined ? '' : `${shownRecords.sport ?? 'all'}:${shownRecords.year ?? 'all'}`}>
        <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
          <Subheading id="records-heading" data-records-heading="">
            Best three of each effort{recordsYear === null ? ', all-time' : ` of ${recordsYear}`}
            {shownRecords !== undefined && shownRecords.sport !== null && `, ${SPORTS[shownRecords.sport].label.toLowerCase()}`}
            {records.isPlaceholderData && <span className="ml-2 font-normal text-zinc-500 dark:text-zinc-400">Loading…</span>}
          </Subheading>
          <Field className="w-full sm:w-48">
            <Label>Year</Label>
            <Select name="year" value={view.year === null ? '' : String(view.year)} onChange={(event) => go({ year: event.target.value === '' ? null : Number(event.target.value) })}>
              <option value="">All-time</option>
              {years.map((year) => <option key={year} value={String(year)}>{year}</option>)}
            </Select>
          </Field>
        </div>
        {records.isError && <div className="mt-4"><Problem error={records.error} retry={() => void records.refetch()} /></div>}
        {shownRecords !== undefined && shownRecords.sports.length === 0 && (
          <Text className="mt-3" data-records-none="">
            No records {shownRecords.sport === null ? '' : `for ${SPORTS[shownRecords.sport].label.toLowerCase()} `}
            {shownRecords.year === null ? 'yet' : `in ${shownRecords.year}`}.
          </Text>
        )}
        {shownRecords?.sports.map((one) => (
          <SportRecordsList key={one.sport} records={one} sport={one.sport} year={shownRecords.year} titled={shownRecords.sport === null} />
        ))}
      </section>

      {streaks.isError && <div className="mt-8"><Problem error={streaks.error} retry={() => void streaks.refetch()} /></div>}
      {streaks.data !== undefined && <StreaksSection found={streaks.data} sport={view.sport} />}

      {milestones.isError && <div className="mt-8"><Problem error={milestones.error} retry={() => void milestones.refetch()} /></div>}
      {milestones.data !== undefined && <MilestonesSection found={milestones.data} sport={view.sport} />}

      <section className="mt-10" aria-labelledby="totals-heading" data-totals={view.period}>
        <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
          <Subheading id="totals-heading" data-totals-heading="">
            Totals{totalsSport === null ? ', all sports' : `, ${SPORTS[totalsSport].label.toLowerCase()}`}
            {totals.isPlaceholderData && <span className="ml-2 font-normal text-zinc-500 dark:text-zinc-400">Loading…</span>}
          </Subheading>
          <ButtonGroup label="Totals by" chosen={view.period} data-periods=""
            choices={PERIODS.map((p) => ({ key: p.key, label: p.label, href: recordsHref({ ...view, period: p.key, back: 0 }) }))} />
        </div>
        {/* Without the first workout's day the totals can't be asked for. */}
        {me.isError && me.data === undefined && <div className="mt-4"><Problem error={me.error} retry={() => void me.refetch()} /></div>}
        {totals.isError && <div className="mt-4"><Problem error={totals.error} retry={() => void totals.refetch()} /></div>}
        {shownTotals !== undefined && shownTotals.period === view.period && <TotalsTable rows={shownTotals.totals} period={shownTotals.period} />}
        {shownTotals !== undefined && shownTotals.period === view.period && shownTotals.totals.length > 0 && (
          <TotalsPager view={view} oldest={shownTotals.totals[0].first_day} firstWorkout={me.data?.first_workout_day ?? null}
            loading={totals.isPlaceholderData} />
        )}
        {anyWithoutPoints && (
          <Text className="mt-2">* Some workouts of this period have no load yet: their points are not in it.</Text>
        )}
      </section>
    </div>
  )
}
