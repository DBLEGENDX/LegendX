# LegendX Hub

## Version Management Rule (Mandatory for AI Assistants)

- **Current version:** `2.0.3` (aligned across Server, Windows, macOS, iOS, and Android APK).
- **MANDATORY RULE:** Whenever any change is made to the project's code, assets, or builds, the AI **MUST always explicitly ask the user whether to bump the version or keep it unchanged** before modifying any version number or generating a new release.
- Never increment or alter the version (`CLIENT_VERSION` in `gui/auto_updater.py`, `mobile_app/package.json`, `mobile_app/www/index.html`, or any `*-latest.json` metadata files) without the user's explicit confirmation.

## Build Targets

- **Windows:** `python build.py` → `releases/client/LegendX.exe`
- **macOS:** `python3 build_mac_ios.py --mac` → `releases/macos/LegendX-macOS.dmg`
- **iOS:** `python3 build_mac_ios.py --ios` → `releases/ios/LegendX.ipa`
- **Android:** `python3 build_android.py` → `releases/android/LegendX.apk`
