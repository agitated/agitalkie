"""AGI Talkie's own changes, applied on top of fx-mic-claude's patch (mic/vendor/build_fxmic_script.py, kept unchanged).

white_button_undo: the white button used to step through the sample slots. fx-mic-claude's patch pins
the slot (slots 2-4 hold markers), which leaves the button doing nothing. AGI Talkie makes it play the
cancel marker, which the listener reads as "undo" (or "discard" while recording).

Shakes stay as fx-mic-claude has them: noticed only while the lever is squeezed. Noticing them with
the lever up was tried and dropped (2026-12-17): setting the mic down shook it and undid text.
"""
from __future__ import annotations

OLD_WHITE = """        if mess_val == 1:
            if ui.sw(4) == 0:
                sam_primed = 10
"""

NEW_WHITE = """        if mess_val == 1:
            # AGI Talkie: the white button plays the cancel marker (undo); it no longer steps through slots
            if marker_release < 0:
                spl.trigger(-1, CANCEL_SLOT, True)
                marker_release = CANCEL_SLOT
"""


def white_button_undo(src: str) -> str:
    if src.count(OLD_WHITE) != 1:
        raise SystemExit("agitalkie_patches: the white button's handler isn't the version this patch was written "
                         "for; review mic/agitalkie_patches.py by hand.")
    head = src[: src.index(OLD_WHITE)]
    if "def python_callback" not in head or "global handle_down, handle_count, marker_release" not in head:
        raise SystemExit("agitalkie_patches: python_callback doesn't declare marker_release global; review the patch.")
    return src.replace(OLD_WHITE, NEW_WHITE)


def apply_all(src: str) -> str:
    return white_button_undo(src)
