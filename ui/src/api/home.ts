// Home's one question, `GET /api/v1/home`: this week next to the usual one, fitness, the latest workouts, the records
// of the last 30 days, the streak with four weeks of days, and how many records need a look. Typed from the contract
// (openapi.ts). Asked again when the window comes back: a tab left open overnight must not show yesterday.
import { useQuery } from '@tanstack/react-query'
import { ask } from './freshness'
import type { components } from './openapi'

export type HomeAnswer = components['schemas']['Home']
export type HomeWeek = components['schemas']['HomeWeek']
export type HomeRecord = components['schemas']['HomeRecord']
export type HomeRecordWorkout = components['schemas']['HomeRecordWorkout']
export type HomeProgress = components['schemas']['HomeProgress']
export type HomeDay = components['schemas']['HomeDay']

export const HOME = 'home'

export const homeQuery = {
  queryKey: [HOME], queryFn: ask<HomeAnswer>('/api/v1/home'), refetchOnWindowFocus: true,
}

export function useHome() {
  return useQuery(homeQuery)
}
