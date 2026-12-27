"""My own made-up histories, written without the builder's generator. One sport per life; a thing happens at day E.

Swims are made length by length and read by the engine's own marker code. Rides and hikes are drawn as marker values
(what the tiles would give) with the scatter of real outdoor days: a heavy tail, months of mood, heat, a nonlinear effort."""
from __future__ import annotations
import math, sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import numpy as np
from trailden_engine.model import PoolLength, PoolSwim
from trailden_engine.progress.markers import ActivityMarkers, Marker, markers_of
from trailden_engine.testing.arrays import make_activity

FIRST = datetime(2016, 3, 7, tzinfo=UTC)
YEARS = 6.5
E = 4 * 365  # when it happens
DAYS = int(YEARS * 365)
A, B = "a" * 16, "b" * 16


def ou(rng, sd, tau, n=DAYS + 1):
    x = np.empty(n); x[0] = rng.normal(0, sd); k = math.exp(-1 / tau); s = sd * math.sqrt(1 - k * k)
    e = rng.normal(0, s, n)
    for i in range(1, n): x[i] = k * x[i - 1] + e[i]
    return x


def schedule(rng, a_year, season=0.0):
    """Weeks in rhythm (about four months) and out of it (about six weeks)."""
    on, days = True, []
    left = rng.exponential(17)
    share_on = 17 / 23
    for week in range(DAYS // 7):
        if left <= 0:
            on = not on; left = rng.exponential(17 if on else 6)
        left -= 1
        if not on: continue
        wave = 1 + season * math.sin(2 * math.pi * (week * 7 - 45) / 365.25)  # day 0 is 7 March
        n = min(rng.poisson(a_year / 52 / share_on * wave), 5)
        days += [week * 7 + int(d) for d in rng.choice(7, n, replace=False)]
    return sorted(days)


def t5(rng): return float(np.clip(rng.standard_t(4), -5, 5)) / math.sqrt(2)


# ------------------------------------------------ swims
SWIM = {
    "flat": "nothing changes",
    "pool33_as_25": "a 33 m pool swum with the watch at 25 m for 4 months, then set right",
    "yd_until_E": "the watch at 25 yd in a 25 m pool until E, then set right",
    "pool25_as_33_after": "from E the watch at 33 m in a 25 m pool",
    "crawl_after": "breaststroke 60 % of lengths until E, 10 % after",
    "breast_winter": "half a year mostly breaststroke before E, then as before",
    "pull_after": "from E 60 % of lengths with pull buoy and paddles, 6 % faster",
    "club_after": "from E with a club: 5 % faster by effort, sets with rests",
    "event_prep": "3 months harder (4 %) before E, then as before",
    "rest_unseen_after": "from E the rests are paused, not in the file",
    "rest_unseen_before": "until E the rests are paused, not in the file",
    "drills_after": "from E half the lengths are drills and kickboard",
    "drills_before": "until E half the lengths are drills and kickboard, then 10 %",
    "gap": "7 months without a swim before E, no change",
    "short_sets_after": "from long steady swims to fast 50s with rest",
    "real5": "better by 5 % over three months from E",
    "real5_gone": "worse by 5 % over three months from E",
    "slow2": "better by 2 % a year",
}


def swim(rng, day, name, who, ability, effort):
    after = day >= E
    pool = shown = 25.0
    breast, drill, pull = who["breast"], who["drill"], who["pull"]
    style, seen_rest = who["style"], True
    if name == "pool33_as_25" and E - 120 <= day: pool = 100 / 3; shown = pool if after else 25.0
    if name == "yd_until_E" and not after: shown = 22.86
    if name == "pool25_as_33_after" and after: shown = 33.33
    if name == "crawl_after": breast = 0.10 if after else 0.60
    if name == "breast_winter" and E - 180 <= day < E: breast = 0.8
    if name == "pull_after" and after: pull = 0.6
    if name == "club_after" and after: effort += 0.05; style = "sets"
    if name == "event_prep" and E - 90 <= day < E: effort += 0.04
    if name == "rest_unseen_after": style = "sets"; seen_rest = not after
    if name == "rest_unseen_before": style = "sets"; seen_rest = after
    if name == "drills_after": drill = 0.5 if after else 0.08
    if name == "drills_before": drill = 0.08 if after else 0.5
    if name == "short_sets_after": style = "fifties" if after else "steady"
    if breast + drill + pull > 0.95:
        drill = min(drill, 0.95 - pull) if name != "breast_winter" else 0.05; breast = max(0.0, 0.95 - drill - pull)
    if style == "mixed": style = str(rng.choice(["steady", "sets", "fifties"], p=[0.45, 0.45, 0.10]))
    total = rng.uniform(800, 2200)
    v = who["v"] * math.exp(ability + effort + 0.025 * t5(rng))
    lengths, clock, done = [], (FIRST + timedelta(days=day, hours=7)).timestamp(), 0.0
    t0 = clock
    while done < total:
        if style == "steady": rep, rest, quick = float(rng.choice([400, 500, 800, 1000])), rng.uniform(15, 60), 0.0
        elif style == "sets": rep, rest, quick = float(rng.choice([100, 100, 200, 200, 50])), rng.uniform(10, 35), 0.035
        else: rep, rest, quick = 50.0, rng.uniform(20, 40), 0.09
        rep = max(rep, 2 * pool) if pool < 40 else rep
        kind = str(rng.choice(["free", "breast", "drill", "pull"], p=[1 - breast - drill - pull, breast, drill, pull]))
        by = {"free": 1.0, "breast": 0.80, "drill": rng.uniform(0.62, 0.88), "pull": 1.06}[kind]
        if style == "steady":  # the stroke changes inside a long swim
            by = None
        for i in range(max(1, round(rep / pool))):
            f = by
            if f is None:
                k = str(rng.choice(["free", "breast", "drill", "pull"], p=[1 - breast - drill - pull, breast, drill, pull]))
                f = {"free": 1.0, "breast": 0.80, "drill": 0.75, "pull": 1.06}[k]
            took = pool / (v * math.exp(quick) * f * (1 - 0.03 * done / total)) * math.exp(rng.normal(0, 0.03))
            if i == 0: took *= 0.94
            if rng.uniform() < 0.008 and lengths and lengths[-1].active:  # a missed turn
                last = lengths.pop(); took2 = last.elapsed_s + took
                lengths.append(PoolLength(True, last.start, took2, took2))
            else: lengths.append(PoolLength(True, clock, took, took))
            clock += took; done += pool
        if seen_rest: lengths.append(PoolLength(False, clock, rest, rest))
        clock += rest
    sec = int(clock - t0) + 1
    made = make_activity(sport="swimming", sub_sport="lap_swimming", seconds=sec, start=FIRST + timedelta(days=day, hours=7),
                         speed=np.full(sec, 1.0), has_gps=False)
    return markers_of(replace(made, streams=replace(made.streams, pool=PoolSwim(shown, "metric", tuple(lengths)))), sensor=A)


def swim_life(name, seed):
    rng = np.random.default_rng([77, seed, list(SWIM).index(name)])
    who = {"v": rng.uniform(0.75, 1.1), "breast": rng.uniform(0, 0.25), "drill": rng.uniform(0, 0.15), "pull": rng.uniform(0, 0.1),
           "style": str(rng.choice(["steady", "sets", "mixed", "mixed"]))}
    habit = ou(rng, 0.015, 75); form = ou(rng, 0.008, 10)
    truth = np.zeros(DAYS)
    d = np.arange(DAYS)
    if name == "real5": truth = np.interp(d, [E, E + 90], [0, 0.05])
    if name == "real5_gone": truth = np.interp(d, [E, E + 90], [0, -0.05])
    if name == "slow2": truth = d / 365.25 * 0.02
    out = []
    for day in schedule(rng, 37, -0.3):
        if name == "gap" and E - 210 <= day < E: continue
        out.append(swim(rng, day, name, who, float(truth[day]) + form[day], habit[day]))
    return out, truth


# ------------------------------------------------ rides and hikes (marker values)
def draw(rng, day, kind, value, effort, hills, late, tiles, indoor=0.0, sensor=A):
    mid = {"ride_power_hr": 170.0, "ride_climb_hr": 2.4, "hike_climb_hr": 5.0}[kind]
    cond = {"effort": effort, "late": late}
    cond["indoor" if kind == "ride_power_hr" else "hills"] = indoor if kind == "ride_power_hr" else hills
    m = Marker(kind, value, mid * math.exp(effort), 140.0, tiles * 5.0, math.sqrt(1 + 4 / tiles), cond)
    return ActivityMarkers(FIRST + timedelta(days=day, hours=9), 60, "walk_hike" if kind[0] == "h" else "ride", sensor, (m,), {})


RIDE = {
    "flat": "nothing changes",
    "summer_fit": "4 % fitter every summer and back (real)",
    "new_meter": "from E a new power meter that reads 5 % higher",
    "winter_trainer": "80 % on a trainer in winter, power 4 % lower and heart rate up there",
    "new_trainer": "the same; from E a new trainer that reads 7 % higher",
    "low_wrist_after": "from E a wrist sensor (named in the file) that reads 7 beats low",
    "low_wrist_unsaid": "the same, not named in the file",
    "lost_beats": "from E one ride in four has a wrist sensor stuck 25 beats low",
    "no_hr_year": "a year without heart rate before E",
    "illness": "three weeks after an infection: 8 beats high, before E",
    "beta": "from E a medicine that takes 8 beats off",
    "real8": "better by 8 % over three months from E",
    "real8_gone": "worse by 8 % over three months from E",
}
CLIMB = {
    "flat": "nothing changes",
    "ebike_summer": "from E, for four months half the rides with an e-bike, filed as cycling (x1.5 on climbs)",
    "ebike_after": "from E all rides with an e-bike, filed as cycling",
    "new_bike": "from E a bike 4 kg lighter (5 %)",
    "bags": "from E for four months touring with bags (18 % slower uphill)",
    "real13": "better by 13 % over three months from E",
}
HIKE = {
    "flat": "nothing changes",
    "pack_after": "from E a heavy pack on 6 hikes in 10 (12 % slower at the same heart rate)",
    "altitude_week": "a week of 5 hikes over 2500 m just before E+30 (12 % less)",
    "snow_winters": "winter hikes in snow, 20 % slower",
    "snow_winter_new": "snow only in the winter after E",
    "kids_after": "from E with children: far easier, heart rate barely up",
    "poles_light": "from E without the usual pack (6 % faster)",
    "real13": "better by 13 % over three months from E",
}


def other_life(sport, name, seed):
    table = {"ride": RIDE, "climb": CLIMB, "hike": HIKE}[sport]
    rng = np.random.default_rng([78, seed, list(table).index(name), len(sport)])
    kind = {"ride": "ride_power_hr", "climb": "ride_climb_hr", "hike": "hike_climb_hr"}[sport]
    d = np.arange(DAYS); truth = np.zeros(DAYS)
    summer = np.sin(2 * math.pi * (d - 45) / 365.25)  # top in the middle of July
    if name == "summer_fit": truth = 0.04 * summer
    if name == "real8": truth = np.interp(d, [E, E + 90], [0, 0.08])
    if name == "real8_gone": truth = np.interp(d, [E, E + 90], [0, -0.08])
    if name == "real13": truth = np.interp(d, [E, E + 90], [0, 0.12])
    mood = ou(rng, 0.015, 45) + ou(rng, 0.010, 10)
    heat = rng.uniform(0, 0.06) * np.clip(summer - 0.3, 0, None) / 0.7
    slope, bend = rng.uniform(-0.12, 0.15), rng.uniform(-0.5, 0)
    drift = rng.uniform(-0.03, 0.0); hill_k = rng.uniform(-0.7, 0.7)
    sd = {"ride": 0.038, "climb": 0.055, "hike": 0.075}[sport] * rng.uniform(0.8, 1.25)
    a_year, usable = {"ride": (20, 0.8), "climb": (20, 0.45), "hike": (15, 0.65)}[sport]
    out = []
    n = 0
    for day in schedule(rng, a_year, 0.6):
        if rng.uniform() > usable: continue
        after = day >= E; phase = (day - 45) % 365.25
        winter = summer[day] < -0.3
        effort = rng.normal(0, 0.11) if sport != "hike" else rng.normal(-0.05, 0.14)
        indoor, sensor, extra = 0.0, A, 0.0
        if name in ("winter_trainer", "new_trainer") and winter and rng.uniform() < 0.8:
            indoor = 1.0; extra -= 0.08
            if name == "new_trainer" and after: extra += 0.07
        if name == "new_meter" and after: extra += 0.05
        if name == "low_wrist_after" and after: extra += 0.12; sensor = B
        if name == "low_wrist_unsaid": sensor = "c" * 16 + "?"; extra += 0.12 * after
        if name == "lost_beats" and after and rng.uniform() < 0.25: extra += rng.uniform(0.3, 0.55)
        if name == "no_hr_year" and E - 365 <= day < E: continue
        if name == "illness" and E - 21 <= day < E + 14: extra -= 0.12
        if name == "beta" and after: extra += 0.13
        if name == "ebike_summer" and E <= day < E + 120 and rng.uniform() < 0.5: extra += 0.40
        if name == "ebike_after" and after: extra += 0.40
        if name == "new_bike" and after: extra += 0.05
        if name == "bags" and E <= day < E + 120: extra -= 0.18
        if name == "pack_after" and after and rng.uniform() < 0.6: extra -= 0.12
        if name == "snow_winters" and winter: extra -= 0.20
        if name == "snow_winter_new" and winter and after and day < E + 365: extra -= 0.20
        if name == "poles_light" and after: extra += 0.06
        if name == "kids_after" and after and rng.uniform() < 0.7: effort -= 0.35
        tiles = int(rng.integers(4, 13)); late = rng.normal(1.0, 1.0); hills = float(np.clip(rng.normal(0.06 if sport == "climb" else 0.15, 0.02), 0.03, 0.3))
        v = {"ride": 1.04, "climb": -3.28, "hike": -2.48}[sport] + truth[day] + mood[day] - heat[day] + extra
        v += slope * effort + bend * effort**2 + drift * late + hill_k * (hills - 0.1) + sd * math.sqrt((1 + 4 / tiles) / 1.5) * t5(rng)
        out.append(draw(rng, day, kind, float(v), float(effort), hills, float(late), tiles, indoor, sensor))
    if name == "altitude_week":
        for k in range(5):
            day = E + 20 + k
            v = -2.48 + mood[day] - 0.12 + 0.05 * t5(rng)
            out.append(draw(rng, day, kind, float(v), 0.0, 0.16, 1.0, 9))
    out.sort(key=lambda m: m.start)
    return out, truth


def life(sport, name, seed):
    return swim_life(name, seed) if sport == "swim" else other_life(sport, name, seed)
