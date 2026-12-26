import signal

from orbital.app import run_macro


def main():
    # Let PyCharm Stop use the same cleanup path as Ctrl+C.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        run_macro()
    except KeyboardInterrupt:
        print("\nMacro stopped.", flush=True)
    except Exception as exc:
        print(f"\nError: {type(exc).__name__}: {exc}", flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
