"""Prevent overlapping executions of the same plan item across chief sessions."""

import os
from contextlib import ExitStack, contextmanager

from .common import Blocked


@contextmanager
def reserve(plan, items):
    """OS locks release on process exit, including after an interrupted background command."""
    with ExitStack() as stack:
        if plan:
            for number in sorted(items):
                path = plan.parent / f".team-{number}.lock"
                if path.is_symlink():
                    raise Blocked("Use the original plan directory without linked lock files")
                handle = stack.enter_context(path.open("a+b"))
                handle.seek(0)
                try:
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as error:
                    label = f"item {number}" if number else "single ticket"
                    raise Blocked(f"Cannot reserve {label} for {plan.parent.name}. "
                                  "Check existing teams with briefing before retrying") from error
        yield
