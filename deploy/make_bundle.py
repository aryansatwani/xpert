"""Pack the app into fpledge.zip for upload to the server (leaves out the cache and any local accounts).

    python deploy/make_bundle.py
"""
import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# uefa/ holds UEFA login cookies: never shipped automatically. track/ is local history.
SKIP_DIRS = {"cache", "userdata", "__pycache__", ".git", ".venv", "uefa", "track"}
SKIP_FILES = {"fpledge.zip", "users.json", "activity.json", "secret.key"}

out = os.path.join(ROOT, "fpledge.zip")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f in SKIP_FILES or f.endswith(".pyc"):
                continue
            path = os.path.join(base, f)
            arc = os.path.relpath(path, ROOT).replace(os.sep, "/")  # forward slashes for Linux
            if f.endswith(".sh"):  # make sure shell scripts have Unix line endings
                with open(path, "rb") as fh:
                    z.writestr(arc, fh.read().replace(b"\r\n", b"\n"))
            else:
                z.write(path, arc)
print("Created", out)
