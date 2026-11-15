"""Refresh the Cricsheet history and retrain every cricket model, as its own low-priority process.

    python -m cricket.retrain            # weekly refresh (only Cricsheet's recent file) + retrain
    python -m cricket.retrain --full     # download every archive again first

Run by the live worker once a week; can also be run by hand.
"""
import os
import sys
import time


def main():
    try:
        os.nice(10)   # stay out of the web server's way (no-op on Windows)
    except (AttributeError, OSError):
        pass
    from . import history, model
    t = time.time()
    print("[cricket] refreshing history:", history.refresh(full="--full" in sys.argv), flush=True)
    b = model.train()
    print(f"[cricket] retrained in {round(time.time() - t)}s on {b['matches']} matches", flush=True)


if __name__ == "__main__":
    main()
