import random
from typing import Optional, Tuple



Position = Tuple[int, int]
DIRECTIONS = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
OPPOSITE = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}




class Food:

    def __init__(self, rng=None):
        self.position: Optional[Position] = None
        self._rng = rng if rng is not None else random.Random()

    def get_position(self):
        return self.position

    def generate_random_position(self, map_width, map_height):
        self.position = (self._rng.randrange(map_width), self._rng.randrange(map_height))
        return self.position
