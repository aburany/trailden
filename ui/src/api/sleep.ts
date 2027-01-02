// The page "Sleep": `GET /api/v1/sleep` (last night with what is usual, a year of nights and loads, the months), the
// nights of a month, one night from the mat and the ResMed machine together, and `POST sleep/look`: a page opened in the morning, with last night not here yet, asks for it. The
// server says when (`now.look`) and decides whether anything is fetched; Home does the same with its own answer. While
// a fetch runs the page asks again every few seconds, so the night comes in by itself. Typed from the contract
// (openapi.ts).
import { keepPreviousData, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { request } from './client'
import { ask } from './freshness'
import type { components } from './openapi'

export type Sleep = components['schemas']['Sleep']
export type SleepNow = components['schemas']['SleepNow']
export type SleepLast = components['schemas']['SleepLast']
export type SleepLatest = components['schemas']['SleepLatest']
export type SleepRemark = components['schemas']['SleepRemark']
export type SleepNight = components['schemas']['SleepNight']
export type SleepBeside = components['schemas']['SleepBeside']
export type SleepUsual = components['schemas']['SleepUsual']
export type SleepUsuals = components['schemas']['SleepUsuals']
export type SleepOneNight = components['schemas']['SleepOneNight']
export type SleepMachineNight = components['schemas']['SleepMachineNight']
export type SleepMachineShort = components['schemas']['SleepMachineShort']
export type SleepLine = components['schemas']['SleepLine']
export type SleepEvent = components['schemas']['SleepEvent']
export type SleepMonthDays = components['schemas']['SleepMonthDays']

export const SLEEP = 'sleep'
export const POLL_NIGHT_MS = 5_000

/** How often a page asks again: while a fetch runs that may bring last night; else never by itself. */
export function nightInterval(now: SleepNow | undefined): number | false {
  return now?.running === true && now.situation !== 'here' ? POLL_NIGHT_MS : false
}

export const sleepQuery = {
  queryKey: [SLEEP], queryFn: ask<Sleep>('/api/v1/sleep'),
  refetchOnWindowFocus: true, // left open overnight: it must not show the night before
  refetchInterval: (query: { state: { data: Sleep | undefined } }) => nightInterval(query.state.data?.now),
}

export function useSleep() {
  return useQuery(sleepQuery)
}

export const sleepMonthQuery = (month: string) => ({
  queryKey: [SLEEP, 'month', month],
  queryFn: ask<SleepMonthDays>(`/api/v1/sleep/month?${new URLSearchParams({ month })}`),
})

export function useSleepMonth(month: string | null) {
  return useQuery({ ...sleepMonthQuery(month ?? ''), enabled: month !== null, placeholderData: keepPreviousData })
}

export const sleepNightQuery = (day: string) => ({
  queryKey: [SLEEP, 'night', day],
  queryFn: ask<SleepOneNight>(`/api/v1/sleep/night?${new URLSearchParams({ day })}`),
})

/** One night. Another day's is never shown in its place while it loads. */
export function useSleepNight(day: string) {
  return useQuery(sleepNightQuery(day))
}

export function lookForLastNight(): Promise<SleepNow> {
  return request<SleepNow>('POST', '/api/v1/sleep/look', {})
}

/** The answer in what the page Sleep and Home hold. Asked is asked: `look` is off until the server is read again. */
export function afterLook(client: QueryClient, answer: SleepNow): void {
  const now: SleepNow = { ...answer, look: false }
  client.setQueryData<Sleep>([SLEEP], (held) => held === undefined ? held : { ...held, now })
  client.setQueryData<components['schemas']['Home']>(['home'], (held) => held === undefined ? held : { ...held, sleep: now })
}

/** Asks for last night when the answer the page shows says so. `answeredAt`: when it came, so that a call that failed
 * is made again after the next answer, and not before. Nothing is said about a failure: last night just isn't here. */
export function useLook(now: SleepNow | undefined, answeredAt: number): void {
  const client = useQueryClient()
  const asking = useRef(false)
  const look = now?.look === true
  useEffect(() => {
    if (!look || asking.current) return
    asking.current = true
    lookForLastNight().then((answer) => afterLook(client, answer), () => undefined).finally(() => { asking.current = false })
  }, [client, look, answeredAt])
}
