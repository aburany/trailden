// Made by `npm run gen:types` from web/openapi.json (openapi-typescript). Do not edit: run it again.

export interface paths {
    "/api/v1/me": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Me */
        get: operations["me"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/me/home-zone": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /** Set Home Zone */
        put: operations["set_home_zone"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workouts": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Workouts
         * @description The list from ``offset`` on, newest first: every year, or the workouts whose local day is in ``year``
         *     (1900 to 9998); of one ``sport``; with a name that holds every word of ``name``, whatever its case and
         *     accents. ``total`` is how many that list holds; ``years`` and ``sports`` which ones have workouts.
         */
        get: operations["workouts"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/calendar": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Calendar
         * @description ``month``: "YYYY-MM"; none: the month of the athlete's today. A month outside the years the calendar
         *     reads is ``422 month_refused``.
         */
        get: operations["calendar"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workouts/{workout_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Workout */
        get: operations["workout"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workouts/{workout_id}/edit": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /**
         * Set Workout Edit
         * @description Stores the athlete's name, sport and RPE for the workout (its rows worked out again when the sport or
         *     the RPE changed); answers its page. Nothing stored on any refusal: a sport the engine can't work the load
         *     out for, ``422 edit_refused``; the athlete's lock not free within a few seconds, ``409 busy``; its streams
         *     gone or broken (``streams_missing``, ``streams_unreadable``), or its file's row gone (``no_source``), a
         *     ``409`` with that code. Any other storage failure is the server's: a 500, logged with its code.
         */
        put: operations["set_workout_edit"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workouts/{workout_id}/records-choice": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /**
         * Set Workout Records Choice
         * @description Stores his word on the workout's records: ``none``, ``fine`` or ``left_out`` ("left out" in or out
         *     marks the records for their job; "fine" changes no record). Nothing stored on a refusal: the athlete's
         *     lock not free within a few seconds, ``409 busy``; a workout without a file ("fine" or "left out": it has
         *     no records), ``409 no_records``; no such workout of his, ``404``.
         */
        put: operations["set_workout_records_choice"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workouts/{workout_id}/not-training": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /**
         * Set Workout Not Training
         * @description Marks the workout as no training, or takes the mark away: it then counts for no load, fitness, record,
         *     streak or total, or for all of them again. A change marks the fitness rows and the records for their jobs.
         *     Nothing stored on a refusal: the athlete's lock not free within a few seconds, ``409 busy``; no such
         *     workout of his, ``404``.
         */
        put: operations["set_workout_not_training"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workouts/{workout_id}/route": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Workout Route */
        get: operations["workout_route"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workouts/{workout_id}/chart": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Workout Chart
         * @description The workout's streams thinned to at most ``max_points`` buckets (up to 2000) of the window from
         *     ``first_s`` up to, not including, ``last_s`` (the end when left out). A window must hold a second of the
         *     workout, else ``422 window_refused`` on the bound at fault: ``last_s`` not after ``first_s`` (checked
         *     here, before any query) or after the workout's end, ``first_s`` at or after it (the reader checks those
         *     two: only it reads the workout's length, from its streams).
         */
        get: operations["workout_chart"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/freshness": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Freshness */
        get: operations["freshness"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/fitness": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Fitness Chart
         * @description The scope's numbers for the local days ``first`` to ``last`` ("YYYY-MM-DD", both included; at most
         *     ``RANGE_DAYS_MAX`` days). A day that isn't one: ``422 day_refused``; ``last`` before ``first`` or a range
         *     too long: ``422 range_refused`` (on ``last``, on ``first``).
         */
        get: operations["fitness_chart"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/fitness/day": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Fitness Day
         * @description The local ``day`` of the scope explained: its numbers, and what makes each one (the workouts of its
         *     fitness and its fatigue, at most ``limit`` each, largest first; the rest summed). A day without numbers
         *     (before the first workout, after today) answers with none. A day that isn't one: ``422 day_refused``.
         */
        get: operations["fitness_day"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/records": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Records
         * @description The records of ``sport`` (none: every sport that has some), all-time or in ``year`` (1900 to 9998).
         */
        get: operations["records"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/records/new": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Records New
         * @description The entries announced as new, found in the last 7 days, newest first (at most ``limit``).
         */
        get: operations["records_new"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/records/check": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Records Check
         * @description The check of the records: the holders that look wrong, newest first, and the workouts left out.
         */
        get: operations["records_check"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/records/milestones": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Records Milestones
         * @description What the training adds up to: the round numbers reached and the next ones, the Eddington numbers, and
         *     each sport's best month and year, with this month and this year.
         */
        get: operations["records_milestones"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/streaks": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Streaks */
        get: operations["streaks"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/totals": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Totals
         * @description The totals of the last ``count`` weeks, months or years up to the athlete's today (at most 1000), and
         *     of the one after it when a workout is dated there already (a trip east; ``records_read.recent_totals``),
         *     all sports or one, oldest first; every period is listed, one without a workout as zeros. ``skip``: the
         *     ``count`` periods before the last ``skip`` ones (at most 10,000; a page goes back 12 at a time).
         */
        get: operations["totals"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/heatmap": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Heatmap
         * @description The outdoor workouts of ``year`` (local days; None: every year), one ``sport`` or all, anywhere in the
         *     world. ``pending``, ``missing`` and ``outdated`` are of that year (every sport), of the whole history
         *     without one.
         */
        get: operations["heatmap"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/heatmap/detail": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Heatmap Detail
         * @description The detailed (3 m) lines of the outdoor workouts of ``year`` (local days; None: every year), one
         *     ``sport`` or all, that pass through the box asked, clipped to it grown by a margin (``box`` in the
         *     answer), the newest first as far as the caps go (``capped``: some left out). The box comes in the body,
         *     never a URL; a box refused answers codes only.
         */
        post: operations["heatmap_detail"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/thresholds": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Thresholds Page */
        get: operations["thresholds"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/thresholds/offers": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Threshold Offers
         * @description One list of suggestions, made from the workouts as they are now.
         */
        get: operations["threshold_offers"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/thresholds/entries": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Set Thresholds
         * @description Stores values typed in, in one change; answers the page's values.
         */
        post: operations["set_thresholds"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/thresholds/remove": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Remove Threshold
         * @description Takes one value back: the one before it counts again. Answers the page's values.
         */
        post: operations["remove_threshold"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/thresholds/accept": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Accept Threshold
         * @description Accepts one suggestion, or a threshold heart rate with the max it needs; answers the page's values.
         */
        post: operations["accept_threshold"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/thresholds/dismiss": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Dismiss Threshold
         * @description Says no to one suggestion for 90 days. No threshold and no load changes.
         */
        post: operations["dismiss_threshold"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/garmin-sync": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Garmin Sync */
        get: operations["garmin_sync"];
        /** Set Garmin Sync */
        put: operations["set_garmin_sync"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/garmin-sync/run": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Run Garmin Sync */
        post: operations["run_garmin_sync"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/home": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Home
         * @description This week next to the usual one, fitness, the latest workouts, the records of the last 30 days, the
         *     streak, the sports with a word on the page Progress, and how many records need a look.
         */
        get: operations["home"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/home/cards/{key}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /**
         * Set Home Card
         * @description Shows a card on Home (after the ones already there), or hides it. Asked again it changes nothing.
         */
        put: operations["set_home_card"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/home/suggestions/{key}/not-now": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Home Not Now
         * @description "Not now" to the suggestion about a card: none about it for 90 days from now. The card stays as it
         *     is.
         */
        post: operations["home_not_now"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/weight": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Weight Page */
        get: operations["weight"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/weight/typed": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /** Type Weight */
        put: operations["type_weight"];
        post?: never;
        /** Remove Weight */
        delete: operations["remove_weight"];
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/withings": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Withings */
        get: operations["withings"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/withings/connect": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Connect Withings */
        post: operations["connect_withings"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/withings/run": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Run Withings */
        post: operations["run_withings"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/withings/disconnect": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Disconnect Withings */
        post: operations["disconnect_withings"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/progress": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Progress */
        get: operations["progress"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/sleep": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Sleep */
        get: operations["sleep"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/sleep/month": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Sleep Month */
        get: operations["sleep_month"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/sleep/night": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Sleep Night */
        get: operations["sleep_night"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/sleep/look": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Look For Sleep */
        post: operations["look_for_sleep"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/health": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Health */
        get: operations["health"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/health/entries": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Type Health */
        post: operations["type_health"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/health/entries/{entry_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        post?: never;
        /** Remove Health */
        delete: operations["remove_health"];
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/explored": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Explored
         * @description The squares of the map the outdoor workouts of ``year`` (local days; None: every year) were in, of one
         *     ``sport`` or all, how many of them were new that year, and the largest block.
         */
        get: operations["explored"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /** Counts */
        Counts: {
            /** Workouts */
            workouts: number;
            /** Files Waiting */
            files_waiting: number;
            /** Files Failed */
            files_failed: number;
        };
        /**
         * Me
         * @description Who is signed in, and what every page needs before it asks for anything else.
         */
        Me: {
            /** Email */
            email: string;
            /** Home Zone */
            home_zone: string;
            /**
             * Today
             * Format: date
             */
            today: string;
            /** First Workout Day */
            first_workout_day: string | null;
            /** Last Workout Day */
            last_workout_day: string | null;
            /** Last Line Day */
            last_line_day: string | null;
            counts: components["schemas"]["Counts"];
            /** Release */
            release: string | null;
            /** Csrf Token */
            csrf_token: string;
        };
        /**
         * Error
         * @description Every answer other than 2xx.
         */
        Error: {
            /** Code */
            code: string;
            /** Detail */
            detail?: components["schemas"]["ErrorItem"][] | null;
        };
        /** ErrorItem */
        ErrorItem: {
            /** Loc */
            loc: (string | number)[];
            /** Type */
            type: string;
        };
        /** HomeZone */
        HomeZone: {
            /** Home Zone */
            home_zone: string;
            /**
             * Today
             * Format: date
             */
            today: string;
        };
        /** HomeZoneIn */
        HomeZoneIn: {
            /** Home Zone */
            home_zone: string;
        };
        /**
         * Sport
         * @description The engine's sport families (``trailden_engine.load.codes.FAMILIES``, in its order; a test holds the
         *     two equal). An enum in the contract, so the front end's sport module must name every one (a type error
         *     otherwise).
         * @enum {string}
         */
        Sport: "ride" | "run" | "swim" | "walk_hike" | "ski" | "row" | "other" | "multisport" | "strength";
        /**
         * Workout
         * @description One workout as a list or a calendar shows it. The numbers are the cleaned ones (the best-efforts row),
         *     never the file's own summary; a pending workout has none (``activities_read``).
         */
        Workout: {
            /** Id */
            id: number;
            /**
             * Start
             * Format: date-time
             */
            start: string;
            /** Utc Offset Min */
            utc_offset_min: number | null;
            /**
             * Day
             * Format: date
             */
            day: string;
            /**
             * Local Start
             * Format: date-time
             */
            local_start: string;
            sport: components["schemas"]["Sport"];
            /** Indoor */
            indoor: boolean;
            /** Name */
            name: string;
            /** Distance M */
            distance_m: number | null;
            /** Moving S */
            moving_s: number | null;
            /** Climb M */
            climb_m: number | null;
            /** Avg Speed Mps */
            avg_speed_mps: number | null;
            /** Load Points */
            load_points: number | null;
            /** Pending */
            pending: boolean;
            /** Has File */
            has_file: boolean;
            /** Not Training */
            not_training: boolean;
        };
        /** WorkoutPage */
        WorkoutPage: {
            /** Items */
            items: components["schemas"]["Workout"][];
            /** Offset */
            offset: number;
            /** Limit */
            limit: number;
            /** Next Offset */
            next_offset: number | null;
            /** Year */
            year: number | null;
            /** Total */
            total: number;
            /** Years */
            years: number[];
            sport: components["schemas"]["Sport"] | null;
            /** Name */
            name: string;
            /** Sports */
            sports: components["schemas"]["Sport"][];
        };
        /**
         * Calendar
         * @description A month as six weeks, Monday first, built by the server: the browser does no day arithmetic.
         */
        Calendar: {
            /** Month */
            month: string;
            /**
             * Today
             * Format: date
             */
            today: string;
            /** Prev */
            prev: string | null;
            /** Next */
            next: string | null;
            /** Weeks */
            weeks: components["schemas"]["CalendarWeek"][];
        };
        /** CalendarDay */
        CalendarDay: {
            /**
             * Day
             * Format: date
             */
            day: string;
            /** In Month */
            in_month: boolean;
            /** Workouts */
            workouts: components["schemas"]["Workout"][];
        };
        /** CalendarWeek */
        CalendarWeek: {
            /**
             * Start
             * Format: date
             */
            start: string;
            /** Days */
            days: components["schemas"]["CalendarDay"][];
            totals: components["schemas"]["WeekTotals"];
        };
        /**
         * WeekTotals
         * @description The sums of the workouts the week lists (``calendar_read``): a week adds up to what it shows, but for
         *     the ones marked "Not training", counted apart.
         */
        WeekTotals: {
            /** Workouts */
            workouts: number;
            /** Pending */
            pending: number;
            /** Distance M */
            distance_m: number;
            /** Moving S */
            moving_s: number;
            /** Load Points */
            load_points: number;
            /** Not Training */
            not_training: number;
        };
        /**
         * AsRecorded
         * @description What the workout's file said about itself: not cleaned (a car drive is in it), never a page's main
         *     number. A page shows it apart, named as such. For a workout without a file (``has_file`` false): what the
         *     source's list said, as it read cleanly (either time may be missing), and its rating.
         */
        AsRecorded: {
            /** Sport */
            sport: string | null;
            /** Sub Sport */
            sub_sport: string | null;
            /** Has Gps */
            has_gps: boolean;
            /** Elapsed S */
            elapsed_s: number | null;
            /** Timer S */
            timer_s: number | null;
            /** Distance M */
            distance_m: number | null;
            /** Distance Source */
            distance_source: string;
            /** Ascent M */
            ascent_m: number | null;
            /** Descent M */
            descent_m: number | null;
            /** Avg Speed Mps */
            avg_speed_mps: number | null;
            /** Avg Heart Rate */
            avg_heart_rate: number | null;
            /** Max Heart Rate */
            max_heart_rate: number | null;
            /** Avg Power */
            avg_power: number | null;
            /** Max Power */
            max_power: number | null;
            /** Avg Cadence */
            avg_cadence: number | null;
            /** Perceived Exertion */
            perceived_exertion: number | null;
        };
        /**
         * RecordBadge
         * @description One of the workout's entries in a list of records, as it stood when the workout was done (step 5c).
         */
        RecordBadge: {
            /** Effort */
            effort: string;
            /** Year */
            year: number | null;
            /** Rank At Time */
            rank_at_time: number;
            /** Rank Now */
            rank_now: number;
            /** Value */
            value: number;
            unit: components["schemas"]["RecordUnit"];
            /** Race Clock S */
            race_clock_s: number | null;
        };
        /**
         * RecordUnit
         * @enum {string}
         */
        RecordUnit: "s" | "W" | "m/s" | "m";
        /**
         * RecordsChoice
         * @description His word on a workout's records (swim records fix, part 2: ``ActivityEdit.records_choice``).
         * @enum {string}
         */
        RecordsChoice: "none" | "fine" | "left_out";
        /**
         * WorkoutDetail
         * @description One workout's page. The numbers are the cleaned ones (``workout``); a pending workout has none. The
         *     averages of heart rate and power are the chart reader's whole-workout mean of the cleaned streams, on the
         *     training seconds (no other formula); None without the stream, or while pending.
         */
        WorkoutDetail: {
            workout: components["schemas"]["Workout"];
            edit: components["schemas"]["WorkoutEdit"];
            /** Source Name */
            source_name: string;
            records_choice: components["schemas"]["RecordsChoice"];
            as_recorded: components["schemas"]["AsRecorded"];
            /** Avg Heart Rate */
            avg_heart_rate: number | null;
            /** Avg Power */
            avg_power: number | null;
            /** Load Method */
            load_method: string | null;
            /** Load Confidence */
            load_confidence: string | null;
            /** Outdated */
            outdated: boolean;
            /** Records */
            records: components["schemas"]["RecordBadge"][];
            /** Records Pending */
            records_pending: boolean;
            /** Records Outdated */
            records_outdated: boolean;
            /** New Squares */
            new_squares: number | null;
        };
        /**
         * WorkoutEdit
         * @description What the athlete typed in for the workout (``processing.save_edit``).
         */
        WorkoutEdit: {
            /** Name */
            name: string;
            sport_override: components["schemas"]["Sport"] | null;
            /** Rpe */
            rpe: number | null;
        };
        /**
         * WorkoutEditIn
         * @description The edit form, whole: all three every time (``processing.save_edit`` stores all three). The name is
         *     checked as sent (length, refused characters), then stored without white space at its ends (``""`` when
         *     nothing in it shows: ``name_as_stored``); a page shows it as text. The RPE is a JSON number only (strict:
         *     ``true`` or ``"7"`` is refused, not read as 1.0 or 7.0).
         */
        WorkoutEditIn: {
            /** Name */
            name: string;
            sport_override: components["schemas"]["Sport"] | null;
            /** Rpe */
            rpe: number | null;
        };
        /**
         * RecordsChoiceAnswer
         * @description What the switch stored. Not the workout's page (that reads the streams for its averages; the switch
         *     never does): a page asks for what it shows again.
         */
        RecordsChoiceAnswer: {
            /** Workout Id */
            workout_id: number;
            records_choice: components["schemas"]["RecordsChoice"];
            /** Records Pending */
            records_pending: boolean;
        };
        /**
         * RecordsChoiceIn
         * @description The switch: the word, alone (the edit form's three values are left as they are).
         */
        RecordsChoiceIn: {
            choice: components["schemas"]["RecordsChoice"];
        };
        /**
         * NotTrainingAnswer
         * @description What the switch stored. Not the workout's page (as ``RecordsChoiceAnswer``).
         */
        NotTrainingAnswer: {
            /** Workout Id */
            workout_id: number;
            /** Not Training */
            not_training: boolean;
            /** Pending */
            pending: boolean;
        };
        /**
         * NotTrainingIn
         * @description The switch "Not training", alone (the edit form's values and his word on the records stay).
         */
        NotTrainingIn: {
            /** Not Training */
            not_training: boolean;
        };
        /**
         * RouteBox
         * @description Degrees. East can be past 180 (or west below -180) when the route crosses the date line.
         */
        RouteBox: {
            /** South */
            south: number;
            /** West */
            west: number;
            /** North */
            north: number;
            /** East */
            east: number;
        };
        /** RouteSegment */
        RouteSegment: {
            kind: components["schemas"]["SegmentKind"];
            /** Coordinates */
            coordinates: number[][];
            /** Seconds */
            seconds: number[];
        };
        /**
         * RouteState
         * @enum {string}
         */
        RouteState: "route" | "none" | "pending" | "missing";
        /**
         * SegmentKind
         * @enum {string}
         */
        SegmentKind: "route" | "cut";
        /**
         * WorkoutRoute
         * @description The workout's line for its map (the 3 m detail line): its segments in the order of time. Positions:
         *     where the athlete trains, so this answer is the one place they leave the server for a page.
         */
        WorkoutRoute: {
            state: components["schemas"]["RouteState"];
            /** Outdated */
            outdated: boolean;
            /** Indoor */
            indoor: boolean | null;
            box: components["schemas"]["RouteBox"] | null;
            /** Segments */
            segments: components["schemas"]["RouteSegment"][];
        };
        /**
         * ChartChannels
         * @description The channels a chart can show; one the workout has no value of is None.
         */
        ChartChannels: {
            speed?: components["schemas"]["ChartSeries"] | null;
            grade_adjusted_speed?: components["schemas"]["ChartSeries"] | null;
            heart_rate?: components["schemas"]["ChartSeries"] | null;
            power?: components["schemas"]["ChartSeries"] | null;
            altitude?: components["schemas"]["ChartSeries"] | null;
            cadence?: components["schemas"]["ChartSeries"] | null;
        };
        /**
         * ChartData
         * @description The engine's thinned streams (``chart_of``): equal buckets of whole seconds over the window.
         */
        ChartData: {
            /** Seconds */
            seconds: number;
            /** First S */
            first_s: number;
            /** Last S */
            last_s: number;
            /** Bucket S */
            bucket_s: number;
            /** Elapsed S */
            elapsed_s: number[];
            /** Distance M */
            distance_m: (number | null)[] | null;
            /** Distance Total M */
            distance_total_m: number | null;
            channels: components["schemas"]["ChartChannels"];
        };
        /**
         * ChartSeries
         * @description One channel: the mean, the lowest and the highest value of each bucket; None: no value in it.
         */
        ChartSeries: {
            /** Mean */
            mean: (number | null)[];
            /** Low */
            low: (number | null)[];
            /** High */
            high: (number | null)[];
        };
        /**
         * WorkoutChart
         * @description None, with no problem: a workout without a file (it has no streams). None with a problem: its streams
         *     can't be read.
         */
        WorkoutChart: {
            chart: components["schemas"]["ChartData"] | null;
            /** Problem */
            problem: string | null;
        };
        /**
         * Freshness
         * @description Whether what the pages show is up to date (``training/freshness_read.py``). Not settled is per number,
         *     in the rows; the other three states are here. The route lines count too (step 7b): a missing or stale one
         *     is pending while a recompute waits or runs, outdated otherwise.
         */
        Freshness: {
            /** Pending */
            pending: boolean;
            /** Stalled */
            stalled: boolean;
            /** Why */
            why: components["schemas"]["StalledReason"][];
            /** Outdated */
            outdated: boolean;
            /** Changed */
            changed: string;
        };
        /**
         * StalledReason
         * @enum {string}
         */
        StalledReason: "worker_silent" | "no_job" | "job_failed";
        /**
         * FitnessScope
         * @description A fixed set: the classic number (``all``, every sport together) and each sport family (``Sport``, with
         *     ``sport:`` in front; a test holds the two equal).
         * @enum {string}
         */
        FitnessScope: "all" | "sport:ride" | "sport:run" | "sport:swim" | "sport:walk_hike" | "sport:ski" | "sport:row" | "sport:other" | "sport:multisport" | "sport:strength";
        /**
         * FitnessChart
         * @description One scope's fitness, fatigue and form for a range of local days, lean, one value a day
         *     (``fitness_read.chart``); with a sport's usual level of form. The lists are as long as ``days``.
         */
        FitnessChart: {
            scope: components["schemas"]["FitnessScope"];
            form_unit: components["schemas"]["FormUnit"];
            /**
             * First
             * Format: date
             */
            first: string;
            /**
             * Last
             * Format: date
             */
            last: string;
            /**
             * Today
             * Format: date
             */
            today: string;
            /** Days */
            days: string[];
            /** Load */
            load: (number | null)[];
            /** Fitness */
            fitness: (number | null)[];
            /** Fatigue */
            fatigue: (number | null)[];
            /** Form */
            form: (number | null)[];
            /** Form Reason */
            form_reason: (components["schemas"]["FormReason"] | null)[];
            settled_from: components["schemas"]["SettledFrom"];
            /** Usual */
            usual: (number | null)[] | null;
            /** Usual Reason */
            usual_reason: (components["schemas"]["UsualReason"] | null)[] | null;
            /** Scopes */
            scopes: components["schemas"]["FitnessScope"][];
            /** Form Floor */
            form_floor: number;
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /**
         * FormReason
         * @enum {string}
         */
        FormReason: "not_enough_fitness";
        /**
         * FormUnit
         * @enum {string}
         */
        FormUnit: "points" | "percent";
        /**
         * SettledFrom
         * @description The first day of the answer from which every number of the key is settled (the history behind it is
         *     long enough to trust it); None: not settled on the last day that has one. Before it: still building up.
         */
        SettledFrom: {
            /** Fitness */
            fitness: string | null;
            /** Fatigue */
            fatigue: string | null;
            /** Form */
            form: string | null;
        };
        /**
         * UsualReason
         * @description Why a day of a sport has no usual level (``training/fitness_read.py``, ``USUAL_REASONS``).
         * @enum {string}
         */
        UsualReason: "not_settled" | "not_enough_fitness" | "outdated" | "no_rows" | "refused";
        /**
         * Contributions
         * @description A day's fitness or fatigue as a sum: value = carried + the listed shares + others_share. Worked out
         *     from the workouts' loads as they are now, with today's settings.
         */
        Contributions: {
            /** Value */
            value: number;
            /** Carried */
            carried: number;
            /** Workouts */
            workouts: components["schemas"]["WorkoutShare"][];
            /** Others */
            others: number;
            /** Others Share */
            others_share: number;
            /** Adds Up */
            adds_up: boolean;
        };
        /**
         * DayAverage
         * @description The day's fitness or fatigue: an average of the daily load, recent days counting more.
         */
        DayAverage: {
            /** Value */
            value: number;
            /** Settled */
            settled: boolean;
            /** Previous */
            previous: number | null;
            /** Input */
            input: number | null;
            /** Time Constant Days */
            time_constant_days: number | null;
            /** Explain En */
            explain_en: string | null;
            by: components["schemas"]["Contributions"] | null;
        };
        /** DayForm */
        DayForm: {
            /** Value */
            value: number | null;
            /** Settled */
            settled: boolean | null;
            reason: components["schemas"]["FormReason"] | null;
            /** Made From Day */
            made_from_day: string | null;
            /** Fitness */
            fitness: number | null;
            /** Fatigue */
            fatigue: number | null;
            /** Explain En */
            explain_en: string | null;
        };
        /** DayLoad */
        DayLoad: {
            /** Value */
            value: number;
            /** Workouts */
            workouts: number;
            /** Fitness Input */
            fitness_input: number | null;
            /** Fatigue Input */
            fatigue_input: number | null;
            /** Explain En */
            explain_en: string | null;
        };
        /**
         * DayUsual
         * @description A sport's usual level of form that day: 100 x (fitness - slow_fatigue) / fitness, the fitness being the
         *     one its form is made from; slow_fatigue is its fatigue input averaged as slowly as its fitness.
         */
        DayUsual: {
            /** Value */
            value: number | null;
            reason: components["schemas"]["UsualReason"] | null;
            /** Fitness */
            fitness: number | null;
            /** Slow Fatigue */
            slow_fatigue: number | null;
        };
        /**
         * FitnessDay
         * @description One day of one scope, explained (``fitness_read.explain_day``): every number with what makes it.
         */
        FitnessDay: {
            /**
             * Day
             * Format: date
             */
            day: string;
            scope: components["schemas"]["FitnessScope"];
            form_unit: components["schemas"]["FormUnit"];
            /**
             * Today
             * Format: date
             */
            today: string;
            /** Stored */
            stored: boolean | null;
            load: components["schemas"]["DayLoad"] | null;
            fitness: components["schemas"]["DayAverage"] | null;
            fatigue: components["schemas"]["DayAverage"] | null;
            form: components["schemas"]["DayForm"] | null;
            usual: components["schemas"]["DayUsual"] | null;
            /** Form Floor */
            form_floor: number;
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /**
         * WorkoutShare
         * @description One workout's part of a day's fitness or fatigue.
         */
        WorkoutShare: {
            /** Workout Id */
            workout_id: number;
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Days Ago */
            days_ago: number;
            sport: components["schemas"]["Sport"];
            /** Load Points */
            load_points: number;
            /** Weight */
            weight: number;
            /** Share */
            share: number;
        };
        /** EffortRecords */
        EffortRecords: {
            /** Effort */
            effort: string;
            /** Entries */
            entries: components["schemas"]["RecordRow"][];
        };
        /**
         * RecordRow
         * @description One entry of a list of records: a workout's place in it.
         */
        RecordRow: {
            /** Rank Now */
            rank_now: number;
            /** Rank At Time */
            rank_at_time: number;
            /** Value */
            value: number;
            unit: components["schemas"]["RecordUnit"];
            /** Race Clock S */
            race_clock_s: number | null;
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Workout Id */
            workout_id: number;
            /** New */
            new: boolean;
        };
        /**
         * Records
         * @description Each sport's records, all-time or in one year (``records_read``).
         */
        Records: {
            sport: components["schemas"]["Sport"] | null;
            /** Year */
            year: number | null;
            /** Sports */
            sports: components["schemas"]["SportRecords"][];
            /** Index */
            index: components["schemas"]["SportYears"][];
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /** SportRecords */
        SportRecords: {
            sport: components["schemas"]["Sport"];
            /** Efforts */
            efforts: components["schemas"]["EffortRecords"][];
        };
        /** SportYears */
        SportYears: {
            sport: components["schemas"]["Sport"];
            /** Years */
            years: number[];
        };
        /** NewRecord */
        NewRecord: {
            sport: components["schemas"]["Sport"];
            /** Effort */
            effort: string;
            /** Year */
            year: number | null;
            /** Rank At Time */
            rank_at_time: number;
            /** Rank Now */
            rank_now: number;
            /** Value */
            value: number;
            unit: components["schemas"]["RecordUnit"];
            /** Race Clock S */
            race_clock_s: number | null;
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Workout Id */
            workout_id: number;
            /**
             * Found At
             * Format: date-time
             */
            found_at: string;
        };
        /** NewRecords */
        NewRecords: {
            /**
             * Since
             * Format: date-time
             */
            since: string;
            /** Records */
            records: components["schemas"]["NewRecord"][];
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /**
         * CheckReason
         * @description Why an all-time record looks wrong (``records_read.REASONS``, in that order).
         * @enum {string}
         */
        CheckReason: "watch_distance" | "far_ahead";
        /**
         * CheckedRecord
         * @description One all-time place a checked workout holds in a list (the record, or 2nd or 3rd with a reason), and why
         *     it looks wrong (none: it doesn't).
         */
        CheckedRecord: {
            /** Effort */
            effort: string;
            /** Place */
            place: number;
            /** Value */
            value: number;
            unit: components["schemas"]["RecordUnit"];
            /** Race Clock S */
            race_clock_s: number | null;
            /** Next Value */
            next_value: number | null;
            /** Next Race Clock S */
            next_race_clock_s: number | null;
            /** Reasons */
            reasons: components["schemas"]["CheckReason"][];
        };
        /** LeftOutWorkout */
        LeftOutWorkout: {
            /** Workout Id */
            workout_id: number;
            sport: components["schemas"]["Sport"];
            /**
             * Day
             * Format: date
             */
            day: string;
        };
        /**
         * RecordsCheck
         * @description The check of the records (swim records fix, part 2), worked out live: the holders to check and the
         *     workouts he left out. A holder he said "It's fine" or "Leave out" for is not checked.
         */
        RecordsCheck: {
            /** Sports */
            sports: components["schemas"]["Sport"][];
            /** Suspects */
            suspects: components["schemas"]["SuspectWorkout"][];
            /** Left Out */
            left_out: components["schemas"]["LeftOutWorkout"][];
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /**
         * SuspectWorkout
         * @description An all-time record holder that looks wrong (``records_read.records_check``).
         */
        SuspectWorkout: {
            /** Workout Id */
            workout_id: number;
            sport: components["schemas"]["Sport"];
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Reasons */
            reasons: components["schemas"]["CheckReason"][];
            /** Records */
            records: components["schemas"]["CheckedRecord"][];
        };
        /** BestPeriod */
        BestPeriod: {
            /**
             * First Day
             * Format: date
             */
            first_day: string;
            /** Value */
            value: number;
        };
        /**
         * BestPeriods
         * @description A sport's best month and best year, and this month and this year (0 with nothing in them yet).
         */
        BestPeriods: {
            measure: components["schemas"]["MilestoneMeasure"];
            month: components["schemas"]["BestPeriod"];
            year: components["schemas"]["BestPeriod"];
            this_month: components["schemas"]["BestPeriod"];
            this_year: components["schemas"]["BestPeriod"];
        };
        /**
         * EddingtonNumber
         * @description ``number`` days with at least ``number`` units each, a unit being ``unit_m`` metres.
         */
        EddingtonNumber: {
            /** Number */
            number: number;
            /** Unit M */
            unit_m: number;
            /** Days Missing */
            days_missing: number;
        };
        /**
         * MilestoneLadder
         * @description One measure's sum so far, the steps reached (lowest first) and the next one (null: none left, or none
         *     told).
         */
        MilestoneLadder: {
            measure: components["schemas"]["MilestoneMeasure"];
            /** Total */
            total: number;
            /** Steps */
            steps: components["schemas"]["MilestoneStep"][];
            next: components["schemas"]["NextMilestone"] | null;
        };
        /**
         * MilestoneMeasure
         * @description What a milestone counts, and so the unit of its numbers.
         * @enum {string}
         */
        MilestoneMeasure: "workouts" | "distance" | "climb" | "moving_time" | "squares";
        /**
         * MilestoneName
         * @description The steps that have a name.
         * @enum {string}
         */
        MilestoneName: "everest";
        /**
         * MilestoneStep
         * @description A step reached: the workout that brought the sum to it, and that workout's local day.
         */
        MilestoneStep: {
            /** Goal */
            goal: number;
            name: components["schemas"]["MilestoneName"] | null;
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Workout Id */
            workout_id: number;
        };
        /**
         * Milestones
         * @description What the training adds up to: all sports together, then each sport that has a workout.
         */
        Milestones: {
            /**
             * Today
             * Format: date
             */
            today: string;
            /** Sports */
            sports: components["schemas"]["SportMilestones"][];
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /** NextMilestone */
        NextMilestone: {
            /** Goal */
            goal: number;
            name: components["schemas"]["MilestoneName"] | null;
            /** Missing */
            missing: number;
        };
        /** SportMilestones */
        SportMilestones: {
            sport: components["schemas"]["Sport"] | null;
            /** Ladders */
            ladders: components["schemas"]["MilestoneLadder"][];
            eddington: components["schemas"]["EddingtonNumber"] | null;
            best: components["schemas"]["BestPeriods"] | null;
        };
        /**
         * StreakDays
         * @description Days (or weeks) in a row; an empty one has length 0 and no days. Of weeks: from the Monday of its first
         *     week to the Sunday of its last.
         */
        StreakDays: {
            /** Length */
            length: number;
            /** First Day */
            first_day: string | null;
            /** Last Day */
            last_day: string | null;
        };
        /**
         * Streaks
         * @description The streaks for the athlete's today (a workout day: 10 minutes of moving time, all sports together).
         */
        Streaks: {
            /**
             * Today
             * Format: date
             */
            today: string;
            days_current: components["schemas"]["StreakDays"];
            days_longest: components["schemas"]["StreakDays"];
            weeks_current: components["schemas"]["StreakDays"];
            weeks_longest: components["schemas"]["StreakDays"];
            /** Today Counts */
            today_counts: boolean;
            /** This Week Counts */
            this_week_counts: boolean;
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /**
         * TotalsPeriod
         * @enum {string}
         */
        TotalsPeriod: "week" | "month" | "year";
        /**
         * PeriodTotals
         * @description The sums of one week, month or year: the cleaned numbers of its workouts (0 for one with none).
         */
        PeriodTotals: {
            /**
             * First Day
             * Format: date
             */
            first_day: string;
            /** Workouts */
            workouts: number;
            /** Distance M */
            distance_m: number;
            /** Moving S */
            moving_s: number;
            /** Climb M */
            climb_m: number;
            /** Load Points */
            load_points: number;
            /** Without Points */
            without_points: number;
        };
        /**
         * Totals
         * @description ``count`` weeks, months or years up to the athlete's today, or up to ``skip`` periods before it, oldest
         *     first, every one listed.
         */
        Totals: {
            period: components["schemas"]["TotalsPeriod"];
            scope: components["schemas"]["FitnessScope"];
            /**
             * Today
             * Format: date
             */
            today: string;
            /** Totals */
            totals: components["schemas"]["PeriodTotals"][];
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /**
         * Heatmap
         * @description The light (25 m) lines of one year's outdoor workouts, or of every year's (``display_read.heatmap``),
         *     oldest first. Positions: where the athlete trains; this answer and the detailed one (``HeatmapDetail``)
         *     are the doors they leave the server through, to the heatmap page.
         */
        Heatmap: {
            /** Year */
            year: number | null;
            sport: components["schemas"]["Sport"] | null;
            /** Lines */
            lines: components["schemas"]["HeatmapLine"][];
            /** Points */
            points: number;
            /** Capped */
            capped: boolean;
            /** Pending */
            pending: boolean;
            /** Missing */
            missing: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /**
         * HeatmapLine
         * @description One outdoor workout on the heatmap: its training segments (never a cut one: a car drive or a lift).
         */
        HeatmapLine: {
            /** Workout Id */
            workout_id: number;
            sport: components["schemas"]["Sport"];
            /** Segments */
            segments: number[][][];
        };
        /**
         * HeatmapBox
         * @description A box in degrees: south, west, north, east (east may be past 180, across the date line).
         */
        HeatmapBox: {
            /** South */
            south: number;
            /** West */
            west: number;
            /** North */
            north: number;
            /** East */
            east: number;
        };
        /**
         * HeatmapDetail
         * @description The detailed (3 m) lines of the outdoor workouts that pass through a zoomed-in map's box, each clipped
         *     to ``box`` (``display_read.heatmap_detail``: the pieces that meet it, every point a stored one), oldest
         *     first. Positions: where the athlete trains, to the heatmap page only.
         */
        HeatmapDetail: {
            /** Year */
            year: number | null;
            sport: components["schemas"]["Sport"] | null;
            box: components["schemas"]["HeatmapBox"];
            /** Lines */
            lines: components["schemas"]["HeatmapLine"][];
            /** Points */
            points: number;
            /** Capped */
            capped: boolean;
        };
        /**
         * HeatmapDetailIn
         * @description A zoomed-in heatmap's view (heatmap round 2): its box in degrees, the year (None: every year) and the
         *     sport (None: every sport). In the body of a POST, never in a URL: a position never goes into an address.
         *     Numbers only (strict: ``true`` or ``"10"`` is refused); nothing else (an unknown field is refused).
         */
        HeatmapDetailIn: {
            /** South */
            south: number;
            /** West */
            west: number;
            /** North */
            north: number;
            /** East */
            east: number;
            /** Year */
            year?: number | null;
            sport?: components["schemas"]["Sport"] | null;
        };
        /**
         * ThresholdConfidence
         * @enum {string}
         */
        ThresholdConfidence: "high" | "medium" | "low";
        /** ThresholdInForce */
        ThresholdInForce: {
            /** Value */
            value: number;
            source: components["schemas"]["ThresholdSource"];
            confidence: components["schemas"]["ThresholdConfidence"];
            /** Since */
            since: string | null;
            /** Back Dated */
            back_dated: boolean;
        };
        /**
         * ThresholdKey
         * @description The values the load is worked out with (the engine's ``ALL_KEYS``, in its order; a test holds the two
         *     equal). In SI units: W, m/s, beats per minute.
         * @enum {string}
         */
        ThresholdKey: "ride.ftp" | "run.critical_speed" | "swim.css" | "athlete.resting_hr" | "run.threshold_hr" | "run.max_hr" | "ride.threshold_hr" | "ride.max_hr" | "swim.threshold_hr" | "swim.max_hr" | "other.threshold_hr" | "other.max_hr";
        /**
         * ThresholdSource
         * @description Where a value in force came from (``thresholds_read.Source``).
         * @enum {string}
         */
        ThresholdSource: "typed" | "accepted" | "copied_from_run" | "copied_from_ride" | "assumed";
        /**
         * ThresholdStored
         * @description One value he typed in or accepted.
         */
        ThresholdStored: {
            /** Id */
            id: number;
            /** Value */
            value: number;
            /** Since */
            since: string | null;
            /** Accepted */
            accepted: boolean;
            confidence: components["schemas"]["ThresholdConfidence"];
            /** Back Dated */
            back_dated: boolean;
            /** Made On */
            made_on: string | null;
        };
        /** ThresholdValues */
        ThresholdValues: {
            key: components["schemas"]["ThresholdKey"];
            /** Low */
            low: number;
            /** High */
            high: number;
            in_force: components["schemas"]["ThresholdInForce"] | null;
            /** Entries */
            entries: components["schemas"]["ThresholdStored"][];
        };
        /** Thresholds */
        Thresholds: {
            /**
             * Today
             * Format: date
             */
            today: string;
            /** Keys */
            keys: components["schemas"]["ThresholdValues"][];
        };
        /**
         * ThresholdOffers
         * @description The two lists of suggestions (``thresholds.Offers``).
         * @enum {string}
         */
        ThresholdOffers: "open" | "steps";
        /**
         * RestingFiles
         * @description How far the files are read for the resting heart rate the watch wrote. Only ``read`` gives a suggestion
         *     for that value: half of the files could name another.
         * @enum {string}
         */
        RestingFiles: "read" | "reading" | "unread";
        /**
         * ThresholdBasis
         * @description How a suggested value was worked out (the engine's ``BASIS_*`` of a suggestion).
         * @enum {string}
         */
        ThresholdBasis: "best_20min_power_x095" | "critical_speed_2param_3to20min" | "best_20min_speed_x095" | "best_20min_hr_x095" | "robust_max_5s_hr" | "median_watch_resting_hr";
        /**
         * ThresholdDay
         * @description A day a suggested resting heart rate rests on, with what the watch wrote that day.
         */
        ThresholdDay: {
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Bpm */
            bpm: number;
        };
        /**
         * ThresholdEvidence
         * @description A workout a suggestion rests on, with the numbers that count (null: not of this workout, or not what
         *     this value rests on).
         */
        ThresholdEvidence: {
            /** Workout Id */
            workout_id: number | null;
            /**
             * Day
             * Format: date
             */
            day: string;
            sport: components["schemas"]["Sport"];
            /** Hard */
            hard: boolean;
            /** Best 20Min Power W */
            best_20min_power_w: number | null;
            /** Best 20Min Hr Bpm */
            best_20min_hr_bpm: number | null;
            /** Best Hr Bpm */
            best_hr_bpm: number | null;
            /** Best Hr Window S */
            best_hr_window_s: number | null;
            /** Peak 5S Hr Bpm */
            peak_5s_hr_bpm: number | null;
            /** Best 3Min Speed Mps */
            best_3min_speed_mps: number | null;
            /** Best 5Min Speed Mps */
            best_5min_speed_mps: number | null;
            /** Best 10Min Speed Mps */
            best_10min_speed_mps: number | null;
            /** Best 20Min Speed Mps */
            best_20min_speed_mps: number | null;
        };
        /**
         * ThresholdOffer
         * @description A suggestion. It changes nothing until he accepts it.
         */
        ThresholdOffer: {
            key: components["schemas"]["ThresholdKey"];
            /**
             * Made At
             * Format: date-time
             */
            made_at: string;
            /** Value */
            value: number;
            /**
             * Made On
             * Format: date
             */
            made_on: string;
            /**
             * Since
             * Format: date
             */
            since: string;
            /** Back Dated */
            back_dated: boolean;
            /** In Force */
            in_force: number | null;
            /** Step Before */
            step_before: number | null;
            confidence: components["schemas"]["ThresholdConfidence"];
            basis: components["schemas"]["ThresholdBasis"] | null;
            /** Warnings */
            warnings: components["schemas"]["ThresholdWarning"][];
            needs: components["schemas"]["ThresholdOfferRef"] | null;
            /** Fits */
            fits: boolean;
            /** Evidence */
            evidence: components["schemas"]["ThresholdEvidence"][];
            /** Days */
            days: components["schemas"]["ThresholdDay"][];
            /** Reworks */
            reworks: components["schemas"]["ThresholdReworks"][] | null;
        };
        /** ThresholdOfferList */
        ThresholdOfferList: {
            offers: components["schemas"]["ThresholdOffers"];
            /** Items */
            items: components["schemas"]["ThresholdOffer"][];
            resting_hr_files: components["schemas"]["RestingFiles"];
        };
        /**
         * ThresholdOfferRef
         * @description Which suggestion: its three values as the list gave them.
         */
        ThresholdOfferRef: {
            key: components["schemas"]["ThresholdKey"];
            /**
             * Made At
             * Format: date-time
             */
            made_at: string;
            /** Value */
            value: number;
        };
        /**
         * ThresholdReworks
         * @description Workouts of a sport whose load comes from heart rate, so changes with the resting one.
         */
        ThresholdReworks: {
            sport: components["schemas"]["Sport"];
            /** Workouts */
            workouts: number;
        };
        /**
         * ThresholdWarning
         * @description What to look at before accepting (the engine's ``WARN_*`` that a suggestion can carry, and ours).
         * @enum {string}
         */
        ThresholdWarning: "first_max_hr" | "single_activity" | "possible_hr_spike" | "short_hr_window" | "cadence_lock_nearby" | "gpx_altitude" | "accept_with_max_hr" | "few_days" | "watch_hardly_changes" | "watches_differ";
        /** ThresholdValueIn */
        ThresholdValueIn: {
            key: components["schemas"]["ThresholdKey"];
            /** Value */
            value: number;
        };
        /**
         * ThresholdValuesIn
         * @description Values typed in, in one change: those that belong together (a threshold heart rate and its max) are
         *     checked together. ``since``: the day in his home zone they count from; null: all his past workouts.
         */
        ThresholdValuesIn: {
            /** Since */
            since: string | null;
            /** Values */
            values: components["schemas"]["ThresholdValueIn"][];
        };
        /**
         * ThresholdRemoveIn
         * @description One value of a key's ``entries``, with the value he saw: another one there now is a 409.
         */
        ThresholdRemoveIn: {
            /** Id */
            id: number;
            /** Value */
            value: number;
        };
        /**
         * ThresholdAcceptIn
         * @description One suggestion, or a threshold heart rate with the max it needs.
         */
        ThresholdAcceptIn: {
            offers: components["schemas"]["ThresholdOffers"];
            /** Accept */
            accept: components["schemas"]["ThresholdOfferRef"][];
        };
        /** ThresholdDismissIn */
        ThresholdDismissIn: {
            offers: components["schemas"]["ThresholdOffers"];
            dismiss: components["schemas"]["ThresholdOfferRef"];
        };
        /**
         * GarminSync
         * @description The Garmin sync. Every moment is on the home zone's clock, with its offset.
         */
        GarminSync: {
            /** Enabled */
            enabled: boolean;
            /** Running */
            running: boolean;
            /** Asked */
            asked: boolean;
            result: components["schemas"]["GarminSyncResult"] | null;
            /** Last Run */
            last_run: string | null;
            /** Last Ok */
            last_ok: string | null;
            /** Failing Since */
            failing_since: string | null;
            /** Next Run */
            next_run: string | null;
            /** Hold Until */
            hold_until: string | null;
            counts: components["schemas"]["GarminSyncCounts"];
            /** Came Total */
            came_total: number;
            /** Retrying */
            retrying: number;
            /** Given Up */
            given_up: number;
            /** No File */
            no_file: number;
            /** Missed */
            missed: components["schemas"]["GarminSyncMissed"][];
        };
        /**
         * GarminSyncCounts
         * @description What the last run did (``training.codes.SYNC_COUNTS``).
         */
        GarminSyncCounts: {
            /** Listed */
            listed: number;
            /** Came */
            came: number;
            /** Had */
            had: number;
            /** Unread */
            unread: number;
            /** Simple */
            simple: number;
            /** Failed */
            failed: number;
            /** Outside */
            outside: number;
        };
        /** GarminSyncMissed */
        GarminSyncMissed: {
            /** Id */
            id: number;
            /** Local Start */
            local_start: string | null;
            /** Name */
            name: string | null;
            reason: components["schemas"]["GarminSyncReason"] | null;
        };
        /**
         * GarminSyncReason
         * @description Why a workout didn't come (``training.codes.SYNC_ITEM_CODES``; a test holds the two equal).
         * @enum {string}
         */
        GarminSyncReason: "internal_error" | "key_rejected" | "token_rejected" | "forbidden" | "rate_limited" | "not_found" | "service_unavailable" | "http_error" | "network_error" | "bad_token" | "bad_response" | "response_too_large" | "download_not_a_file" | "download_too_large" | "not_the_workout" | "no_workout_file" | "by_hand" | "no_samples";
        /**
         * GarminSyncResult
         * @description How the last run ended (``training.codes.SyncResult``; a test holds the two equal).
         * @enum {string}
         */
        GarminSyncResult: "" | "ok" | "more" | "stopped" | "internal_error" | "no_key" | "key_rejected" | "token_rejected" | "forbidden" | "rate_limited" | "not_found" | "service_unavailable" | "http_error" | "network_error" | "bad_token" | "bad_response" | "response_too_large" | "download_not_a_file" | "download_too_large";
        /** GarminSyncIn */
        GarminSyncIn: {
            /** Enabled */
            enabled: boolean;
        };
        /**
         * Home
         * @description The first page: this week, fitness, the latest workouts, new records, the streak, what needs a look.
         */
        Home: {
            /**
             * Today
             * Format: date
             */
            today: string;
            week: components["schemas"]["HomeWeek"];
            fitness: components["schemas"]["FitnessChart"];
            /** Latest */
            latest: components["schemas"]["Workout"][];
            /** Records Days */
            records_days: number;
            /** Records */
            records: components["schemas"]["HomeRecordWorkout"][];
            /** Records More */
            records_more: number;
            /** Milestones */
            milestones: components["schemas"]["HomeMilestone"][];
            streak_weeks: components["schemas"]["StreakDays"];
            /** This Week Counts */
            this_week_counts: boolean;
            /** Days */
            days: components["schemas"]["HomeDay"][];
            cards: components["schemas"]["HomeCards"];
            /** Progress */
            progress: components["schemas"]["HomeProgress"][];
            /** Records To Check */
            records_to_check: number;
            /** Sync Failing */
            sync_failing: boolean;
            sleep: components["schemas"]["SleepNow"];
            /** Withings Failing */
            withings_failing: boolean;
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /**
         * HomeCard
         * @description One of the three is there: ``weight`` and ``sleep`` for those keys, ``sport`` for every other one.
         */
        HomeCard: {
            key: components["schemas"]["HomeCardKey"];
            sport: components["schemas"]["HomeSportCard"] | null;
            weight: components["schemas"]["HomeWeightCard"] | null;
            sleep: components["schemas"]["SleepLatest"] | null;
        };
        /**
         * HomeCardChoice
         * @description A card he can have (there is data for it), or has.
         */
        HomeCardChoice: {
            key: components["schemas"]["HomeCardKey"];
            /** Shown */
            shown: boolean;
        };
        /**
         * HomeCardKey
         * @description The cards he can have on Home: ``codes.HOME_CARD_KEYS``, in its order (a test holds the two equal).
         * @enum {string}
         */
        HomeCardKey: "ride" | "run" | "swim" | "walk_hike" | "ski" | "row" | "multisport" | "strength" | "weight" | "sleep";
        /** HomeCardWeek */
        HomeCardWeek: {
            /**
             * Start
             * Format: date
             */
            start: string;
            /** Workouts */
            workouts: number;
            /** Pending */
            pending: number;
            /** Distance M */
            distance_m: number;
            /** Moving S */
            moving_s: number;
        };
        /** HomeCardYear */
        HomeCardYear: {
            /** Year */
            year: number;
            /**
             * Through
             * Format: date
             */
            through: string;
            /** Workouts */
            workouts: number;
            /** Distance M */
            distance_m: number;
            /** Moving S */
            moving_s: number;
        };
        /** HomeCards */
        HomeCards: {
            /** Cards */
            cards: components["schemas"]["HomeCard"][];
            /** Choices */
            choices: components["schemas"]["HomeCardChoice"][];
            suggestion: components["schemas"]["HomeSuggestion"] | null;
        };
        /** HomeDay */
        HomeDay: {
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Workouts */
            workouts: number;
            /** Pending */
            pending: number;
            /** Counts */
            counts: boolean;
            /** Not Training */
            not_training: number;
        };
        /**
         * HomeMeasure
         * @description What a sport's card counts: its distance, or the time of a sport whose workouts have none.
         * @enum {string}
         */
        HomeMeasure: "distance" | "moving_time";
        /**
         * HomeMilestone
         * @description A round number reached in the days of ``Home.records_days`` (all: ``GET records/milestones``).
         */
        HomeMilestone: {
            sport: components["schemas"]["Sport"] | null;
            measure: components["schemas"]["MilestoneMeasure"];
            /** Goal */
            goal: number;
            name: components["schemas"]["MilestoneName"] | null;
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Workout Id */
            workout_id: number;
        };
        /**
         * HomeProgress
         * @description A sport that has a word on the page "Progress".
         */
        HomeProgress: {
            sport: components["schemas"]["Sport"];
            /** Words */
            words: string;
        };
        /**
         * HomeRecord
         * @description An all-time record (the best of its list today) set in the last days.
         */
        HomeRecord: {
            sport: components["schemas"]["Sport"];
            /** Effort */
            effort: string;
            /** Value */
            value: number;
            unit: components["schemas"]["RecordUnit"];
            /** Race Clock S */
            race_clock_s: number | null;
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Before Value */
            before_value: number | null;
            /** Before Race Clock S */
            before_race_clock_s: number | null;
            /** Before Day */
            before_day: string | null;
            /** Compared Value */
            compared_value: number | null;
            /** Compared Before */
            compared_before: number | null;
        };
        /**
         * HomeRecordWorkout
         * @description A workout of the last days and the all-time records it holds.
         */
        HomeRecordWorkout: {
            workout: components["schemas"]["Workout"];
            best: components["schemas"]["HomeRecord"];
            /** Others */
            others: number;
            /** To Check */
            to_check: boolean;
        };
        /** HomeSportCard */
        HomeSportCard: {
            sport: components["schemas"]["Sport"];
            measure: components["schemas"]["HomeMeasure"];
            /** Weeks */
            weeks: components["schemas"]["HomeCardWeek"][];
            this_year: components["schemas"]["HomeCardYear"];
            last_year: components["schemas"]["HomeCardYear"];
            latest: components["schemas"]["Workout"];
        };
        /** HomeSportWeek */
        HomeSportWeek: {
            sport: components["schemas"]["Sport"];
            /** Workouts */
            workouts: number;
            /** Distance M */
            distance_m: number;
            /** Usual Distance M */
            usual_distance_m: number | null;
        };
        /** HomeSuggestion */
        HomeSuggestion: {
            key: components["schemas"]["HomeCardKey"];
            /** Show */
            show: boolean;
            /** Count */
            count: number;
            /** Of Weeks */
            of_weeks: number;
        };
        /**
         * HomeUsualWeek
         * @description The median of the last full weeks, each from Monday up to the same weekday as this one, each number on
         *     its own (so half a workout is possible).
         */
        HomeUsualWeek: {
            /** Workouts */
            workouts: number;
            /** Moving S */
            moving_s: number;
            /** Load Points */
            load_points: number;
            /** Pending */
            pending: number;
        };
        /** HomeWeek */
        HomeWeek: {
            /**
             * Start
             * Format: date
             */
            start: string;
            /**
             * Through
             * Format: date
             */
            through: string;
            /** Workouts */
            workouts: number;
            /** Pending */
            pending: number;
            /** Distance M */
            distance_m: number;
            /** Moving S */
            moving_s: number;
            /** Load Points */
            load_points: number;
            /** Not Training */
            not_training: number;
            /** Sports */
            sports: components["schemas"]["HomeSportWeek"][];
            /** Weeks */
            weeks: number;
            /** Weeks Needed */
            weeks_needed: number;
            usual: components["schemas"]["HomeUsualWeek"] | null;
        };
        /** HomeWeightCard */
        HomeWeightCard: {
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Kilograms */
            kilograms: number;
            four_weeks: components["schemas"]["WeightChange"] | null;
            twelve_weeks: components["schemas"]["WeightChange"] | null;
        };
        /**
         * Sign
         * @description Named as in ``sleep.NUMBERS``.
         * @enum {string}
         */
        Sign: "asleep_s" | "heart_rate" | "breathing";
        /**
         * Situation
         * @description What the page says about last night: a sentence each.
         * @enum {string}
         */
        Situation: "here" | "waiting" | "none" | "never" | "first" | "refused" | "not_connected";
        /**
         * SleepBeside
         * @description Another sleep of the day, not counted in its night. ``nap`` false: too long or too early for a nap, and
         *     too far from the night to be a part of it.
         */
        SleepBeside: {
            /**
             * Start
             * Format: date-time
             */
            start: string;
            /**
             * End
             * Format: date-time
             */
            end: string;
            /** Asleep S */
            asleep_s: number;
            /** Nap */
            nap: boolean;
        };
        /** SleepDay */
        SleepDay: {
            /**
             * Day
             * Format: date
             */
            day: string;
            night: components["schemas"]["SleepNight"] | null;
            /** Naps */
            naps: components["schemas"]["SleepBeside"][];
        };
        /**
         * SleepFar
         * @description A number of the night that was unusual for him. ``by``: how far from the middle one of ``usual`` (below
         *     0: less), as both are shown: whole minutes in seconds, whole beats or breaths a minute.
         */
        SleepFar: {
            sign: components["schemas"]["Sign"];
            /** By */
            by: number;
        };
        /** SleepLatest */
        SleepLatest: {
            day: components["schemas"]["SleepDay"];
            usual: components["schemas"]["SleepUsuals"];
            remark: components["schemas"]["SleepRemark"] | null;
        };
        /**
         * SleepNight
         * @description null: not measured. Seconds; beats and breaths a minute; ``hrv_...``: milliseconds (RMSSD).
         */
        SleepNight: {
            /**
             * Start
             * Format: date-time
             */
            start: string;
            /**
             * End
             * Format: date-time
             */
            end: string;
            /** Asleep S */
            asleep_s: number;
            /** Parts */
            parts: number;
            /** In Bed S */
            in_bed_s: number | null;
            /** Light S */
            light_s: number | null;
            /** Deep S */
            deep_s: number | null;
            /** Rem S */
            rem_s: number | null;
            /** Awake S */
            awake_s: number | null;
            /** Wake Ups */
            wake_ups: number | null;
            /** Got Up */
            got_up: number | null;
            /** To Sleep S */
            to_sleep_s: number | null;
            /** Heart Rate */
            heart_rate: number | null;
            /** Lowest Heart Rate */
            lowest_heart_rate: number | null;
            /** Breathing */
            breathing: number | null;
            /** Snoring S */
            snoring_s: number | null;
            /** Hrv Start */
            hrv_start: number | null;
            /** Hrv End */
            hrv_end: number | null;
        };
        /**
         * SleepNow
         * @description ``situation``: ``here`` (last night is there), ``waiting`` (it is his morning, and it isn't yet),
         *     ``none`` (none has come for today), ``never`` (connected, and no night at all), ``first`` (connected, and
         *     not read yet), ``refused`` (Withings doesn't allow it), ``not_connected``.
         */
        SleepNow: {
            situation: components["schemas"]["Situation"];
            /** Running */
            running: boolean;
            /** Look */
            look: boolean;
            /** Failing */
            failing: boolean;
        };
        /**
         * SleepRemark
         * @description What was unusual in a night, compared with the nights that make ``usual``.
         */
        SleepRemark: {
            /** Nights */
            nights: number;
            /** Nights Needed */
            nights_needed: number;
            /** Far */
            far: components["schemas"]["SleepFar"][] | null;
            /** Hard Days */
            hard_days: number;
        };
        /**
         * SleepUsual
         * @description The middle half of his nights, from ``low`` to ``high``, and the middle one.
         */
        SleepUsual: {
            /** Low */
            low: number;
            /** Middle */
            middle: number;
            /** High */
            high: number;
            /** Nights */
            nights: number;
        };
        /**
         * SleepUsuals
         * @description What was usual before a night, number by number; null: fewer than 7 nights have it. ``start`` and
         *     ``end``: minutes on his clock from the midnight the night's day begins with (-45: 23:15 the evening
         *     before).
         */
        SleepUsuals: {
            start: components["schemas"]["SleepUsual"] | null;
            end: components["schemas"]["SleepUsual"] | null;
            asleep_s: components["schemas"]["SleepUsual"] | null;
            light_s: components["schemas"]["SleepUsual"] | null;
            deep_s: components["schemas"]["SleepUsual"] | null;
            rem_s: components["schemas"]["SleepUsual"] | null;
            awake_s: components["schemas"]["SleepUsual"] | null;
            wake_ups: components["schemas"]["SleepUsual"] | null;
            got_up: components["schemas"]["SleepUsual"] | null;
            to_sleep_s: components["schemas"]["SleepUsual"] | null;
            heart_rate: components["schemas"]["SleepUsual"] | null;
            lowest_heart_rate: components["schemas"]["SleepUsual"] | null;
            breathing: components["schemas"]["SleepUsual"] | null;
            snoring_s: components["schemas"]["SleepUsual"] | null;
            hrv_start: components["schemas"]["SleepUsual"] | null;
            hrv_end: components["schemas"]["SleepUsual"] | null;
        };
        /** WeightChange */
        WeightChange: {
            /**
             * Since
             * Format: date
             */
            since: string;
            /** Kilograms */
            kilograms: number;
        };
        /** HomeCardIn */
        HomeCardIn: {
            /** Shown */
            shown: boolean;
        };
        /**
         * Weight
         * @description ``days``, ``kilograms`` and ``smoothed`` go together, oldest first; a day without a weight is not
         *     there. ``smoothed``: the average of the weights of that day and the six days before it.
         */
        Weight: {
            /**
             * Today
             * Format: date
             */
            today: string;
            /** Days */
            days: string[];
            /** Kilograms */
            kilograms: number[];
            /** Smoothed */
            smoothed: number[];
            /** Line Starts */
            line_starts: string[];
            /** Typed */
            typed: string[];
            four_weeks: components["schemas"]["WeightChange"] | null;
            a_year: components["schemas"]["WeightChange"] | null;
            /** Unreadable */
            unreadable: number;
        };
        /** WeightIn */
        WeightIn: {
            /** Day */
            day: string;
            /** Kilograms */
            kilograms: number;
        };
        /**
         * Withings
         * @description Moments are on the clock of his home zone. ``result``: a code (``codes.WITHINGS_RESULTS``); empty: not
         *     fetched yet.
         */
        Withings: {
            /** Has Key */
            has_key: boolean;
            /** Has Storage Key */
            has_storage_key: boolean;
            /** Connected */
            connected: boolean;
            /** Running */
            running: boolean;
            /** Last Run At */
            last_run_at: string | null;
            /** Last Ok At */
            last_ok_at: string | null;
            /** Hold Until */
            hold_until: string | null;
            /** Result */
            result: string;
            counts: components["schemas"]["WithingsCounts"];
            /** Scale Weights */
            scale_weights: number;
            /** Unreadable */
            unreadable: number;
            /** Nights */
            nights: number;
            /** Unreadable Nights */
            unreadable_nights: number;
            /** Nights Result */
            nights_result: string;
            /** Sleep Refused */
            sleep_refused: boolean;
        };
        /**
         * WithingsCounts
         * @description What the last fetch did: numbers of weighings and of times in bed (``nights_...``), never what they
         *     say.
         */
        WithingsCounts: {
            /** New */
            new: number;
            /** Changed */
            changed: number;
            /** Removed */
            removed: number;
            /** Doubtful */
            doubtful: number;
            /** Others */
            others: number;
            /** Odd */
            odd: number;
            /** Not Believed */
            not_believed: number;
            /** Nights New */
            nights_new: number;
            /** Nights Changed */
            nights_changed: number;
            /** Nights Removed */
            nights_removed: number;
            /** Nights Others */
            nights_others: number;
            /** Nights Odd */
            nights_odd: number;
            /** Nights Not Believed */
            nights_not_believed: number;
            /** Withings Status */
            withings_status: number;
        };
        /** WithingsConnect */
        WithingsConnect: {
            /** Url */
            url: string;
        };
        /**
         * Told
         * @description After a disconnect: does Withings know?
         * @enum {string}
         */
        Told: "told" | "not_told" | "nothing";
        /** WithingsDisconnected */
        WithingsDisconnected: {
            /** Has Key */
            has_key: boolean;
            /** Has Storage Key */
            has_storage_key: boolean;
            /** Connected */
            connected: boolean;
            /** Running */
            running: boolean;
            /** Last Run At */
            last_run_at: string | null;
            /** Last Ok At */
            last_ok_at: string | null;
            /** Hold Until */
            hold_until: string | null;
            /** Result */
            result: string;
            counts: components["schemas"]["WithingsCounts"];
            /** Scale Weights */
            scale_weights: number;
            /** Unreadable */
            unreadable: number;
            /** Nights */
            nights: number;
            /** Unreadable Nights */
            unreadable_nights: number;
            /** Nights Result */
            nights_result: string;
            /** Sleep Refused */
            sleep_refused: boolean;
            at_withings: components["schemas"]["Told"];
        };
        /** WithingsDisconnectIn */
        WithingsDisconnectIn: {
            /** Keep Weights */
            keep_weights: boolean;
        };
        /** Progress */
        Progress: {
            files: components["schemas"]["ProgressFiles"];
            /** Files Left */
            files_left: number;
            state: components["schemas"]["ProgressState"];
            /** Failing */
            failing: boolean;
            /** As Of */
            as_of: string | null;
            /** Sports */
            sports: components["schemas"]["ProgressSport"][];
            /** Too Few */
            too_few: components["schemas"]["ProgressTooFew"][];
        };
        /**
         * ProgressAgainst
         * @enum {string}
         */
        ProgressAgainst: "90_days" | "a_year" | "three_years" | "five_years";
        /** ProgressComparison */
        ProgressComparison: {
            against: components["schemas"]["ProgressAgainst"];
            /** Words */
            words: string;
            /** Has Word */
            has_word: boolean;
            /** Why Not */
            why_not: string | null;
            /** Change */
            change: number | null;
            /** Low */
            low: number | null;
            /** High */
            high: number | null;
            /** Reasons */
            reasons: components["schemas"]["ProgressReason"][];
        };
        /**
         * ProgressFiles
         * @description How far his files are read for this. Only ``read`` gives answers.
         * @enum {string}
         */
        ProgressFiles: "read" | "reading" | "unread";
        /**
         * ProgressLine
         * @description ``days``, ``changes``, ``lows`` and ``highs`` go together, oldest first, two weeks apart; the last one
         *     is ``told_for``. None: too few workouts around that day (a gap).
         */
        ProgressLine: {
            /** Days */
            days: string[];
            /** Changes */
            changes: (number | null)[];
            /** Lows */
            lows: (number | null)[];
            /** Highs */
            highs: (number | null)[];
        };
        /** ProgressReason */
        ProgressReason: {
            /** Text */
            text: string;
            /** Workout Id */
            workout_id: number | null;
            /** Day */
            day: string | null;
        };
        /** ProgressSport */
        ProgressSport: {
            sport: components["schemas"]["Sport"];
            /** Headline */
            headline: string;
            /** Has Word */
            has_word: boolean;
            /** Measured */
            measured: string;
            /** Pace */
            pace: boolean;
            /**
             * Told For
             * Format: date
             */
            told_for: string;
            line: components["schemas"]["ProgressLine"];
            /** Pace S Per 100M */
            pace_s_per_100m: number | null;
            /** Comparisons */
            comparisons: components["schemas"]["ProgressComparison"][];
            /** No Words */
            no_words: string | null;
            /** Notes */
            notes: string[];
        };
        /**
         * ProgressState
         * @enum {string}
         */
        ProgressState: "current" | "updating" | "new_week" | "waiting";
        /** ProgressTooFew */
        ProgressTooFew: {
            sport: components["schemas"]["Sport"];
            /** Text */
            text: string;
        };
        /** Sleep */
        Sleep: {
            /**
             * Today
             * Format: date
             */
            today: string;
            now: components["schemas"]["SleepNow"];
            last: components["schemas"]["SleepLatest"] | null;
            /**
             * First
             * Format: date
             */
            first: string;
            /** Asleep S */
            asleep_s: (number | null)[];
            /** Load */
            load: (number | null)[];
            /** Months */
            months: components["schemas"]["SleepMonth"][];
            machine: components["schemas"]["SleepMachine"] | null;
            /** Unreadable */
            unreadable: number;
        };
        /**
         * SleepMachine
         * @description His nights with the ResMed machine, a day an entry as in the page's other lists.
         */
        SleepMachine: {
            /**
             * Latest
             * Format: date
             */
            latest: string;
            /** Mask S */
            mask_s: (number | null)[];
            /** Per Hour */
            per_hour: (number | null)[];
        };
        /** SleepMonth */
        SleepMonth: {
            /** Month */
            month: string;
            /** Days */
            days: number;
        };
        /** SleepMachineShort */
        SleepMachineShort: {
            /** Use S */
            use_s: number;
            /** Per Hour */
            per_hour: number | null;
        };
        /** SleepMonthDay */
        SleepMonthDay: {
            /**
             * Day
             * Format: date
             */
            day: string;
            night: components["schemas"]["SleepNight"] | null;
            /** Naps */
            naps: components["schemas"]["SleepBeside"][];
            machine: components["schemas"]["SleepMachineShort"] | null;
        };
        /** SleepMonthDays */
        SleepMonthDays: {
            /** Month */
            month: string;
            /** Days */
            days: components["schemas"]["SleepMonthDay"][];
        };
        /**
         * EventKind
         * @enum {string}
         */
        EventKind: "obstructive_apnea" | "central_apnea" | "apnea" | "hypopnea" | "arousal";
        /** SleepApart */
        SleepApart: {
            /**
             * Start
             * Format: date-time
             */
            start: string;
            /**
             * End
             * Format: date-time
             */
            end: string;
        };
        /** SleepEvent */
        SleepEvent: {
            kind: components["schemas"]["EventKind"];
            /**
             * Start
             * Format: date-time
             */
            start: string;
            /** Length S */
            length_s: number;
            /** At S */
            at_s: number | null;
        };
        /** SleepEventKind */
        SleepEventKind: {
            kind: components["schemas"]["EventKind"];
            /** Counted */
            counted: boolean;
            /** Events */
            events: number;
            /** Per Hour */
            per_hour: number | null;
        };
        /** SleepHour */
        SleepHour: {
            /** At S */
            at_s: number;
            /** Clock */
            clock: string;
        };
        /**
         * SleepLast
         * @description The last night there is, with what was usual before it.
         */
        SleepLast: {
            day: components["schemas"]["SleepDay"];
            usual: components["schemas"]["SleepUsuals"];
        };
        /**
         * SleepLine
         * @description One time line for the mat and the machine, in seconds that really passed since ``start``.
         */
        SleepLine: {
            /**
             * Start
             * Format: date-time
             */
            start: string;
            /** Length S */
            length_s: number;
            /** Hours */
            hours: components["schemas"]["SleepHour"][];
            /** In Bed */
            in_bed: components["schemas"]["SleepSpan"][];
            /** Asleep At S */
            asleep_at_s: number | null;
            /** Asleep At */
            asleep_at: string | null;
            /** Mask */
            mask: components["schemas"]["SleepSpan"][];
        };
        /**
         * SleepMachineNight
         * @description null: not on the card. ``whole`` false: not everything of the night could be read, so there may have
         *     been more events than these.
         */
        SleepMachineNight: {
            /** Use S */
            use_s: number;
            /** Per Hour */
            per_hour: number | null;
            /** Whole */
            whole: boolean;
            /** Read S */
            read_s: number | null;
            /** Put On */
            put_on: number | null;
            /** Overlap */
            overlap: boolean;
            /** Before The Night */
            before_the_night: boolean;
            /** Machine Per Hour */
            machine_per_hour: number | null;
            /** Leak Median */
            leak_median: number | null;
            /** Leak 95 */
            leak_95: number | null;
            /** Kinds */
            kinds: components["schemas"]["SleepEventKind"][];
            /** Events */
            events: components["schemas"]["SleepEvent"][];
            /** Apart */
            apart: components["schemas"]["SleepApart"][];
            /** On After S */
            on_after_s: number | null;
            /** Off Before S */
            off_before_s: number | null;
            usual: components["schemas"]["SleepMachineUsuals"];
        };
        /**
         * SleepMachineUsuals
         * @description What was usual of the machine's nights before this one; the kinds: events an hour. null: too few.
         */
        SleepMachineUsuals: {
            use_s: components["schemas"]["SleepUsual"] | null;
            put_on: components["schemas"]["SleepUsual"] | null;
            per_hour: components["schemas"]["SleepUsual"] | null;
            leak_median: components["schemas"]["SleepUsual"] | null;
            leak_95: components["schemas"]["SleepUsual"] | null;
            obstructive_apnea: components["schemas"]["SleepUsual"] | null;
            central_apnea: components["schemas"]["SleepUsual"] | null;
            apnea: components["schemas"]["SleepUsual"] | null;
            hypopnea: components["schemas"]["SleepUsual"] | null;
            arousal: components["schemas"]["SleepUsual"] | null;
        };
        /**
         * SleepOneNight
         * @description ``mat`` null: it has nothing for that day (its night may be null too: only a nap).
         */
        SleepOneNight: {
            /**
             * Day
             * Format: date
             */
            day: string;
            /**
             * Today
             * Format: date
             */
            today: string;
            mat: components["schemas"]["SleepLast"] | null;
            machine: components["schemas"]["SleepMachineNight"] | null;
            line: components["schemas"]["SleepLine"] | null;
            /** Mat Since */
            mat_since: string | null;
            /** Machine Until */
            machine_until: string | null;
            /** Unreadable */
            unreadable: number;
        };
        /**
         * SleepSpan
         * @description Where on the line, in seconds after its start, and when.
         */
        SleepSpan: {
            /** At S */
            at_s: number;
            /** Length S */
            length_s: number;
            /**
             * Start
             * Format: date-time
             */
            start: string;
            /**
             * End
             * Format: date-time
             */
            end: string;
        };
        /**
         * CholesterolUnit
         * @enum {string}
         */
        CholesterolUnit: "mmol_l" | "mg_dl";
        /** Health */
        Health: {
            /**
             * Today
             * Format: date
             */
            today: string;
            /** Can Store */
            can_store: boolean;
            now: components["schemas"]["HealthSide"];
            year_ago: components["schemas"]["HealthSide"];
            /** Entries */
            entries: components["schemas"]["HealthEntry"][];
            fitness: components["schemas"]["HealthFitness"];
        };
        /** HealthActivity */
        HealthActivity: {
            /** Points */
            points: number | null;
            /** Minutes */
            minutes: number | null;
            /** Weeks */
            weeks: number;
            /**
             * First
             * Format: date
             */
            first: string;
            /**
             * Last
             * Format: date
             */
            last: string;
            /** Unknown */
            unknown: string[];
            /** Waiting */
            waiting: string[];
        };
        /** HealthBloodPressure */
        HealthBloodPressure: {
            /** Upper */
            upper: number;
            /** Lower */
            lower: number;
            /** Treated */
            treated: boolean;
        };
        /** HealthBloodSugar */
        HealthBloodSugar: {
            unit: components["schemas"]["SugarUnit"];
            /** Value */
            value: number;
            /** Shown */
            shown: number;
            /** Diabetes */
            diabetes: boolean;
        };
        /** HealthCholesterol */
        HealthCholesterol: {
            unit: components["schemas"]["CholesterolUnit"];
            /** Total */
            total: number | null;
            /** Hdl */
            hdl: number | null;
            /** Non Hdl */
            non_hdl: number;
            /** Treated */
            treated: boolean;
        };
        /**
         * HealthEntry
         * @description One value he typed in. Of the six only the one of its ``kind`` is there; none: it can't be read.
         */
        HealthEntry: {
            /** Id */
            id: number;
            kind: components["schemas"]["HealthKind"];
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Readable */
            readable: boolean;
            height?: components["schemas"]["HealthHeight"] | null;
            blood_pressure?: components["schemas"]["HealthBloodPressure"] | null;
            cholesterol?: components["schemas"]["HealthCholesterol"] | null;
            blood_sugar?: components["schemas"]["HealthBloodSugar"] | null;
            smoking?: components["schemas"]["HealthSmoking"] | null;
            food?: components["schemas"]["HealthFood"] | null;
        };
        /**
         * HealthFitness
         * @description The number of the page Fitness, every sport together.
         */
        HealthFitness: {
            /** Today */
            today: number | null;
            /** Four Weeks Ago */
            four_weeks_ago: number | null;
            /** Building Up */
            building_up: boolean;
            /** Pending */
            pending: boolean;
            /** Outdated */
            outdated: boolean;
        };
        /** HealthFood */
        HealthFood: {
            /** Answers */
            answers: boolean[];
        };
        /** HealthHeight */
        HealthHeight: {
            /** Centimetres */
            centimetres: number;
        };
        /**
         * HealthKind
         * @description What he types in on the page "Health" (``HealthEntry.kind``).
         * @enum {string}
         */
        HealthKind: "height" | "blood_pressure" | "cholesterol" | "blood_sugar" | "smoking" | "food";
        /**
         * HealthSide
         * @description The eight parts as they were on ``day``.
         */
        HealthSide: {
            /**
             * Day
             * Format: date
             */
            day: string;
            /** Total */
            total: number | null;
            /** Parts There */
            parts_there: number;
            activity: components["schemas"]["HealthActivity"];
            sleep: components["schemas"]["HealthSleep"];
            weight: components["schemas"]["HealthWeight"];
            /** Typed */
            typed: components["schemas"]["HealthTyped"][];
        };
        /** HealthSleep */
        HealthSleep: {
            /** Points */
            points: number | null;
            /** Minutes */
            minutes: number | null;
            /** Nights */
            nights: number;
            /** Unreadable */
            unreadable: number;
        };
        /** HealthSmoking */
        HealthSmoking: {
            smoking: components["schemas"]["Smoking"];
            /** Stopped Year */
            stopped_year: number | null;
            /** Stopped Month */
            stopped_month: number | null;
            /** Smoke At Home */
            smoke_at_home: boolean;
        };
        /** HealthTyped */
        HealthTyped: {
            part: components["schemas"]["Part"];
            state: components["schemas"]["TypedState"];
            /** Points */
            points: number | null;
            /** Entry */
            entry: number | null;
        };
        /** HealthWeight */
        HealthWeight: {
            state: components["schemas"]["WeightState"];
            /** Points */
            points: number | null;
            /** Bmi */
            bmi: number | null;
            /** Kilograms */
            kilograms: number | null;
            /** Day */
            day: string | null;
            /** Height */
            height: number | null;
            /** Unreadable */
            unreadable: number;
        };
        /**
         * Part
         * @description In the order the page shows them.
         * @enum {string}
         */
        Part: "activity" | "sleep" | "weight" | "blood_pressure" | "cholesterol" | "blood_sugar" | "smoking" | "food";
        /**
         * Smoking
         * @enum {string}
         */
        Smoking: "never" | "stopped" | "vapes" | "smokes";
        /**
         * SugarUnit
         * @enum {string}
         */
        SugarUnit: "percent" | "mmol_mol";
        /**
         * TypedState
         * @enum {string}
         */
        TypedState: "there" | "ask_again" | "too_old" | "unreadable" | "missing";
        /**
         * WeightState
         * @enum {string}
         */
        WeightState: "there" | "no_weight" | "no_height" | "height_unreadable";
        /** BloodPressureIn */
        BloodPressureIn: {
            /** Upper */
            upper: number;
            /** Lower */
            lower: number;
            /** Treated */
            treated: boolean;
        };
        /** BloodSugarIn */
        BloodSugarIn: {
            unit: components["schemas"]["SugarUnit"];
            /** Value */
            value: number;
            /** Diabetes */
            diabetes: boolean;
        };
        /**
         * CholesterolIn
         * @description The total and the HDL, or the non-HDL alone.
         */
        CholesterolIn: {
            unit: components["schemas"]["CholesterolUnit"];
            /** Total */
            total?: number | null;
            /** Hdl */
            hdl?: number | null;
            /** Non Hdl */
            non_hdl?: number | null;
            /** Treated */
            treated: boolean;
        };
        /** FoodIn */
        FoodIn: {
            /** Answers */
            answers: boolean[];
        };
        /**
         * HealthEntryIn
         * @description Exactly one of the six.
         */
        HealthEntryIn: {
            /** Day */
            day: string;
            height?: components["schemas"]["HeightIn"] | null;
            blood_pressure?: components["schemas"]["BloodPressureIn"] | null;
            cholesterol?: components["schemas"]["CholesterolIn"] | null;
            blood_sugar?: components["schemas"]["BloodSugarIn"] | null;
            smoking?: components["schemas"]["SmokingIn"] | null;
            food?: components["schemas"]["FoodIn"] | null;
        };
        /** HeightIn */
        HeightIn: {
            /** Centimetres */
            centimetres: number;
        };
        /** SmokingIn */
        SmokingIn: {
            smoking: components["schemas"]["Smoking"];
            /** Stopped Year */
            stopped_year?: number | null;
            /** Stopped Month */
            stopped_month?: number | null;
            /** Smoke At Home */
            smoke_at_home: boolean;
        };
        /**
         * Explored
         * @description The squares he was in in a year, or ever (``explored_read.explored``). With a sport everything is of
         *     that sport alone, also what is new.
         */
        Explored: {
            /** Year */
            year: number | null;
            sport: components["schemas"]["Sport"] | null;
            squares: components["schemas"]["ExploredSquares"];
            /** Visits */
            visits: components["schemas"]["ExploredVisit"][];
            /** Total */
            total: number;
            /** New */
            new: number | null;
            /** Block */
            block: number;
            /** Sports */
            sports: components["schemas"]["Sport"][];
            /** Capped */
            capped: boolean;
            /** Pending */
            pending: boolean;
            /** Missing */
            missing: boolean;
        };
        /**
         * ExploredSquares
         * @description Squares of the web map at zoom 14, as columns of equal length: the first value of each is the first
         *     square's. Positions, as the heatmap's lines.
         */
        ExploredSquares: {
            /** Column */
            column: number[];
            /** Row */
            row: number[];
            /** Workouts */
            workouts: number[];
            /** In Year */
            in_year: number[];
            /** First */
            first: number[];
            /** Newest */
            newest: number[];
        };
        /** ExploredVisit */
        ExploredVisit: {
            /** Workout Id */
            workout_id: number;
            /**
             * Day
             * Format: date
             */
            day: string;
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    me: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Me"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    set_home_zone: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["HomeZoneIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HomeZone"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    workouts: {
        parameters: {
            query?: {
                offset?: number;
                limit?: number;
                year?: number | null;
                sport?: components["schemas"]["Sport"] | null;
                name?: string;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkoutPage"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    calendar: {
        parameters: {
            query?: {
                month?: string | null;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Calendar"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    workout: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workout_id: number;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkoutDetail"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    set_workout_edit: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workout_id: number;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["WorkoutEditIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkoutDetail"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    set_workout_records_choice: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workout_id: number;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RecordsChoiceIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RecordsChoiceAnswer"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    set_workout_not_training: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workout_id: number;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["NotTrainingIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["NotTrainingAnswer"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    workout_route: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                workout_id: number;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkoutRoute"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    workout_chart: {
        parameters: {
            query?: {
                max_points?: number;
                first_s?: number;
                last_s?: number | null;
            };
            header?: never;
            path: {
                workout_id: number;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkoutChart"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    freshness: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Freshness"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    fitness_chart: {
        parameters: {
            query: {
                first: string;
                last: string;
                scope?: "all" | "sport:ride" | "sport:run" | "sport:swim" | "sport:walk_hike" | "sport:ski" | "sport:row" | "sport:other" | "sport:multisport" | "sport:strength";
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FitnessChart"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    fitness_day: {
        parameters: {
            query: {
                day: string;
                scope?: "all" | "sport:ride" | "sport:run" | "sport:swim" | "sport:walk_hike" | "sport:ski" | "sport:row" | "sport:other" | "sport:multisport" | "sport:strength";
                limit?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FitnessDay"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    records: {
        parameters: {
            query?: {
                sport?: components["schemas"]["Sport"] | null;
                year?: number | null;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Records"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    records_new: {
        parameters: {
            query?: {
                limit?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["NewRecords"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    records_check: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RecordsCheck"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    records_milestones: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Milestones"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    streaks: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Streaks"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    totals: {
        parameters: {
            query: {
                period: "week" | "month" | "year";
                count?: number;
                scope?: "all" | "sport:ride" | "sport:run" | "sport:swim" | "sport:walk_hike" | "sport:ski" | "sport:row" | "sport:other" | "sport:multisport" | "sport:strength";
                skip?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Totals"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    heatmap: {
        parameters: {
            query?: {
                year?: number | null;
                sport?: components["schemas"]["Sport"] | null;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Heatmap"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    heatmap_detail: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["HeatmapDetailIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HeatmapDetail"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    thresholds: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Thresholds"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    threshold_offers: {
        parameters: {
            query: {
                /** @description The two lists of suggestions (``thresholds.Offers``). */
                offers: "open" | "steps";
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ThresholdOfferList"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    set_thresholds: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ThresholdValuesIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Thresholds"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    remove_threshold: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ThresholdRemoveIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Thresholds"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    accept_threshold: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ThresholdAcceptIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Thresholds"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    dismiss_threshold: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ThresholdDismissIn"];
            };
        };
        responses: {
            /** @description No Content */
            204: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    garmin_sync: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["GarminSync"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    set_garmin_sync: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["GarminSyncIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["GarminSync"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    run_garmin_sync: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["GarminSync"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    home: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Home"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    set_home_card: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                key: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["HomeCardIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HomeCardChoice"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    home_not_now: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                key: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HomeCardChoice"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    weight: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Weight"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    type_weight: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["WeightIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Weight"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    remove_weight: {
        parameters: {
            query: {
                day: string;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Weight"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    withings: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Withings"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    connect_withings: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WithingsConnect"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    run_withings: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Withings"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    disconnect_withings: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["WithingsDisconnectIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WithingsDisconnected"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    progress: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Progress"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    sleep: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Sleep"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    sleep_month: {
        parameters: {
            query: {
                month: string;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SleepMonthDays"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    sleep_night: {
        parameters: {
            query: {
                day: string;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SleepOneNight"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    look_for_sleep: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SleepNow"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    health: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Health"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    type_health: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["HealthEntryIn"];
            };
        };
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Health"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    remove_health: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                entry_id: number;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Health"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
    explored: {
        parameters: {
            query?: {
                year?: number | null;
                sport?: components["schemas"]["Sport"] | null;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Explored"];
                };
            };
            /** @description Forbidden */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Error"];
                };
            };
        };
    };
}
