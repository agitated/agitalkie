"""The mic-side script is built from TE's original + fx-mic-claude's patch + AGI Talkie's own patch."""
# ruff: noqa: E402
import pathlib
import sys

import pytest

MIC = pathlib.Path(__file__).resolve().parents[1] / "mic"
sys.path[:0] = [str(MIC), str(MIC / "vendor")]

from build_fxmic_script import patch  # noqa: E402
from agitalkie_patches import apply_all  # noqa: E402

import agitalkie_patches  # noqa: E402

# TE's script isn't in the repo (it's theirs). mictool.py build reads it off your mic into mic/build/.
ORIGINAL = MIC / "build" / "te_main_original.py"
BUILT = MIC / "build" / "fxmic.py"

# Just enough of the callback's shape for the patch to apply to.
SNIPPET = (
    "def python_callback(message):\n"
    "    global handle_down, handle_count, marker_release, canceled_this_squeeze\n"
    "    if mess_type == 1:\n"
    + agitalkie_patches.OLD_WHITE
    + "        if mess_val == 2:\n"
    "            pass\n"
)


def test_white_button_patch_on_a_snippet():
    out = agitalkie_patches.white_button_undo(SNIPPET)
    compile(out, "snippet.py", "exec")
    assert "spl.trigger(-1, CANCEL_SLOT, True)" in out and "sam_primed" not in out


def test_white_button_patch_refuses_an_unknown_script():
    with pytest.raises(SystemExit):
        agitalkie_patches.white_button_undo("def python_callback(message):\n    pass\n")


@pytest.mark.skipif(not ORIGINAL.exists(), reason="no copy of the mic's original script (run mictool.py build)")
def test_built_script_matches_your_build_and_compiles():
    built = apply_all(patch(ORIGINAL.read_text(encoding="utf-8")))
    compile(built, "fxmic.py", "exec")
    if BUILT.exists():
        assert built == BUILT.read_text(encoding="utf-8").replace("\r\n", "\n")
    shake = built[built.index("def shake_update"):built.index("def handle_update")]
    assert "if not handle_down" in shake  # shakes only count while squeezed (fx-mic-claude's behaviour)
    callback = built[built.index("def python_callback"):]
    white = callback[callback.index("if mess_val == 1:"):callback.index("if mess_val == 2:")]
    assert "spl.trigger(-1, CANCEL_SLOT, True)" in white and "sam_primed" not in white
