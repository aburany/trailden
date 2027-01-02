// Home's cards: the ones he chose, below what every Home has, in the order he added them; the app's one suggestion, where
// a card would go; and the dialog "Cards on Home" with a switch for each.
//
// **Nothing moves by itself.** A suggestion shows only when it is there as Home opens: one that comes later waits for the
// next time (or the next day). Answered, its place stays as high as it was: "Not now" and "Hide it" leave a line there, a
// card he adds comes into that very place, and a card hidden so leaves its own place empty until Home is left. The plain
// bars are HTML: Home loads no chart library.
import { AdjustmentsHorizontalIcon } from '@heroicons/react/16/solid'
import { useRef, useState, type ReactNode } from 'react'
import { useSayOfCard, type CardSaid, type HomeCard, type HomeCardKey, type HomeCards as Cards, type HomeSportCard, type HomeSuggestion, type HomeWeightCard } from '../api/home'
import type { SleepLatest, SleepNow } from '../api/sleep'
import { SportMark } from '../blocks/sport-mark'
import { StackedList } from '../blocks/stacked-list'
import { Stats } from '../blocks/stats'
import { Button } from '../catalyst/button'
import { Dialog, DialogActions, DialogBody, DialogDescription, DialogTitle } from '../catalyst/dialog'
import { Label } from '../catalyst/fieldset'
import { Subheading } from '../catalyst/heading'
import { Switch, SwitchField, SwitchGroup } from '../catalyst/switch'
import { Text, TextLink } from '../catalyst/text'
import type { Day } from '../format/units'
import { SPORTS } from '../sport'
import {
  CARDS_ON_HOME, allOf, answeredText, barsText, cardName, cardPending, sleepCardText, sleepStats, suggestionText, weekBars, weightStats, yearStats,
} from './homeCardsText'
import { WorkoutRow } from './HomeLists'
import { SaveProblem } from './Problem'
import { Remark } from './SleepRemark'

const SMALL = 'text-xs/5 text-zinc-500 dark:text-zinc-400'
const NOT_KNOWN = 'This card isn’t known any more. Reload the page.'

/** The last weeks as bars, this one last. The highest week fills the height; the line under them is no distance. */
function Bars({ card }: { card: HomeSportCard }) {
  const bars = weekBars(card)
  return (
    <div className="mt-4" data-card-bars="">
      <ol className="flex h-16 items-end gap-2 border-b border-zinc-950/10 sm:gap-3 dark:border-white/15" aria-label={`The last ${bars.length} weeks`}>
        {bars.map((bar) => (
          <li key={bar.start} title={bar.words} className="flex h-full flex-1 items-end" data-bar={bar.start} data-bar-height={bar.height}>
            <span aria-hidden="true" className={`w-full rounded-t-sm bg-current ${SPORTS[card.sport].colour}`} style={{ height: `${bar.height}%` }} />
            <span className="sr-only">{bar.words}</span>
          </li>
        ))}
      </ol>
      <p aria-hidden="true" className={`mt-1 flex justify-between ${SMALL}`}><span>{barsText(card)}</span><span>This week</span></p>
    </div>
  )
}

function SportCardView({ card }: { card: HomeSportCard }) {
  const pending = cardPending(card)
  return (
    <>
      <Stats className="mt-3" data-card-numbers="" stats={yearStats(card)} />
      <Bars card={card} />
      {pending !== null && <Text className="mt-1" data-card-pending="">{pending}</Text>}
      <StackedList className="mt-2"><WorkoutRow workout={card.latest} sport={false} /></StackedList>
      <Text className="mt-1"><TextLink href={`/workouts?sport=${card.sport}`}>{allOf(card.sport)}</TextLink></Text>
    </>
  )
}

function WeightCardView({ card }: { card: HomeWeightCard }) {
  return (
    <>
      <Stats className="mt-3" data-card-numbers="" stats={weightStats(card)} />
      <Text className="mt-2">4 and 12 weeks: how much the smoothed weight changed. <TextLink href="/weight">Weight</TextLink></Text>
    </>
  )
}

