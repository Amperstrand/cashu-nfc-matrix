"""minibits 0.4.5 adb driver (bench S20 FE) — the VERIFIED parts only, 2026-12-27.

Session #309 worker, ai-legion-small. Everything below was observed on the
phone today; the unverified NFC cells are explicit stubs.

- Package ``com.minibits_wallet`` sat in ``pm list packages -d`` with
  ``enabled=4`` (disabled-until-used). ``ui.launch_app()`` resolves
  ``.MainActivityDefault`` and the launch ENABLES the package (it leaves the
  disabled list).
- The app follows the sensor. With auto-rotate on and the phone lying
  landscape it renders in a 2400x1080 landscape window; Samsung's 3-button
  navigation bar sits at the right edge (x > 2168): the glyphs there
  (back <, home o, recents |||) are NOT app UI. cashu.me, by contrast, is
  portrait-locked.
- It is NOT FLAG_SECURE: screenshots work, and the uiautomator tree carries
  text and content-desc (React Native). Drive it by node where a node exists
  and by screenshot coordinates otherwise.
- Onboarding: intro pager ("Instant. Private. Ecash.") -> swipe left ->
  "Terms & Conditions" ("Last updated: 15th of October 2026": the Terms text
  renders on the bench AP today; it was egress-blocked in October) -> tick
  "I have read and agree to the Terms and Privacy Policy." -> "Got it, take
  me to the wallet" -> wallet home (balance "0", "Minibits mint", a bottom
  bar: wallet, list, Scan, contacts, settings). Onboarding registers a wallet
  address (<random>@minibits.cash) with the minibits service, and a "New
  Minibits version is available" banner shows the version check reaches the
  internet.
- Bottom-bar "Scan" asks for the CAMERA permission, then opens "Scan QR code"
  with a "Paste" button. ``dumpsys nfc`` reads ``mEnableReader: true`` on that
  screen and ``false`` on the home screen: the Scan screen is where an NFC
  tag can be read.

Not verified today (the nucula board was in nobody's field, so no tag was
presented): what minibits does with a NDEF URL / cashu token / NUT-18 request
read in reader mode; its HCE receive arming; its Send/Receive screens (their
tap zones sit behind the bottom bar at [816..1584]x[940..1080] and a swipe-up
on the bar did not reveal them).
"""
from __future__ import annotations

import subprocess
import time

from drivers import ui


class DriverError(RuntimeError):
    pass


