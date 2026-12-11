import subprocess
import sys
import unittest

from game import new_game, render, step


def walk(state, commands):
    for command in commands:
        state = step(state, command)
    return state


class OperatorAcceptanceTests(unittest.TestCase):
    def test_new_game_and_invalid_moves(self):
        state = new_game()
        self.assertEqual((state.position, state.moves, state.collected, state.status), ((0, 0), 0, 0, "playing"))
        self.assertEqual(render(state).splitlines()[:4], ["@..#", ".#P.", ".P.E", "...."])
        for command in ("w", "a", "oops", ""):
            self.assertEqual(step(state, command), state)
        moved = step(state, " D ")
        self.assertEqual(moved.position, (0, 1))
        self.assertEqual(moved.moves, 1)
        self.assertEqual(step(moved, "s"), moved)
        self.assertEqual(state.moves, 0)

    def test_pickups_count_once_and_win_requires_both(self):
        state = walk(new_game(), "ssd")
        self.assertEqual(state.collected, 1)
        self.assertEqual(render(state).splitlines()[2], ".@.E")
        self.assertEqual(walk(state, "ad").collected, 1)
        early = walk(new_game(), "sssdddw")
        self.assertEqual((early.position, early.status), ((2, 3), "playing"))
        won = walk(state, "dwsd")
        self.assertEqual((won.position, won.collected, won.moves, won.status), ((2, 3), 2, 7, "won"))
        self.assertEqual(step(won, "q"), won)

    def test_move_limit_and_quit(self):
        lost = walk(new_game(), "dadadada")
        self.assertEqual((lost.moves, lost.status), (8, "lost"))
        self.assertEqual(step(lost, "s"), lost)
        quit_game = step(new_game(), "Q")
        self.assertEqual((quit_game.moves, quit_game.status), (0, "quit"))

    def test_cli_wins_loses_and_exits_cleanly_on_eof(self):
        for commands, expected in [
            ("s\ns\nd\nd\nw\ns\nd\n", "Delivered!"),
            ("d\na\nd\na\nd\na\nd\na\n", "Out of moves."),
            ("q\n", "Goodbye."),
            ("", "Goodbye."),
        ]:
            with self.subTest(expected=expected, commands=commands):
                result = subprocess.run([sys.executable, "play.py"], input=commands, text=True,
                                        capture_output=True, timeout=3)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)
