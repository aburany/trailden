import { describe, expect, it } from 'vitest'
import type { ChartData } from '../api/workout'
import { channelsOf, hasValues, merged, paceOf, secondAt, windowOf, xValues } from './series'

// A made-up 100-second run in 10-second buckets.
function chart(overrides: Partial<ChartData> = {}): ChartData {
  const n = 10
  const elapsed = Array.from({ length: n }, (_, i) => i * 10 + 4.5)
  return {
    seconds: 100, first_s: 0, last_s: 100, bucket_s: 10, elapsed_s: elapsed,
    distance_m: elapsed.map((t) => Math.round(t * 3 * 10) / 10), distance_total_m: 300,
    channels: {
      speed: { mean: Array(n).fill(3), low: Array(n).fill(2.5), high: Array(n).fill(4) },
      heart_rate: { mean: Array(n).fill(150), low: Array(n).fill(140), high: Array(n).fill(160) },
      power: { mean: Array(n).fill(null), low: Array(n).fill(null), high: Array(n).fill(null) },
    },
    ...overrides,
  }
}

describe('a workout\'s channels', () => {
  it('shows pace for a run as the distance over the mean speed, its band over the highest and lowest speed', () => {
    const [pace, heart] = channelsOf(chart(), 'run')
    expect(pace.name).toBe('Pace')
    expect(pace.inverse).toBe(true)
    expect(pace.mean[0]).toBeCloseTo(1000 / 3)
    expect(pace.low[0]).toBeCloseTo(250) // the fastest speed
    expect(pace.high[0]).toBeCloseTo(400)
    expect(pace.text(333.3)).toBe('5:33 /km')
    expect(heart.name).toBe('Heart rate')
    expect(channelsOf(chart(), 'run').map((c) => c.key)).toEqual(['speed', 'heart_rate']) // no power: hidden
  })

  it('shows speed in km/h for a ride, and no speed at all for strength', () => {
    const [speed] = channelsOf(chart(), 'ride')
    expect(speed.name).toBe('Speed')
    expect(speed.mean[0]).toBeCloseTo(10.8)
    expect(channelsOf(chart(), 'strength').map((c) => c.key)).toEqual(['heart_rate'])
  })

  it('hides a channel of zeros (a strength file\'s speed) and leaves a standstill out of a pace', () => {
    expect(hasValues({ mean: [0, 0, null], low: [0, 0, null], high: [0, 0, null] })).toBe(false)
    expect(hasValues({ mean: [0, 0.1], low: [0, 0], high: [0, 0.2] })).toBe(true)
    expect(paceOf(0, 1000)).toBeNull()
    expect(paceOf(0.3, 1000)).toBeNull() // 55 min/km: a standstill in the bucket
    expect(paceOf(1, 100)).toBe(100)
    const zeros = chart({ channels: { speed: { mean: [0, 0], low: [0, 0], high: [0, 0] } } })
    expect(channelsOf(zeros, 'ride')).toEqual([])
  })
})

describe('a zoom', () => {
  it('puts the window\'s finer buckets into the whole workout\'s', () => {
    const part = chart({
      first_s: 30, last_s: 50, bucket_s: 1,
      elapsed_s: Array.from({ length: 20 }, (_, i) => 30 + i),
      distance_m: Array.from({ length: 20 }, (_, i) => (30 + i) * 3),
      channels: { heart_rate: { mean: Array(20).fill(170), low: Array(20).fill(170), high: Array(20).fill(170) } },
    })
    const both = merged(chart(), part)
    expect(both.elapsed_s).toEqual([4.5, 14.5, 24.5, ...part.elapsed_s, 54.5, 64.5, 74.5, 84.5, 94.5])
    expect(both.channels.heart_rate?.mean.slice(2, 5)).toEqual([150, 170, 170])
    expect(both.channels.speed?.mean.slice(2, 5)).toEqual([3, null, null]) // the window had no speed
    expect(both.bucket_s).toBe(1)
    expect(merged(chart(), null)).toEqual(chart())
  })

  it('asks for the window it shows, in seconds, from time or distance', () => {
    expect(windowOf(chart(), 'time', 30.4, 60.2)).toEqual({ first: 30, last: 61 })
    expect(windowOf(chart(), 'time', -5, 120)).toBeNull() // the whole workout
    expect(windowOf(chart(), 'time', 50, 52)).toEqual({ first: 41, last: 61 }) // at least 20 seconds
    // From 70 m to 150 m: the buckets at 73.5 m (24.5 s) to 133.5 m (44.5 s), and one more on each side.
    expect(windowOf(chart(), 'distance', 70, 150)).toEqual({ first: 14, last: 55 })
  })

  it('finds the second under the pointer', () => {
    expect(secondAt(chart(), 'time', 42.4)).toBe(42)
    expect(secondAt(chart(), 'time', 500)).toBe(99)
    expect(secondAt(chart(), 'distance', 130)).toBe(45) // the bucket at 133.5 m
    expect(xValues(chart(), 'distance')[0]).toBe(13.5)
  })
})
