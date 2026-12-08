from game_map import Map
from isnake import ISnake


class GameController:


    def __init__(self, snake: ISnake, world: Map):
        self.snake, self.map = snake, world
        self.score = 0
        self.state = "READY"
        self.message = "Press Start or an arrow key"

    def start(self):
        if self.state in ("READY", "PAUSED"):
            self.state, self.message = "RUNNING", ""

    def toggle_pause(self):
        if self.state == "RUNNING":
            self.state, self.message = "PAUSED", "Press Space to resume"
        elif self.state in ("READY", "PAUSED"):
            self.start()

    def step(self):
        if self.state != "RUNNING":
            return
        self.snake.update_direction(self.map)
        next_pos = self.snake.get_next_position()
        if not self.map.is_inside(next_pos):
            self.state, self.message = "GAME OVER", "You hit a wall. Press R to restart."
            return
        if self.map.is_obstacle(next_pos):
            self.state, self.message = "GAME OVER", "You hit an obstacle. Press R to restart."
            return
        if self.snake.would_collide_with_self():
            self.state, self.message = "GAME OVER", "You hit your body. Press R to restart."
            return
        self.snake.move()
        if self.map.is_food(self.snake.get_head()):
            # Per the brief, eating queues growth for the NEXT movement.
            self.snake.grow()
            self.score += 10
            if not self.map.respawn_food(self.snake.get_body()):
                self.state, self.message = "YOU WIN", "All available cells filled! Press R."


class OpponentView:
    """Read-only AI map view including the opponent's occupied cells."""

    def __init__(self, world, opponent):
        self.world, self.opponent = world, opponent

    def is_inside(self, pos):
        return self.world.is_inside(pos)

    def get_food(self):
        return self.world.get_food()

    def get_obstacles(self):
        # Conservatively keep the opponent's tail blocked while planning.
        return self.world.get_obstacles() + self.opponent.get_body()


class DuelGameController:
    """Resolve both intended moves before mutating either snake (fair turns)."""

    def __init__(self, snakes, world, names=("Player 1", "Player 2")):
        if len(snakes) != 2:
            raise ValueError("A duel requires exactly two snakes.")
        self.snakes, self.map = list(snakes), world
        self.names = tuple(names)
        self.scores = [0, 0]
        self.state = "READY"
        self.message = "Press Start or a movement key. Last snake standing wins."
        self.winner = None

    def start(self):
        if self.state in ("READY", "PAUSED"):
            self.state, self.message = "RUNNING", ""

    def toggle_pause(self):
        if self.state == "RUNNING":
            self.state, self.message = "PAUSED", "Press Space to resume"
        elif self.state in ("READY", "PAUSED"):
            self.start()

    def finish(self, winner, reason):
        self.winner = winner
        self.state = "DRAW" if winner is None else f"{self.names[winner]} WINS"
        self.message = reason + " Press R to restart."

    def step(self):
        if self.state != "RUNNING":
            return
        for i, snake in enumerate(self.snakes):
            snake.update_direction(OpponentView(self.map, self.snakes[1-i]))
        heads = [s.get_head() for s in self.snakes]
        destinations = [s.get_next_position() for s in self.snakes]
        # Bodies after movement, without their new heads. A tail about to leave
        # is legal to enter; queued growth keeps that tail occupied instead.
        occupied = [s.get_body() if s._pending_growth else s.get_body()[:-1]
                    for s in self.snakes]
        dead = [False, False]
        reasons = []
        for i, pos in enumerate(destinations):
            if not self.map.is_inside(pos) or self.map.is_obstacle(pos):
                dead[i] = True
                reasons.append(f"{self.names[i]} hit a wall or obstacle.")
            elif pos in occupied[i] or pos in occupied[1-i]:
                dead[i] = True
                reasons.append(f"{self.names[i]} hit a snake body.")
        if destinations[0] == destinations[1] or destinations == heads[::-1]:
            dead = [True, True]
            reasons = ["Head-on collision: both snakes crashed."]
        if any(dead):
            self.finish(None if all(dead) else (1 if dead[0] else 0), " ".join(reasons))
            return
        # Both moves are safe. Only now commit them.
        for snake in self.snakes:
            snake.move()
        for i, snake in enumerate(self.snakes):
            if self.map.is_food(snake.get_head()):
                snake.grow()
                self.scores[i] += 10
                bodies = [pos for s in self.snakes for pos in s.get_body()]
                if not self.map.respawn_food(bodies):
                    winner = None if self.scores[0] == self.scores[1] else (
                        0 if self.scores[0] > self.scores[1] else 1)
                    self.finish(winner, "Board filled; highest score wins.")
                break



