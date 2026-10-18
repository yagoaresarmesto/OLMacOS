import time
from datetime import datetime

import pyautogui
from mss import MSS

from config import (
    CONF_HP,
    ENABLE_ENEMY_HP_LOGGING,
    PAUSE_KEY,
    PERFORMANCE_LOG_INTERVAL,
    POST_RETRY_DELAY,
    RETRY_DELAY,
    RETRY_KEY,
    SEARCH_INTERVAL,
    START_DELAY,
)
from detector import get_capture_region, get_match_score, load_template


def run_macro():
    pyautogui.FAILSAFE = False
    template = load_template()

    if ENABLE_ENEMY_HP_LOGGING:
        from enemy_reader import (
            capture_enemy_percentage,
            configure_ocr,
            read_enemy_percentage,
        )
        from results import ResultsLogger

        configure_ocr()
        logger = ResultsLogger()

    print(
        f"Starting in {START_DELAY} seconds. Get MuMu ready.",
        flush=True,
    )
    time.sleep(START_DELAY)

    with MSS() as sct:
        region = get_capture_region(sct)
        start_time = time.monotonic()
        next_performance_log = start_time + 30

        samples = 0
        total_duration = 0.0
        max_duration = 0.0
        armed = True

        print(
            "Macro running. "
            f"Enemy HP logging: "
            f"{'enabled' if ENABLE_ENEMY_HP_LOGGING else 'disabled'}.",
            flush=True,
        )

        while True:
            search_start = time.perf_counter()
            score = get_match_score(sct, region, template)
            duration = time.perf_counter() - search_start

            detected = score >= CONF_HP

            if detected and armed:
                pyautogui.press(PAUSE_KEY)
                retry_at = time.monotonic() + RETRY_DELAY
                detected_at = datetime.now()
                armed = False

                if ENABLE_ENEMY_HP_LOGGING:
                    enemy_image = capture_enemy_percentage(sct)

                remaining = retry_at - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)

                pyautogui.press(RETRY_KEY)
                resume_at = time.monotonic() + POST_RETRY_DELAY

                if ENABLE_ENEMY_HP_LOGGING:
                    try:
                        percentage = read_enemy_percentage(enemy_image)
                    except RuntimeError as exc:
                        percentage = None
                        print(f"OCR failed: {exc}", flush=True)
                    finally:
                        del enemy_image

                    attempt = logger.append(detected_at, percentage)

                    hp_text = (
                        f"{percentage}%"
                        if percentage is not None
                        else "unreadable"
                    )

                    print(
                        f"Attempt {attempt}: "
                        f"enemy HP remaining = {hp_text}",
                        flush=True,
                    )

                else:
                    print(
                        f"[{time.monotonic() - start_time:.1f}s] "
                        f"0% HP detected "
                        f"(match score: {score:.4f}).",
                        flush=True,
                    )

                remaining = resume_at - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)

            elif not detected:
                armed = True

            samples += 1
            total_duration += duration
            max_duration = max(max_duration, duration)

            now = time.monotonic()

            if (
                PERFORMANCE_LOG_INTERVAL > 0
                and now >= next_performance_log
            ):
                print(
                    f"[{(now - start_time) / 60:.1f} min] "
                    f"Search time: "
                    f"average={total_duration / samples * 1000:.1f} ms | "
                    f"max={max_duration * 1000:.1f} ms",
                    flush=True,
                )

                samples = 0
                total_duration = 0.0
                max_duration = 0.0
                next_performance_log = now + PERFORMANCE_LOG_INTERVAL

            time.sleep(SEARCH_INTERVAL)