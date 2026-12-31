from agitalkie.controller import State
from agitalkie.icon import draw, save_ico


def test_every_state_has_its_own_icon():
    assert len({draw(st.value, 16).tobytes() for st in State}) == len(State)


def test_shortcut_icon_has_small_and_large_sizes(tmp_path):
    from PIL import Image
    sizes = Image.open(save_ico(tmp_path / "x.ico")).info["sizes"]
    assert {(16, 16), (32, 32), (256, 256)} <= set(sizes)
