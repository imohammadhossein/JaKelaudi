"""Paths for the tests that load the app's own modules. They are set here, before any test file is read, so the order of
the files doesn't matter and nothing is written to the real data folder."""
import os
import tempfile

for name in ("JAK_DATA", "JAK_WORKSPACES", "JAK_FILES"):
    os.environ[name] = tempfile.mkdtemp(prefix="jak-test-")
