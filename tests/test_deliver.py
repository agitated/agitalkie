from types import SimpleNamespace

from agitalkie.deliver import ClaudeComposer


def control(kind, name):
    return SimpleNamespace(ControlTypeName=kind, Name=name)


def test_finds_the_box_in_sessions_and_on_project_pages():
    c = ClaudeComposer()
    assert c._is_box(control("EditControl", "Prompt"))
    assert c._is_box(control("EditControl", "Write your prompt to Claude"))


def test_other_text_boxes_are_left_alone():
    c = ClaudeComposer()
    assert not c._is_box(control("EditControl", "Search threads"))  # sits on the project page too
    assert not c._is_box(control("ButtonControl", "Prompt"))


def test_a_configured_name_still_works():
    c = ClaudeComposer(box_name="Nachricht", send_name="Senden")
    assert c._is_box(control("EditControl", "Nachricht"))
    assert c._is_send(control("ButtonControl", "Senden"))
