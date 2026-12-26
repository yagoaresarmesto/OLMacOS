"""Launch from PyCharm or Terminal. --check is strictly observational."""

import argparse
import logging
import signal
import sys

from orbital import __version__


def main():
    parser = argparse.ArgumentParser(description="OLMacOS for Orbital Lift")
    parser.add_argument("--version", action="version", version=f"OLMacOS {__version__}")
    parser.add_argument("--check", action="store_true", help="Inspect MuMu without sending input or saving data.")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        if args.check:
            from orbital.startup import check

            logging.basicConfig(level=logging.INFO, format="%(message)s")
            if not check():
                return 1
            print("Diagnostic passed.")
        else:
            from orbital.app import run_macro

            run_macro()
    except KeyboardInterrupt:
        print("\nMacro stopped.", flush=True)
    except Exception as exc:
        print(f"\nError: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