/** Last night, or the last one there is: said which, and first what was unusual in it. When it isn't last night, which one
 * it is stands above that line, which would read as if it were about last night. */
function SleepCardView({ last, now, today }: { last: SleepLatest; now: SleepNow; today: Day }) {
  const isLastNight = last.day.day === today
  const which = (
    <Text className={isLastNight ? 'mt-2' : 'mt-1'} data-sleep-situation={now.situation}>
      {sleepCardText(last, now, today)} <TextLink href="/sleep">Sleep</TextLink>
    </Text>
  )
  return (
    <>
      {!isLastNight && which}
      <Remark remark={last.remark} className={isLastNight ? 'mt-1' : 'mt-2'} />
      <Stats className="mt-3" data-card-numbers="" stats={sleepStats(last)} />
      {isLastNight && which}
    </>
  )
}

function CardView({ card, now, today }: { card: HomeCard; now: SleepNow; today: Day }) {
  return (
    <section aria-labelledby={`card-${card.key}`} data-home-card={card.key}>
      <Subheading id={`card-${card.key}`} className="flex items-center gap-x-2">
        {card.sport !== null && <SportMark sport={card.sport.sport} />}{cardName(card.key)}
      </Subheading>
      {card.sport !== null && <SportCardView card={card.sport} />}
      {card.weight !== null && <WeightCardView card={card.weight} />}
      {card.sleep !== null && <SleepCardView last={card.sleep} now={now} today={today} />}
    </section>
  )
}

const PLACE = 'rounded-lg border-2 border-dashed border-zinc-950/10 p-6 dark:border-white/15'

/** The switches. A press while one is being saved does nothing; the switch pressed shows its new state at once. */
function CardsDialog({ cards, onClose }: { cards: Cards; onClose: () => void }) {
  const save = useSayOfCard()
  return (
    <Dialog open onClose={onClose} size="sm">
      <DialogTitle>{CARDS_ON_HOME}</DialogTitle>
      <DialogDescription>They stand below the rest of Home, in the order you switch them on.</DialogDescription>
      <DialogBody>
        <SwitchGroup data-card-switches="">
          {cards.choices.map(({ key, shown }) => (
            <SwitchField key={key}>
              <Label>{cardName(key)}</Label>
              <Switch checked={save.isPending && save.variables.key === key ? save.variables.say === 'show' : shown}
                aria-disabled={save.isPending} data-card-switch={key}
                onChange={(on: boolean) => { if (!save.isPending) save.mutate({ key, say: on ? 'show' : 'hide' }) }} />
            </SwitchField>
          ))}
        </SwitchGroup>
        <div role="status">
          {save.isError && <div className="mt-6"><SaveProblem error={save.error} what={NOT_KNOWN} shows="this list shows" /></div>}
        </div>
      </DialogBody>
      <DialogActions><Button onClick={onClose} data-cards-done="">Done</Button></DialogActions>
    </Dialog>
  )
}

/** What he pressed, and what the page keeps of it until it is left: how high the suggestion was, and, of a card to
 * hide, where it stood and how high it was. */
type Pressed = CardSaid & { height: number; gone: { at: number; height: number } | null }

