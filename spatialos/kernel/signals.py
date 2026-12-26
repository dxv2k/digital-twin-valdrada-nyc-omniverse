"""Signals (spec 5.2). One bit each in a 32-bit bitmap: signal number n is bit n, mask `1 << n`.

A signal carries no data. It is delivered only on the return of the actor's next call, as the second
element of `(result, pending_signals)`, and is cleared from the bitmap once returned.
"""
SIG_HOLD = 1
SIG_RESUME = 2
SIG_LAND = 3
SIG_END = 4
SIG_CONFORM = 5
SIG_REVOKE = 6
SIG_ALARM = 7
SIG_CHILD = 8
SIG_WEATHER = 9   # a weather notice closes space in a claim of the actor (DESIGN K17)
SIG_SLOT = 10     # the charging bay the actor queued for is its own now

NSIG = 10
ALL_SIGNALS = (SIG_HOLD, SIG_RESUME, SIG_LAND, SIG_END, SIG_CONFORM, SIG_REVOKE, SIG_ALARM, SIG_CHILD,
               SIG_WEATHER, SIG_SLOT)
SIGNAL_NAMES = {
    SIG_HOLD: "SIG_HOLD", SIG_RESUME: "SIG_RESUME", SIG_LAND: "SIG_LAND", SIG_END: "SIG_END",
    SIG_CONFORM: "SIG_CONFORM", SIG_REVOKE: "SIG_REVOKE", SIG_ALARM: "SIG_ALARM", SIG_CHILD: "SIG_CHILD",
    SIG_WEATHER: "SIG_WEATHER", SIG_SLOT: "SIG_SLOT",
}


def sigmask(sig: int) -> int:
    return 1 << sig


def signals_in(bitmap: int) -> list[int]:
    """Signal numbers set in a bitmap, ascending."""
    return [s for s in ALL_SIGNALS if bitmap & (1 << s)]
