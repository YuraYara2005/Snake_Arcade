from isnake import BaseSnake
from collections import deque
from typing import Tuple



Position = Tuple[int, int]
DIRECTIONS = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
OPPOSITE = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}



class AISnake(BaseSnake):

    def update_direction(self, world):
        body = self.get_body()
        blocked = set(body if self._pending_growth else body[:-1])
        blocked.update(world.get_obstacles())
        start = self.get_head()
        target = world.get_food()
        queue = deque([(start, None)])
        seen = {start}
        first_step = None
        while queue:
            pos, first = queue.popleft()
            if pos == target:
                first_step = first
                break
            for direction, (dx, dy) in DIRECTIONS.items():
                if pos == start and direction == OPPOSITE[self.direction]:
                    continue
                nxt = (pos[0] + dx, pos[1] + dy)
                if world.is_inside(nxt) and nxt not in blocked and nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, first or direction))
        if first_step:
            self.change_direction(first_step)
            return
        # No path to food: choose the legal neighbor with most reachable space.
        choices = []
        for direction, (dx, dy) in DIRECTIONS.items():
            if direction == OPPOSITE[self.direction]:
                continue
            nxt = (start[0] + dx, start[1] + dy)
            if not world.is_inside(nxt) or nxt in blocked:
                continue
            reachable, frontier = {nxt}, [nxt]
            for cell in frontier:
                for sx, sy in DIRECTIONS.values():
                    other = (cell[0] + sx, cell[1] + sy)
                    if world.is_inside(other) and other not in blocked and other not in reachable:
                        reachable.add(other)
                        frontier.append(other)
            choices.append((len(reachable), direction))
        if choices:
            self.change_direction(max(choices)[1])

