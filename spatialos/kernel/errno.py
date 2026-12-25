"""Kernel error codes (spec 5.1). A call returns the negative value, e.g. `-EBUSY`. Values follow Linux."""
EPERM = 1      # not allowed: outside geofence, signalling a non-descendant
ENOENT = 2     # unknown name
EBADF = 9      # unknown claim descriptor
ECHILD = 10    # no child to collect
EAGAIN = 11    # a table is full
EBUSY = 16     # space conflict
EINVAL = 22    # malformed argument, volume outside the world, time in the past or beyond the horizon
ENOSYS = 38    # not implemented

NAMES = {
    EPERM: "EPERM", ENOENT: "ENOENT", EBADF: "EBADF", ECHILD: "ECHILD",
    EAGAIN: "EAGAIN", EBUSY: "EBUSY", EINVAL: "EINVAL", ENOSYS: "ENOSYS",
}


def errname(result) -> str:
    """`-16` -> `"EBUSY"`; anything that is not a known negative code -> `"OK"`."""
    if isinstance(result, int) and result < 0:
        return NAMES.get(-result, f"E{-result}")
    return "OK"


def is_error(result) -> bool:
    """True for a negative int result, and for check()'s `(-EBUSY, conflicts)` tuple."""
    if isinstance(result, tuple):
        return bool(result) and isinstance(result[0], int) and result[0] < 0
    return isinstance(result, int) and not isinstance(result, bool) and result < 0
