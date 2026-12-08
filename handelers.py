"""Input-handler interfaces and keyboard controls for the Snake game.

The module spelling ``handelers`` is kept to match the existing imports.
"""

from abc import ABC, abstractmethod


class IInputHandler(ABC):
    """Common interface implemented by keyboard and hand input handlers."""

    @abstractmethod
    def get_direction(self):
        """Return one pending direction: UP, DOWN, LEFT, RIGHT, or None."""
        raise NotImplementedError


class KeyboardHandler(IInputHandler):
    """Stores the most recent direction requested by a keyboard key."""

    DEFAULT_KEYS = {
        "w": "UP",
        "s": "DOWN",
        "a": "LEFT",
        "d": "RIGHT",
        "up": "UP",
        "down": "DOWN",
        "left": "LEFT",
        "right": "RIGHT",
    }

    def __init__(self, key_map=None):
        # A supplied mapping replaces the defaults, allowing separate
        # key layouts for different players.
        self.key_map = dict(key_map) if key_map is not None else dict(self.DEFAULT_KEYS)
        self._direction = None

    def direction_for(self, key):
        """Return the direction a key name maps to in this layout, or None."""
        if key is None:
            return None

        normalized = str(key).strip().lower()
        direction = self.key_map.get(normalized)

        if direction is None:
            # Accept Tkinter-style names such as 'ArrowUp' too.
            direction = self.key_map.get(normalized.replace("arrow", ""))

        return direction if direction in ("UP", "DOWN", "LEFT", "RIGHT") else None

    def handles(self, key):
        """True if this handler's layout uses the given key."""
        return self.direction_for(key) is not None

    def feed_key(self, key):
        """Pass a key name such as 'w', 'Up', or 'left' to this handler."""
        direction = self.direction_for(key)
        if direction is not None:
            self._direction = direction

    def get_direction(self):
        """Return the pending direction once, then clear it."""
        direction = self._direction
        self._direction = None
        return direction
