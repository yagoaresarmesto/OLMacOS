import pyautogui

from macro import run_macro


def main():
    try:
        run_macro()
    except KeyboardInterrupt:
        print("\nMacro stopped.", flush=True)
    except pyautogui.FailSafeException:
        print(
            "\nStopped by FAILSAFE: mouse in a screen corner.",
            flush=True,
        )
    except Exception as exc:
        print(
            f"\nError: {type(exc).__name__}: {exc}",
            flush=True,
        )
        raise SystemExit(1)


if __name__ == "__main__":
    main()