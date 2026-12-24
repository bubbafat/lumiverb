"""python -m src.server.api: uvicorn, as a Linux install's unit runs the API
(deploy-api.sh), with uvicorn's own arguments:

    python -m src.server.api src.server.api.main:app --host H --port P --workers 2

uvicorn's own process holds the env file's settings, secrets included, and
starts the workers: it's made not dumpable first (src/shared/secrets_env.py),
so the other processes of its user, a plug-in's among them, can't read its
environment or memory. The one other program it starts and keeps,
multiprocessing's resource tracker, is started here without the secrets.
Each worker makes itself not dumpable as it imports the app and, told so
here, forgets the secrets once its settings are read (main.py), so what it
starts has none.

It keeps no line per request, as a Mac's (lifecycle/cli.py): each named the
visitor's address and what they searched for, in the system's log for months.
nginx keeps its own, without the search words (lifecycle/site_update.py), and
the API logs what goes wrong. `--access-log` turns uvicorn's on again.

A worker that says nothing for 30 s is replaced, not uvicorn's 5: one whose
memory was on the disk (swap) took longer than 5 to read it back, and was
killed in the middle of its requests (502s on the demo, Dec 24). One that
ended is replaced at once either way. A Mac's is the same (lifecycle/cli.py).
Nothing else differs from running uvicorn itself.
"""

from src.shared import secrets_env

secrets_env.not_dumpable()

if __name__ == "__main__":
    import os
    import sys
    from multiprocessing import resource_tracker

    from uvicorn.main import main

    os.environ[secrets_env.API_FORGETS] = "1"
    secrets_env.started_without_secrets(resource_tracker.ensure_running)
    if not {"--access-log", "--no-access-log"} & set(sys.argv):
        sys.argv.append("--no-access-log")
    if not any(arg.startswith("--timeout-worker-healthcheck") for arg in sys.argv):
        sys.argv += ["--timeout-worker-healthcheck", "30"]
    main(prog_name="uvicorn")
