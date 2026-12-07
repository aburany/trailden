// A page that a later part of step 7 brings.
import { Heading } from '../catalyst/heading'
import { Text, TextLink } from '../catalyst/text'
import type { Page } from '../layout/nav'

export function Placeholder({ page }: { page: Page }) {
  return (
    <>
      <Heading>{page.label}</Heading>
      <Text className="mt-4" data-placeholder={page.step}>
        Not built yet. This page comes in step {page.step}: {page.what}.
      </Text>
    </>
  )
}

/** `/workouts/<id>`: a workout's own page comes in step 7b; the list and the calendar link here already. */
export function WorkoutPlaceholder() {
  return (
    <>
      <Heading>Workout</Heading>
      <Text className="mt-4" data-placeholder="7b">
        Not built yet. A workout&apos;s own page comes in step 7b: its numbers, laps, map and charts.
      </Text>
      <Text className="mt-2">
        <TextLink href="/workouts">Back to the workouts</TextLink>
      </Text>
    </>
  )
}

export function NotFound() {
  return (
    <>
      <Heading>Not found</Heading>
      <Text className="mt-4">There is no such page.</Text>
    </>
  )
}
