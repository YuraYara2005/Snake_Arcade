from handelers import KeyboardHandler
from human_snake import HumanSnake
from aisnake import AISnake
from game_map import Map ,Obstacle
from game_controller import DuelGameController ,GameController ,MultiGameController ,OpponentView
from network import LanClient, LanServer, RemoteGame, snapshot
import random
import sys
from isnake import BaseSnake
from gui import TkinterUI




def self_test():
    """Headless regression checks for the game rules and integration boundaries."""
    import unittest

    class Rules(unittest.TestCase):
        def test_movement_turns_and_delayed_growth(self):
            snake = BaseSnake([(3, 2), (2, 2), (1, 2)])
            self.assertFalse(snake.change_direction("LEFT"))
            self.assertTrue(snake.change_direction("UP"))
            self.assertFalse(snake.change_direction("LEFT"))
            snake.move()
            self.assertEqual(snake.get_head(), (3, 1))
            snake.grow()
            snake.move()
            self.assertEqual(len(snake.get_body()), 4)
            snake.move()
            self.assertEqual(len(snake.get_body()), 4)

        def test_tail_vacates_unless_growing(self):
            snake = BaseSnake([(1, 1), (1, 2), (0, 2), (0, 1)], "LEFT")
            self.assertFalse(snake.would_collide_with_self())
            snake.grow()
            self.assertTrue(snake.would_collide_with_self())

        def test_valid_spawning_and_full_board(self):
            world = Map(8, 8, rng=random.Random(4))
            body = [(3, 3), (2, 3), (1, 3)]
            world.generate_obstacles(15, body)
            self.assertEqual(len(set(world.get_obstacles())), 15)
            self.assertFalse(set(body) & set(world.get_obstacles()))
            for _ in range(200):
                self.assertTrue(world.respawn_food(body))
                self.assertNotIn(world.get_food(), body + world.get_obstacles())
            full = Map(1, 1)
            self.assertFalse(full.respawn_food([(0, 0)]))
            self.assertIsNone(full.get_food())

        def test_eating_score_and_win(self):
            world = Map(5, 3)
            snake = BaseSnake([(2, 1), (1, 1), (0, 1)])
            world.food.position = (3, 1)
            game = GameController(snake, world)
            game.start()
            game.step()
            self.assertEqual(game.score, 10)
            self.assertEqual(len(snake.get_body()), 3)
            game.step()
            self.assertEqual(len(snake.get_body()), 4)
            world = Map(2, 1)
            world.food.position = (1, 0)
            # Already queued growth fills the last available cell on this step.
            snake = BaseSnake([(0, 0)])
            snake.grow()
            game = GameController(snake, world)
            game.start()
            game.step()
            self.assertEqual(game.state, "YOU WIN")

        def test_collisions_pause_and_input(self):
            for obstacle in (False, True):
                world = Map(4, 3)
                snake = BaseSnake([(3, 1), (2, 1)])
                if obstacle:
                    snake = BaseSnake([(1, 1), (0, 1)])
                    world.obstacles = [Obstacle((2, 1))]
                game = GameController(snake, world)
                game.start()
                game.toggle_pause()
                before = snake.get_body()
                game.step()
                self.assertEqual(snake.get_body(), before)
                game.start()
                game.step()
                self.assertEqual(game.state, "GAME OVER")
            handler = KeyboardHandler()
            human = HumanSnake([(2, 2), (1, 2)], handler)
            handler.feed_key("w")
            human.update_direction()
            self.assertEqual(human.get_next_position(), (2, 1))
            self.assertIsNone(handler.get_direction())
            snake = BaseSnake([(2, 1), (2, 2), (1, 2), (1, 1), (1, 0)], "LEFT")
            game = GameController(snake, Map(5, 5))
            game.start()
            game.step()
            self.assertEqual(game.state, "GAME OVER")

        def test_ai_routes_around_obstacle(self):
            world = Map(8, 6, rng=random.Random(2))
            world.obstacles = [Obstacle((4, 2))]
            world.food.position = (6, 2)
            game = GameController(AISnake([(3, 2), (2, 2), (1, 2)]), world)
            game.start()
            for _ in range(12):
                game.step()
                if game.score:
                    break
            self.assertEqual(game.score, 10)
            self.assertEqual(game.state, "RUNNING")

        def test_duel_separate_and_custom_keys(self):
            handlers = [KeyboardHandler({"w": "UP", "d": "RIGHT"}),
                        KeyboardHandler({"up": "UP", "left": "LEFT"})]
            snakes = [HumanSnake([(2, 2), (1, 2)], handlers[0]),
                      HumanSnake([(6, 4), (7, 4)], handlers[1], "LEFT")]
            for handler in handlers:
                handler.feed_key("w")
            self.assertIsNone(handlers[1].get_direction())
            handlers[1].feed_key("up")
            game = DuelGameController(snakes, Map(10, 8))
            game.start()
            game.step()
            self.assertEqual([s.get_head() for s in snakes], [(2, 1), (6, 3)])
            custom = KeyboardHandler({"i": "UP"})
            custom.feed_key("w")
            self.assertIsNone(custom.get_direction())
            custom.feed_key("i")
            self.assertEqual(custom.get_direction(), "UP")

        def test_duel_head_on_and_head_swap_draw(self):
            cases = [([(1, 1)], [(3, 1)]), ([(1, 1)], [(2, 1)])]
            for left, right in cases:
                game = DuelGameController([BaseSnake(left), BaseSnake(right, "LEFT")], Map(5, 3))
                game.start()
                game.step()
                self.assertEqual(game.state, "DRAW")

        def test_duel_crash_winner_and_simultaneous_death(self):
            game = DuelGameController([BaseSnake([(4, 1)]), BaseSnake([(2, 3)], "LEFT")], Map(5, 5))
            game.start()
            game.step()
            self.assertEqual(game.winner, 1)
            snakes = [BaseSnake([(4, 1)]), BaseSnake([(0, 3)], "LEFT")]
            game = DuelGameController(snakes, Map(5, 5))
            game.start()
            game.step()
            self.assertEqual(game.state, "DRAW")

        def test_duel_opponent_body_and_vacating_tail(self):
            # P1 enters P2's tail as it leaves: safe, unless P2 is growing.
            for growing in (False, True):
                snakes = [BaseSnake([(2, 1)], "DOWN"),
                          BaseSnake([(3, 2), (2, 2)], "RIGHT")]
                if growing:
                    snakes[1].grow()
                game = DuelGameController(snakes, Map(7, 5))
                game.start()
                game.step()
                self.assertEqual(game.state == "RUNNING", not growing)
                if growing:
                    self.assertEqual(game.winner, 1)

        def test_duel_scoring_growth_and_food_avoids_both(self):
            world = Map(12, 8, rng=random.Random(5))
            snakes = [BaseSnake([(2, 1), (1, 1)]),
                      BaseSnake([(8, 5), (9, 5)], "LEFT")]
            world.food.position = (3, 1)
            game = DuelGameController(snakes, world)
            game.start()
            game.step()
            self.assertEqual(game.scores, [10, 0])
            self.assertNotIn(world.get_food(), snakes[0].get_body()+snakes[1].get_body())
            game.step()
            self.assertEqual(len(snakes[0].get_body()), 3)
            # A shared target is resolved as a draw before either earns points.
            world.food.position = (5, 3)
            game = DuelGameController([BaseSnake([(4, 3)]), BaseSnake([(6, 3)], "LEFT")], world)
            game.start()
            game.step()
            self.assertEqual(game.scores, [0, 0])
            self.assertEqual(game.state, "DRAW")

        def test_duel_ai_accounts_for_human_body(self):
            world = Map(10, 8)
            world.food.position = (7, 2)
            human = BaseSnake([(4, 2), (4, 3), (4, 4)], "UP")
            ai = AISnake([(3, 2), (2, 2)], "RIGHT")
            ai.update_direction(OpponentView(world, human))
            self.assertNotEqual(ai.get_next_position(), (4, 2))

        def test_duel_pause_and_board_fill(self):
            world = Map(2, 2)
            world.food.position = (1, 0)
            snakes = [BaseSnake([(0, 0)]), BaseSnake([(1, 1)], "LEFT")]
            # Both retain their old cells, filling the board simultaneously.
            for snake in snakes:
                snake.grow()
            game = DuelGameController(snakes, world)
            game.start()
            game.toggle_pause()
            before = [s.get_body() for s in snakes]
            game.step()
            self.assertEqual([s.get_body() for s in snakes], before)
            game.start()
            game.step()
            self.assertEqual(game.winner, 0)
            self.assertEqual(game.scores, [10, 0])

        def test_keyboard_handler_lookup(self):
            # Regression: the GUI used a non-existent `handler.keys`, which made
            # every key press raise and left players unable to steer.
            handler = KeyboardHandler({"w": "UP", "d": "RIGHT"})
            self.assertTrue(handler.handles("W"))
            self.assertFalse(handler.handles("up"))
            self.assertFalse(handler.handles(None))
            self.assertEqual(handler.direction_for("d"), "RIGHT")
            self.assertEqual(KeyboardHandler().direction_for("ArrowUp"), "UP")
            handler.feed_key("up")
            self.assertIsNone(handler.get_direction())
            handler.feed_key("w")
            self.assertEqual(handler.get_direction(), "UP")

        def test_multi_last_snake_standing(self):
            # P1 hits the wall; the game goes on; P2 then crashes and P3 wins.
            snakes = [BaseSnake([(7, 1)]), BaseSnake([(2, 1)], "UP"), BaseSnake([(2, 5)])]
            game = MultiGameController(snakes, Map(8, 6))
            game.start()
            game.step()
            self.assertEqual(game.state, "RUNNING")
            self.assertEqual(game.alive, [False, True, True])
            self.assertIn("Player 1", game.message)
            game.step()
            self.assertEqual(game.winner, 2)
            self.assertEqual(game.state, "Player 3 WINS")
            # Everybody dying together is a draw.
            game = MultiGameController([BaseSnake([(4, 1)]), BaseSnake([(0, 3)], "LEFT")], Map(5, 5))
            game.start()
            game.step()
            self.assertEqual(game.state, "DRAW")

        def test_multi_head_on_between_two_of_three(self):
            snakes = [BaseSnake([(1, 1)]), BaseSnake([(3, 1)], "LEFT"), BaseSnake([(1, 4)])]
            game = MultiGameController(snakes, Map(6, 6))
            game.start()
            game.step()
            self.assertEqual(game.alive, [False, False, True])
            self.assertEqual(game.winner, 2)

        def test_multi_eliminate_and_lobby_rules(self):
            alone = MultiGameController([BaseSnake([(0, 0)])], Map(3, 3))
            alone.start()
            self.assertEqual(alone.state, "READY")      # needs a second player
            snakes = [BaseSnake([(1, 1)]), BaseSnake([(1, 3)]), BaseSnake([(5, 5)], "LEFT")]
            game = MultiGameController(snakes, Map(8, 8))
            game.start()
            game.eliminate(1, "Player 2 disconnected.")
            self.assertEqual(game.state, "RUNNING")
            self.assertEqual(game.alive, [True, False, True])
            game.eliminate(2)
            self.assertEqual(game.state, "Player 1 WINS")
            game.eliminate(0)                            # finished game: ignored
            self.assertEqual(game.winner, 0)

        def test_multi_food_growth_and_tail_rule(self):
            world = Map(12, 8, rng=random.Random(3))
            snakes = [BaseSnake([(2, 1), (1, 1)]), BaseSnake([(8, 5), (9, 5)], "LEFT"),
                      BaseSnake([(5, 7), (4, 7)])]
            world.food.position = (3, 1)
            game = MultiGameController(snakes, world)
            game.start()
            game.step()
            self.assertEqual(game.scores, [10, 0, 0])
            everyone = [p for s in snakes for p in s.get_body()]
            self.assertNotIn(world.get_food(), everyone)
            game.step()
            self.assertEqual(len(snakes[0].get_body()), 3)
            for growing in (False, True):
                pair = [BaseSnake([(2, 1)], "DOWN"), BaseSnake([(3, 2), (2, 2)], "RIGHT")]
                if growing:
                    pair[1].grow()
                game = MultiGameController(pair, Map(7, 5))
                game.start()
                game.step()
                self.assertEqual(game.state == "RUNNING", not growing)

        def test_lan_loopback_session(self):
            import socket
            import time

            def wait(condition, timeout=3.0):
                end = time.time() + timeout
                while time.time() < end:
                    if condition():
                        return True
                    time.sleep(0.01)
                return False

            server = LanServer(port=0, max_clients=1, bind="127.0.0.1")
            server.start()
            opened = []
            try:
                first = LanClient()
                opened.append(first)
                first.connect("127.0.0.1", server.port)
                self.assertTrue(wait(lambda: len(server.clients()) == 1))
                self.assertTrue(server.changed.is_set())
                got = []
                self.assertTrue(wait(lambda: got.extend(first.poll()) or
                                     any(m["type"] == "welcome" for m in got)))

                # Turns arrive; malformed directions are ignored by the host.
                remote = server.clients()[0]
                first.connection.send({"type": "dir", "dir": "DIAGONAL"})
                first.send_direction("LEFT")
                seen = []
                self.assertTrue(wait(lambda: seen.append(remote.input.get_direction()) or "LEFT" in seen))
                self.assertNotIn("DIAGONAL", seen)

                # The host's board snapshot rebuilds an identical remote view.
                world = Map(28, 20, rng=random.Random(1))
                world.food.position = (5, 5)
                game = MultiGameController(
                    [HumanSnake([(2, 2)], remote.input), BaseSnake([(9, 9)], "LEFT")], world)
                game.start()
                remote.input.push("DOWN")
                game.step()
                self.assertEqual(game.snakes[0].get_head(), (2, 3))
                game.alive[1] = False
                server.broadcast(snapshot(game))
                got = []
                self.assertTrue(wait(lambda: got.extend(first.poll()) or
                                     any(m["type"] == "state" for m in got)))
                view = RemoteGame()
                view.apply([m for m in got if m["type"] == "state"][-1])
                self.assertEqual(view.map.get_food(), (5, 5))
                self.assertEqual(view.snakes[0].get_body(), [(2, 3)])
                self.assertEqual(view.snakes[1].get_body(), [])     # crashed: not drawn
                self.assertEqual(view.alive, [True, False])
                self.assertEqual(view.state, "RUNNING")

                # A full lobby turns newcomers away politely.
                second = LanClient()
                opened.append(second)
                second.connect("127.0.0.1", server.port)
                got = []
                self.assertTrue(wait(lambda: got.extend(second.poll()) or
                                     any(m["type"] == "full" for m in got)))
                self.assertEqual(len(server.clients()), 1)

                # Strangers who skip the handshake are dropped.
                stranger = socket.create_connection(("127.0.0.1", server.port), timeout=3)
                stranger.sendall(b'{"type":"dir","dir":"UP"}\n')
                self.assertEqual(stranger.recv(10), b"")
                stranger.close()
                self.assertEqual(len(server.clients()), 1)

                # Leaving is noticed.
                server.changed.clear()
                first.close()
                self.assertTrue(wait(lambda: not server.clients()))
                self.assertTrue(server.changed.is_set())
            finally:
                for client in opened:
                    client.close()
                server.stop()

    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Rules))
    return 0 if result.wasSuccessful() else 1


def main():
    if "--self-test" in sys.argv:
        return self_test()
    try:
        import tkinter as tk
    except ImportError:
        print("Tkinter is required. Windows: install Python with Tcl/Tk enabled. "
              "Ubuntu/Debian: sudo apt install python3-tk", file=sys.stderr)
        return 1
    try:
        root = tk.Tk()
    except tk.TclError as error:
        print(f"Cannot open the graphical window: {error}\n"
              "Run on a desktop, or use --self-test for headless checks.", file=sys.stderr)
        return 1
    TkinterUI(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
