from abc import ABC, abstractmethod
from typing import Iterable,Tuple




Position = Tuple[int, int]
DIRECTIONS = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
OPPOSITE = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}





class ISnake(ABC):

    @abstractmethod
    def move(self): ...

    @abstractmethod
    def change_direction(self, direction): ...

    @abstractmethod
    def get_head(self): ...

    @abstractmethod
    def get_body(self): ...

    @abstractmethod
    def get_next_position(self): ...

    @abstractmethod
    def grow(self): ...

    @abstractmethod
    def update_direction(self, world): ...

    @abstractmethod
    def would_collide_with_self(self): ...


class BaseSnake(ISnake):
    """Shared movement, delayed growth, and self-collision behavior."""

    def __init__(self, body: Iterable[Position], direction="RIGHT"):
        self._body = list(body)
        if not self._body or len(set(self._body)) != len(self._body):
            raise ValueError("Snake body must contain distinct cells.")
        if direction not in DIRECTIONS:
            raise ValueError("Invalid direction.")
        self.direction = direction
        self._pending_growth = 0
        self._turned = False

    def get_head(self):
        return self._body[0]

    def get_body(self):
        return list(self._body)

    def change_direction(self, direction):
        # One accepted turn per simulation tick prevents rapid key reversals.
        if direction not in DIRECTIONS or self._turned:
            return False
        if len(self._body) > 1 and direction == OPPOSITE[self.direction]:
            return False
        if direction == self.direction:
            return False
        self.direction = direction
        self._turned = True
        return True

    @property
    def is_growing(self):
        """True while queued growth keeps the tail cell occupied."""
        return self._pending_growth > 0

    def get_next_position(self):
        x, y = self.get_head()
        dx, dy = DIRECTIONS[self.direction]
        return x + dx, y + dy

    def grow(self):
        self._pending_growth += 1

    def would_collide_with_self(self):
        # The tail cell is available only when it will leave this tick.
        occupied = self._body if self._pending_growth else self._body[:-1]
        return self.get_next_position() in occupied

    def has_self_collision(self):
        return self.get_head() in self._body[1:]

    def move(self):
        self._body.insert(0, self.get_next_position())
        if self._pending_growth:
            self._pending_growth -= 1
        else:
            self._body.pop()
        self._turned = False

    def update_direction(self, world=None):
        pass
