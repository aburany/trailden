# Tailwind Plus blocks: not ours, not to publish

The `.tsx` files in this folder are adapted from **Tailwind Plus Application UI blocks** (the v4 React set,
downloaded by the repo's owner on 7 Dec 2026), converted to TypeScript and restyled to Catalyst's palette. They
stay under the [Tailwind Plus licence](https://tailwindcss.com/plus/license), bought by the repo's owner
(Personal licence), the same as Catalyst (`src/catalyst/NOTICE.md`).

- Use them anywhere in Trailden, and change them as needed.
- Never publish them on their own, as a kit, or in a public repo.
- Nobody else may read this repo until a Team licence is bought.
- An open-source (AGPL) release of the app would need this folder replaced or left out first: the files can't go
  under the AGPL.
- Only the blocks the pages use belong in the repo: never the ZIP or the other blocks.

Which block each file comes from (steps 7a, 7b and 7c):

| File | Block |
|---|---|
| `month-view.tsx` | Data display, Calendars, "Month view": the large grid and its small-screen form (a grid of days with a mark per workout, the chosen day's list below). Adapted: the data comes in as props (the weeks that hold a day of the month), an eighth column for the week's totals, links instead of the block's menus and buttons |
| `stacked-list.tsx` | Lists, Stacked lists, "With links": a list of rows, each a link over its whole width |
| `empty-state.tsx` | Feedback, Empty states, "With dashed border" (a box, not a button), with a Heroicon |
| `stats.tsx` | Data display, Stats, "Simple" (step 7b): a grid of numbers with their names, in a ringed box; two a row on a phone, four on a large screen |
| `button-group.tsx` | Elements, Button groups, "Basic" (step 7c): joined choices in one row. Adapted: each a link (the form chart's range is in the address), the chosen one filled and `aria-current` |

Where Catalyst has the piece (headings, badges, buttons, pagination, text), the pages use Catalyst's, so the app
has one look.
