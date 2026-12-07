"""What a page draws of one workout: the route line for a map, and the streams thinned for a chart.

    route = route_of(activity, prepared=prepared)     # once per activity, then stored: it holds positions
    chart = chart_of(activity, prepared=prepared)     # at most N points per channel, for a browser

Both read the activity's 1 Hz streams and its prepared (cleaned) form, nothing else (see the README, "The
route line and the chart streams"). The route is the one result of the engine that holds positions: it
prints as counts only, and ``to_dict()`` is the one door they leave through. The simplifier itself is
``trailden_engine.display.simplify.simplify``: metres in, indices out.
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
    "CHANNEL_SPEED", "CHART_CHANNELS", "KIND_CUT", "KIND_ROUTE", "ActivityChart", "ActivityRoute",
    "ChartSeries", "ChartSettings", "RouteLine", "RouteSegment", "RouteSettings", "bucket_width", "chart_of",
    "route_of", "thin",
]
