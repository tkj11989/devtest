# NumLex Android app

A thin Android wrapper around the web game in the folder above (`index.html`, `logo.svg`, icons).
Every build copies those files into the APK, so changes to the web game are picked up automatically.
The game runs in a WebView served from `https://appassets.androidplatform.net/assets/`, so saved
progress (localStorage), the internet check and online play work the same as in a browser.

## Build the APK (Windows)

```powershell
$env:JAVA_HOME = 'C:\Program Files\Android\Android Studio\jbr'
.\gradlew.bat assembleDebug
```

The APK is written to `app\build\outputs\apk\debug\app-debug.apk`.
`local.properties` (not committed) must point `sdk.dir` at your Android SDK; Android Studio creates it when you open this folder.

## Run on the emulator

```powershell
$sdk = "$env:LOCALAPPDATA\Android\Sdk"
& "$sdk\emulator\emulator.exe" -avd Pixel_9          # or start it from Android Studio's Device Manager
& "$sdk\platform-tools\adb.exe" install -r app\build\outputs\apk\debug\app-debug.apk
& "$sdk\platform-tools\adb.exe" shell am start -n com.numlex.app/.MainActivity
```

## Before publishing to the Play Store

- Ads: the game currently shows its built-in test ads. Google AdSense does not serve ads inside apps,
  so a store build needs AdMob (Google Mobile Ads SDK) wired to the game's ad slots.
- Signing: create an upload key and a `release` signing config, then run `.\gradlew.bat bundleRelease`.
- Icon: the launcher icon is the square app icon; an adaptive icon would look better on Android 8+.