export function HomeCards({ cards, sleep: now, today }: { cards: Cards; sleep: SleepNow; today: Day }) {
  const [offered] = useState<HomeSuggestion | null>(cards.suggestion) // as Home opened
  const [pressed, setPressed] = useState<Pressed | null>(null)
  const [choosing, setChoosing] = useState(false)
  const save = useSayOfCard()
  const place = useRef<HTMLDivElement>(null)
  const grid = useRef<HTMLDivElement>(null)

  const say = (key: HomeCardKey, word: CardSaid['say']) => {
    if (save.isPending) return
    const at = cards.cards.findIndex((card) => card.key === key)
    const own = grid.current?.querySelector<HTMLElement>(`[data-home-card="${key}"]`)
    setPressed({
      key, say: word, height: place.current?.offsetHeight ?? 0,
      gone: word === 'hide' && at >= 0 && own ? { at, height: own.offsetHeight } : null,
    })
    // The pressed button goes away: the focus stays where the answer is.
    save.mutate({ key, say: word }, { onSuccess: () => place.current?.focus({ preventScroll: true }) })
  }

  const added = pressed?.say === 'show' ? cards.cards.find((card) => card.key === pressed.key) : undefined
  const placeView = offered !== null && (
    <div key="place" ref={place} tabIndex={-1} className="outline-hidden" data-suggestion-place="">
      {added !== undefined ? <CardView card={added} now={now} today={today} /> : inPlace()}
    </div>
  )
  /** The suggestion, or the line that answers him. */
  function inPlace(): ReactNode {
    const { suggestion } = cards
    if (offered === null) return null
    // The words are of the newest answer, as long as it still suggests the same.
    const still = suggestion?.key === offered.key && suggestion.show === offered.show
    if (pressed !== null && (save.isSuccess || !still)) {
      // Changed again since, with the switches: the line would say the opposite, so it goes and its place stays.
      const now = cards.choices.find((choice) => choice.key === pressed.key)?.shown ?? false
      const holds = pressed.say === 'not-now' || now === (pressed.say === 'show')
      return (
        <div className={holds ? PLACE : `${PLACE} invisible`} style={{ minHeight: pressed.height }}
          data-suggestion-answered={pressed.say} data-answer-holds={String(holds)}>
          <Text>{answeredText(pressed.key, pressed.say)}</Text>
        </div>
      )
    }
    return (
      // No longer true (answered elsewhere, or the numbers wait): unseen, and its place stays.
      <section aria-label="A suggestion" className={still ? PLACE : `${PLACE} invisible`} data-suggestion={offered.key}
        data-suggestion-show={String(offered.show)} data-suggestion-holds={String(still)}>
        <p className="text-sm/6 text-pretty text-zinc-700 dark:text-zinc-300">{suggestionText(still ? suggestion : offered)}</p>
        <div className="mt-4 flex flex-wrap gap-3">
          <Button outline aria-disabled={save.isPending} data-suggestion-do="" onClick={() => say(offered.key, offered.show ? 'show' : 'hide')}>
            {offered.show ? 'Show it' : 'Hide it'}
          </Button>
          <Button plain aria-disabled={save.isPending} data-suggestion-not-now="" onClick={() => say(offered.key, 'not-now')}>Not now</Button>
        </div>
        {save.isError && <div className="mt-4"><SaveProblem error={save.error} what={NOT_KNOWN} shows="Home shows" /></div>}
      </section>
    )
  }

  const items: ReactNode[] = cards.cards.map((card) => card === added ? placeView : <CardView key={card.key} card={card} now={now} today={today} />)
  if (added === undefined) items.push(placeView)
  if (pressed?.gone && !cards.cards.some((card) => card.key === pressed.key)) {
    items.splice(pressed.gone.at, 0, <div key="gone" data-card-gone="" style={{ minHeight: pressed.gone.height }} />)
  }
  return (
    <div data-home-cards={cards.cards.map((card) => card.key).join(' ')}>
      {items.some((item) => item !== false) && (
        <div ref={grid} className="mt-12 grid grid-cols-1 gap-x-12 gap-y-12 lg:grid-cols-2">{items}</div>
      )}
      {cards.choices.length > 0 && (
        <Button plain className="-ml-3 mt-8" onClick={() => setChoosing(true)} data-cards-open="">
          <AdjustmentsHorizontalIcon />{CARDS_ON_HOME}
        </Button>
      )}
      {choosing && <CardsDialog cards={cards} onClose={() => setChoosing(false)} />}
    </div>
  )
}
