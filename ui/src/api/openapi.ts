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
        /** Workouts */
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
         * @description The sums of the workouts the week lists (``calendar_read``): a week adds up to what it shows.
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
        };
        /**
         * Freshness
         * @description Whether what the pages show is up to date (``training/freshness_read.py``). Not settled is per number,
         *     in the rows; the other three states are here.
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
        };
        /**
         * StalledReason
         * @enum {string}
         */
        StalledReason: "worker_silent" | "no_job" | "job_failed";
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
}