class MultiView:
    """Read-only map view for AI planning that blocks every other live snake."""

    def __init__(self, world, others):
        self.world, self.others = world, list(others)

    def is_inside(self, pos):
        return self.world.is_inside(pos)

    def get_food(self):
        return self.world.get_food()

    def get_obstacles(self):
        blocked = self.world.get_obstacles()
        for other in self.others:
            blocked = blocked + other.get_body()
        return blocked


class MultiGameController:
    """Last-snake-standing game for two or more snakes (used for LAN play).

    All intended moves are resolved before any snake moves, so turn order never
    favours a player.  A snake that crashes is removed from the board and the
    round continues until at most one snake is left.
    """

    def __init__(self, snakes, world, names=None):
        if len(snakes) < 1:
            raise ValueError("At least one snake is required.")
        self.snakes, self.map = list(snakes), world
        count = len(self.snakes)
        self.names = tuple(names) if names else tuple(f"Player {i + 1}" for i in range(count))
        if len(self.names) != count:
            raise ValueError("One name per snake is required.")
        self.scores = [0] * count
        self.alive = [True] * count
        self.state = "READY"
        self.message = "Waiting for players..."
        self.winner = None

    def start(self):
        if self.state not in ("READY", "PAUSED"):
            return
        if len(self.snakes) < 2:
            self.message = "Waiting for another player to join..."
            return
        self.state, self.message = "RUNNING", ""

    def toggle_pause(self):
        if self.state == "RUNNING":
            self.state, self.message = "PAUSED", "Press Space to resume"
        elif self.state in ("READY", "PAUSED"):
            self.start()

    def finish(self, winner, reason):
        self.winner = winner
        self.state = "DRAW" if winner is None else f"{self.names[winner]} WINS"
        self.message = reason + " Press R to restart."

    def living(self):
        return [i for i, ok in enumerate(self.alive) if ok]

    def eliminate(self, index, reason=None):
        """Remove a snake mid-round (for example when its player disconnects)."""
        if not self.alive[index] or self.state not in ("RUNNING", "PAUSED"):
            return
        self.alive[index] = False
        reason = reason or f"{self.names[index]} left the game."
        survivors = self.living()
        if len(survivors) <= 1:
            self.finish(survivors[0] if survivors else None, reason)
        else:
            self.message = reason

    def step(self):
        if self.state != "RUNNING":
            return
        live = self.living()
        for i in live:
            others = [self.snakes[j] for j in live if j != i]
            self.snakes[i].update_direction(MultiView(self.map, others))
        heads = {i: self.snakes[i].get_head() for i in live}
        dest = {i: self.snakes[i].get_next_position() for i in live}
        # Cells that stay occupied after this tick: every body except a tail
        # that is about to leave (queued growth keeps the tail in place).
        occupied = set()
        for i in live:
            body = self.snakes[i].get_body()
            occupied.update(body if self.snakes[i].is_growing else body[:-1])
        dead = {}
        for i in live:
            if not self.map.is_inside(dest[i]) or self.map.is_obstacle(dest[i]):
                dead[i] = f"{self.names[i]} hit a wall or obstacle."
            elif dest[i] in occupied:
                dead[i] = f"{self.names[i]} hit a snake body."
        for a in live:
            for b in live:
                if a < b and (dest[a] == dest[b] or (dest[a] == heads[b] and dest[b] == heads[a])):
                    dead[a] = dead[b] = "Head-on collision."
        if dead:
            for i in dead:
                self.alive[i] = False
            reasons = " ".join(dict.fromkeys(dead.values()))
            survivors = self.living()
            if len(survivors) <= 1:
                self.finish(survivors[0] if survivors else None, reasons)
                return
            self.message = reasons
        movers = self.living()
        for i in movers:
            self.snakes[i].move()
        for i in movers:
            if self.map.is_food(self.snakes[i].get_head()):
                self.snakes[i].grow()
                self.scores[i] += 10
                bodies = [pos for j in movers for pos in self.snakes[j].get_body()]
                if not self.map.respawn_food(bodies):
                    best = max(self.scores[j] for j in movers)
                    leaders = [j for j in movers if self.scores[j] == best]
                    self.finish(leaders[0] if len(leaders) == 1 else None,
                                "Board filled; highest score wins.")
                break
