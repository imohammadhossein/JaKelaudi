"""Answers the light helper model really gave, or could give."""
import os
import tempfile

os.environ.setdefault("JAK_DATA", tempfile.mkdtemp())
os.environ.setdefault("JAK_WORKSPACES", tempfile.mkdtemp())
from server.helper import read_choice  # noqa: E402

KNOWN = dict.fromkeys(("haiku", "sonnet", "opus", "fable"))


def test_read_choice():
    for said, model, why in (
        ("ordinary feature in a few files | sonnet", "sonnet", "ordinary feature in a few files"),
        ("That needs the strong model, not fable.\n\nReason: large migration | **Opus**", "opus", "large migration"),
        ("Question about the code, read-only: haiku", "haiku", "Question about the code, read-only"),
        ("It is hard.\n\nopus", "opus", ""),
        ("Trivial new file: haiku is enough.", "haiku", "Trivial new file: haiku is enough."),
        ("unclear bug | opus (strong)", "opus", "unclear bug"),
    ):
        assert read_choice(said, KNOWN) == {"model": model, "why": why}
    for said in ("", "I would say the big one", "Either sonnet or opus would do."):
        assert read_choice(said, KNOWN) is None
