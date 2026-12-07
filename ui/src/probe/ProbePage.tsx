// The probe (step 7.0): a map and a chart drawn under the real content policy, so the browser check
// (scripts/browser-check.mjs) settles what the policy must allow before the real pages use either. Linked from
// nowhere. Each part says when it is drawn (data-probe-map / data-probe-chart = "ready").
import { Suspense } from 'react'
import { Heading, Subheading } from '../catalyst/heading'
import { Text } from '../catalyst/text'
import { lazyPage } from '../lazyPage'

const MapProbe = lazyPage(() => import('./MapProbe'))
const ChartProbe = lazyPage(() => import('./ChartProbe'))

export default function ProbePage() {
  return (
    <>
      <Heading>Probe</Heading>
      <Text className="mt-2">A made-up line on the map and a made-up series on a chart.</Text>
      <Subheading className="mt-8">Map</Subheading>
      <Suspense fallback={<Text>Loading the map…</Text>}>
        <MapProbe />
      </Suspense>
      <Subheading className="mt-8">Chart</Subheading>
      <Suspense fallback={<Text>Loading the chart…</Text>}>
        <ChartProbe />
      </Suspense>
    </>
  )
}
