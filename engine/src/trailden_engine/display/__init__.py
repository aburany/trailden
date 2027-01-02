"""What a page draws of one workout: the route line for a map, and the streams thinned for a chart.

    route = route_of(activity, prepared=prepared)     # once per activity, then stored: it holds positions
    chart = chart_of(activity, prepared=prepared)     # at most N points per channel, for a browser
    squares = squares_of(route.detail)                # the map's squares that line was in (``explored``)

Both read the activity's 1 Hz streams and its prepared (cleaned) form, nothing else (see the README, "The
route line and the chart streams"). The route and its squares are the results of the engine that hold
positions: they print as counts only, and ``to_dict()`` (``packed`` for the squares) is the one door they
leave through. The simplifier itself is ``trailden_engine.display.simplify.simplify``: metres in, indices out.
"""

from trailden_engine.display.chart import (
    CHANNEL_ALTITUDE,
    CHANNEL_CADENCE,
    CHANNEL_GAS,
    CHANNEL_HEART_RATE,
    CHANNEL_POWER,
    CHANNEL_SPEED,
    CHART_CHANNELS,
    ActivityChart,
    ChartSeries,
    ChartSettings,
    bucket_width,
    chart_of,
    thin,
)
from trailden_engine.display.explored import (
    GRID_SIDE,
    GRID_VERSION,
    GRID_ZOOM,
    SQUARE_BYTES,
    SquareArray,
    Visits,
    columns_and_rows,
    largest_block,
    packed,
    squares_along,
    squares_of,
    unpacked,
    visits_of,
)
from trailden_engine.display.route import (
    KIND_CUT,
    KIND_ROUTE,
    ActivityRoute,
    RouteLine,
    RouteSegment,
    RouteSettings,
    route_of,
)

__all__ = [
    "CHANNEL_ALTITUDE", "CHANNEL_CADENCE", "CHANNEL_GAS", "CHANNEL_HEART_RATE", "CHANNEL_POWER",
    "CHANNEL_SPEED", "CHART_CHANNELS", "GRID_SIDE", "GRID_VERSION", "GRID_ZOOM", "KIND_CUT", "KIND_ROUTE",
    "SQUARE_BYTES", "ActivityChart", "ActivityRoute", "ChartSeries", "ChartSettings", "RouteLine",
    "RouteSegment", "RouteSettings", "SquareArray", "Visits", "bucket_width", "chart_of",
    "columns_and_rows", "largest_block", "packed", "route_of", "squares_along", "squares_of", "thin",
    "unpacked", "visits_of",
]
