from agitalkie.controller import State
from agitalkie.popup import MARGIN, MESSAGES, corner


def test_every_busy_state_has_a_message_and_idle_hides():
    assert set(MESSAGES) == {s.value for s in State} - {"idle"}


def test_corner_stays_inside_the_work_area():
    assert corner((0, 0, 1920, 1040), 300, 50) == (1920 - 300 - MARGIN, 1040 - 50 - MARGIN)
    assert corner((-1280, 0, 0, 984), 300, 50) == (-300 - MARGIN, 984 - 50 - MARGIN)  # a screen on the left
