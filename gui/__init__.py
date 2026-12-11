"""Desktop interface for the DBL Dragon Ball Legends bot.

The GUI intentionally lives beside, rather than inside, the legacy command
loop.  This keeps the DBL protocol implementation usable by both frontends.
"""

__all__ = ['app', 'controller', 'main_window', 'session_worker']
