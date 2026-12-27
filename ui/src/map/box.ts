// How high the maps are, one place for each map and for the grey box that keeps its place while its code loads (so
// nothing jumps when the map comes). No MapLibre here: the pages read it before the map's chunk is there.
//
// - **The heatmap's map takes what is left of the window** under the page's words, with the legend still in the window:
//   the page says `data-fill-window`, the frame makes it as high as the window (layout/Frame.tsx), and the map is the
//   part that grows. It is never lower than it was before that, so on a phone or in a low window the page scrolls, as
//   any other: the map takes neither the wheel nor one finger (map/setup.ts, cooperative gestures).
// - **A workout's map** grows with the window too, by a share of it: the charts under it, whose pointer it follows, must
//   still be in sight beside it.
export const HEATMAP_BOX = 'min-h-[28rem] w-full grow rounded-lg sm:min-h-[36rem]'
/** The legend under the heatmap's map: its height, and so the room kept for it. */
export const LEGEND_BOX = 'mt-3 h-[4.125rem] flex-none'
export const ROUTE_BOX = 'h-72 w-full rounded-lg sm:h-[max(24rem,42svh)]'
