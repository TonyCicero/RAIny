# RAIny for Android

A [Capacitor](https://capacitorjs.com) wrapper around the pages in `../site`. The app carries its own copy of the
pages and reads forecast data from the live site. Changes to the pages reach users only in a new build.

## Get an APK

Run the **android** workflow from the repository's Actions tab, or push a change to the pages or this folder. Then
open the run and download **rainy-apk** from Artifacts. It is a zip file with the APK inside.

Without signing secrets, the workflow builds a debug APK. Each one has a different signature, so uninstall the old
app before installing a new one (this deletes saved places).

## Sign releases

Signed builds install over each other and are needed for the Play Store. Make a key once, with Java installed:

    keytool -genkeypair -v -keystore rainy.jks -alias rainy -keyalg RSA -keysize 4096 -validity 10000

**Back up `rainy.jks` and its password somewhere safe, and never commit them.** If you lose the key, you cannot
update apps signed with it.

Add these under Settings > Secrets and variables > Actions:

| Secret | Value |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | the key file as base64. In PowerShell: `[Convert]::ToBase64String([IO.File]::ReadAllBytes("rainy.jks")) \| Set-Clipboard` |
| `ANDROID_KEYSTORE_PASSWORD` | the keystore password |
| `ANDROID_KEY_ALIAS` | `rainy` |
| `ANDROID_KEY_PASSWORD` | the key password (the same as the keystore password unless you chose otherwise) |
