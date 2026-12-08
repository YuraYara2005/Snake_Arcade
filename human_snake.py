from handelers import IInputHandler
from isnake import BaseSnake

class HumanSnake(BaseSnake):
    def __init__(self, body, input_handler: IInputHandler, direction="RIGHT"):
        super().__init__(body, direction)
        self.input_handler = input_handler

    def update_direction(self, world=None):
        direction = self.input_handler.get_direction()
        if direction is not None:
            self.change_direction(direction)

