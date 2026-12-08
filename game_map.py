from abc import ABC, abstractmethod
from dataclasses import dataclass
import random
from typing import Tuple, List
from food import Food


Position = Tuple[int, int]
DIRECTIONS = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
OPPOSITE = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}


@dataclass(frozen=True)
class Obstacle:
    position: Position


class IObstacleGenerator(ABC):
    @abstractmethod
    def generate(self, map_width, map_height, forbidden_positions, count): ...


class ObstacleGenerator(IObstacleGenerator):
    def __init__(self, rng=None):
        self.rng = rng if rng is not None else random.Random()

    def generate(self, map_width, map_height, forbidden_positions, count):
        forbidden = set(forbidden_positions)
        cells = [(x, y) for y in range(map_height) for x in range(map_width)
                 if (x, y) not in forbidden]
        if not 0 <= count <= len(cells):
            raise ValueError("Obstacle count exceeds available cells.")
        return self.rng.sample(cells, count)



class Map:
    def __init__(self, width, height, obstacle_generator=None, rng=None):
        if width < 1 or height < 1:
            raise ValueError("Map dimensions must be positive.")
        self.width, self.height = width, height
        self.rng = rng if rng is not None else random.Random()
        self.food = Food(self.rng)
        self.obstacles: List[Obstacle] = []
        self.obstacle_generator = (obstacle_generator if obstacle_generator is not None
                                   else ObstacleGenerator(self.rng))

    def is_inside(self, pos):
        return 0 <= pos[0] < self.width and 0 <= pos[1] < self.height

    def get_obstacles(self):
        return [obstacle.position for obstacle in self.obstacles]

    def is_obstacle(self, pos):
        return pos in self.get_obstacles()

    def get_food(self):
        return self.food.get_position()

    def is_food(self, pos):
        return self.get_food() is not None and pos == self.get_food()

    def generate_obstacles(self, count, forbidden_positions=()):
        forbidden = set(forbidden_positions)
        if self.get_food() is not None:
            forbidden.add(self.get_food())
        positions = self.obstacle_generator.generate(self.width, self.height, forbidden, count)
        self.obstacles = [Obstacle(pos) for pos in positions]

    def respawn_food(self, forbidden_positions=()):
        forbidden = set(forbidden_positions) | set(self.get_obstacles())
        free = [(x, y) for y in range(self.height) for x in range(self.width)
                if (x, y) not in forbidden]
        if not free:
            self.food.position = None
            return False
        # Bounded rejection sampling plus fallback avoids infinite loops on full boards.
        for _ in range(32):
            if self.food.generate_random_position(self.width, self.height) not in forbidden:
                return True
        self.food.position = self.rng.choice(free)
        return True

    def get_state(self):
        return {"width": self.width, "height": self.height,
                "food_pos": self.get_food(), "obstacles_list": self.get_obstacles()}

