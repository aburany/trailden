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
}