class MinibitsDriver:
    package = "com.minibits_wallet"
    id = "minibits"

    def __init__(self, serial: str = ui.DEFAULT_SERIAL):
        self.serial = serial

    # ---------- device ----------

    def launch(self) -> None:
        ui.launch_app(self.serial, self.package)
        time.sleep(4.0)

    def focus(self) -> str:
        return ui.current_focus(self.serial)

    def reader_mode_on(self) -> bool:
        out = ui.adb(self.serial, "shell", "dumpsys", "nfc")
        return "mEnableReader: true" in out

    def go_home(self) -> None:
        """BACK out of Scan/settings/contacts to the wallet home (balance +
        'Minibits mint' on screen). Never sleeps the phone."""
        for _ in range(5):
            if self.screen_state() == "home":
                return
            ui.adb(self.serial, "shell", "input", "keyevent", "KEYCODE_BACK")
            time.sleep(1.2)
        raise DriverError(f"cannot find minibits home; focus={self.focus()}")

    # ---------- screen classification ----------

    def screen_state(self) -> str:
        """intro|terms|home|scan|contacts|permission|unknown."""
        txt = ui.screen_text(self.serial)
        if "Instant. Private." in txt:
            return "intro"
        if "Terms & Conditions" in txt:
            return "terms"
        if "Scan QR code" in txt:
            return "scan"
        if "Start by funding your wallet" in txt or "Minibits mint" in txt:
            return "home"
        if "Add your first contact" in txt:
            return "contacts"
        if "While using the app" in txt:
            return "permission"
        return "unknown"

    # ---------- onboarding (verified once, 2026-12-27) ----------

    def ensure_onboarded(self) -> None:
        """From any state to the wallet home. Coordinates are the landscape
        (2400x1080) ones observed today; the checkbox and the pager have no
        accessibility node."""
        for _ in range(8):
            state = self.screen_state()
            if state == "home":
                return
            if state == "intro":
                ui.adb(self.serial, "shell", "input", "swipe", "1500", "530", "600", "530", "250")
                time.sleep(1.5)
            elif state == "terms":
                if not self._terms_ticked():
                    ui.adb(self.serial, "shell", "input", "tap", "83", "653")
                    time.sleep(1.0)
                ui.tap_node(self.serial, ui.wait_for(self.serial, text="Got it, take me to the wallet", timeout=10))
                time.sleep(4.0)
            elif state == "permission":
                ui.tap_text(self.serial, "While using the app", timeout=8)
                time.sleep(3.0)
            else:
                ui.adb(self.serial, "shell", "input", "keyevent", "KEYCODE_BACK")
                time.sleep(1.2)
        if self.screen_state() != "home":
            raise DriverError(f"ensure_onboarded stuck in {self.screen_state()}")

    def _terms_ticked(self) -> bool:
        root = ui.dump(self.serial)
        for n in root.iter("node"):
            if (n.get("class") or "").endswith("CheckBox"):
                return n.get("checked") == "true"
        return False

    # ---------- NFC reader mode (the verified half) ----------

    def open_scan(self) -> None:
        """Wallet home -> 'Scan QR code' (reader mode on). Returns once
        `dumpsys nfc` confirms mEnableReader: true."""
        self.go_home()
        self._tap_by_desc("Scan")  # bottom-bar button: content-desc 'Scan', no text
        time.sleep(2.0)
        if self.screen_state() == "permission":
            ui.tap_text(self.serial, "While using the app", timeout=8)
            time.sleep(3.0)
        ui.wait_for(self.serial, text="Scan QR code", timeout=15)
        if not self.reader_mode_on():
            raise DriverError("minibits Scan screen is up but reader mode is off")

    def _tap_by_desc(self, desc: str) -> None:
        """Tap the clickable node with that content-desc (React Native buttons
        carry no text: ui.find() cannot see them)."""
        xml = ui.adb(self.serial, "shell", "uiautomator", "dump", "/sdcard/ui.xml")
        xml = ui.adb(self.serial, "shell", "cat", "/sdcard/ui.xml")
        import xml.etree.ElementTree as ET

        for n in ET.fromstring(xml.strip()).iter("node"):
            if n.get("content-desc") == desc and n.get("clickable") == "true":
                x, y = ui.bounds_center(n.get("bounds"))
                ui.adb(self.serial, "shell", "input", "tap", str(x), str(y))
                return
        raise DriverError(f"no clickable node with content-desc {desc!r}")

    # ---------- stubs: NOT verified (need a tag in the phone's field) ----------

    def read_ndef(self, watch_secs: float = 30.0) -> dict:
        """Present a tag while on the Scan screen; return what the app made of
        it (logcat lines + screen text). NOT verified: the nucula board was in
        nobody's field on 2026-12-27."""
        raise NotImplementedError("minibits NDEF read: not yet observed on the bench")

    def is_armed(self) -> bool:
        """HCE receive arming (PROTOCOL.md: minibits declares
        requireDeviceUnlock=false). NOT verified today."""
        raise NotImplementedError("minibits HCE arming: not yet observed on the bench")


def package_disabled(serial: str = ui.DEFAULT_SERIAL) -> bool:
    out = subprocess.run(["adb", "-s", serial, "shell", "pm", "list", "packages", "-d", "-3"],
                         capture_output=True, text=True, timeout=30).stdout
    return "package:com.minibits_wallet" in out
