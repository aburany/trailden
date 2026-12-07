// A page that a later part of step 7 brings.
import { Heading } from '../catalyst/heading'
import { Text } from '../catalyst/text'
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

export function NotFound() {
  return (
    <>
      <Heading>Not found</Heading>
      <Text className="mt-4">There is no such page.</Text>
    </>
  )
}
