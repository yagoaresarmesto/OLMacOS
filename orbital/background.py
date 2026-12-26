"""MuMu-specific capture and input. This adapter never sends desktop events."""

import json
import re
import subprocess

from config import GAME_PACKAGE, MUMU_CLI, MUMU_DEVICE_INDEX
from orbital import macos
from orbital.battle import Action
from orbital.vision.calibration import HEIGHT, LEFT, TOP, WIDTH, CalibrationPending, Rect

# Android touch targets in the 1920 x 1080 game, independent of Mac window chrome.
BUTTONS = {Action.PAUSE: (960, 145), Action.RETRY: (1298, 870)}
FOCUS = "dumpsys window | grep -m1 mCurrentFocus"
DISPLAY = "dumpsys input | grep -m1 'Viewport INTERNAL: displayId=0,'"


class BackgroundDevice:
    """Bind the window, Android coordinates and commands to one running instance."""

    def __init__(self, index=MUMU_DEVICE_INDEX):
        if type(index) is not int or index < 0:
            raise ValueError("MUMU_DEVICE_INDEX must be a single non-negative integer")
        if not re.fullmatch(r"[a-zA-Z0-9_.]+", GAME_PACKAGE):
            raise ValueError("Invalid GAME_PACKAGE")
        self.index = index
        self.pid = self.title = None
        self.window = None
        self.display = None

    def _invoke(self, operation, *args):
        try:
            output = subprocess.run(
                [str(MUMU_CLI), operation, str(self.index), *args],
                capture_output=True, check=True, timeout=3,
            )
            response = json.loads(output.stdout)
        except FileNotFoundError as exc:
            raise CalibrationPending(f"MuMu CLI not found: {MUMU_CLI}") from exc
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise CalibrationPending(f"MuMu {operation} unavailable: {exc}") from exc
        data = response.get("return") if isinstance(response, dict) else None
        if not isinstance(data, dict) or response.get("errcode") != 0:
            raise CalibrationPending(f"Waiting for MuMu device {self.index}")
        if data.get("index") != self.index or data.get("state") != "running":
            raise CalibrationPending(f"Waiting for MuMu device {self.index} to run")
        return data

    def _android(self, command):
        data = self._invoke("control", "--action", "run_cmd", "--cmd", command)
        callback = data.get("callback") or {}
        if data.get("pid") != self.pid or not isinstance(callback, dict) or callback.get("errcode") != 0:
            raise CalibrationPending("MuMu device changed or command failed")
        result = callback.get("return")
        if not isinstance(result, dict) or not isinstance(result.get("output"), str):
            raise CalibrationPending("Missing Android response from MuMu")
        return result["output"].strip()

    def connect(self):
        self.window = self.display = None
        data = self._invoke("info")
        self.pid = data.get("pid")
        self.title = data.get("name")
        if not isinstance(self.pid, int) or self.pid <= 0 or not self.title:
            raise CalibrationPending("Waiting for the MuMu instance")
        window = macos.named_window(self.pid, self.title)
        if window is None:
            raise CalibrationPending(f"Waiting for the game window of MuMu device {self.index}")
        state = self._android(f"{FOCUS}; {DISPLAY}")
        if f" {GAME_PACKAGE}/" not in state:
            raise CalibrationPending(f"Waiting for Guardian Tales on MuMu device {self.index}")
        match = re.search(r"logicalFrame=\[0, 0, (\d+), (\d+)\]", state)
        if not match:
            raise CalibrationPending("Cannot determine the Android display size")
        width, height = map(int, match.groups())
        if height <= 0 or abs(width - height * 16 / 9) > 3:
            raise CalibrationPending("Waiting for a 16:9 Android game in landscape")
        self.window = window
        self.display = Rect(0, 0, width, height)
        return self.pid

    def is_current(self):
        return self.window is not None and macos.named_window(
            self.pid, self.title, self.window.number
        ) == self.window

    def grab(self, region):
        pixels = macos.window_pixels(self.window, region)
        if pixels is None:
            raise CalibrationPending("MuMu window capture unavailable")
        return pixels

    def _tap(self, x, y):
        if not self.is_current():
            raise CalibrationPending("MuMu instance or window changed")
        width, height = self.display.width, self.display.height
        if not (0 <= x < width and 0 <= y < height):
            raise CalibrationPending("Ignoring a tap outside Android")
        # Guard the tap in the same Android command. No subprocess per frame.
        command = (
            f"{FOCUS} | grep -qF ' {GAME_PACKAGE}/' && "
            f"{DISPLAY} | grep -qF 'logicalFrame=[0, 0, {width}, {height}]' && "
            f"input tap {x} {y} && echo TAPPED"
        )
        if self._android(command) != "TAPPED":
            raise CalibrationPending("Android game or resolution changed. Rechecking MuMu.")
        return True

    def press(self, action):
        x, y = BUTTONS[action]
        return self._tap(round(x * self.display.width / 1920), round(y * self.display.height / 1080))

    def click(self, x, y):
        if not (LEFT <= x < LEFT + WIDTH and TOP <= y < TOP + HEIGHT):
            raise CalibrationPending("Menu target outside the game")
        return self._tap(*self.display.position(x, y))
