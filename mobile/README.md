# RAIny for Android and iPhone

A [Capacitor](https://capacitorjs.com) wrapper around the pages in `../site`. The app carries its own copy of the
pages and reads forecast data from the live site. Changes to the pages reach users only in a new build.

## Android widgets

Three native home screen widgets, in `android/app/src/main/java/com/tcicerodev/rainy`: current weather, 7 days and the
forecast map. They show the place last chosen in the app, which `site/shared.js` passes on through `WidgetsPlugin`.

- Android asks for an update every 30 minutes. The forecast is downloaded again only if it changed.
- Current weather comes from the nearest NWS station. Without a report from the last 2 hours, the widget shows the
  forecast for this hour and says so.
- `Forecast.java` repeats the home page's calculations. **Change both when the page's rules, colours or the format of
  `data.json` change.**

## Get an APK

Run the **android** workflow from the repository's Actions tab, or push a change to the pages or this folder. Then
open the run and download **rainy-apk** from Artifacts. It is a zip file with the APK inside.

Without signing secrets, the workflow builds a debug APK. Each one has a different signature, so uninstall the old
app before installing a new one (this deletes saved places).

## Sign releases

Signed builds install over each other and are needed for the Play Store. Make a key once, with Java installed:

    keytool -genkeypair -v -keystore rainy.jks -alias rainy -keyalg RSA -keysize 4096 -validity 10000

**Back up `rainy.jks` and its password somewhere safe, and never commit them.** If you lose the key, you cannot
update apps installed from these APKs. On Google Play this is only the upload key, which Google can reset.

Add these under Settings > Secrets and variables > Actions:

| Secret | Value |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | the key file as base64. In PowerShell: `[Convert]::ToBase64String([IO.File]::ReadAllBytes("rainy.jks")) \| Set-Clipboard` |
| `ANDROID_KEYSTORE_PASSWORD` | the keystore password |
| `ANDROID_KEY_ALIAS` | `rainy` |
| `ANDROID_KEY_PASSWORD` | the key password (the same as the keystore password unless you chose otherwise) |

## Publish to Google Play

With the signing secrets in place, each run also makes **rainy-play-store**: a zip with the `.aab` bundle to upload in
Play Console. Let Google manage the app signing key when asked. Google signs the store version with its own key, so
uninstall an APK from Artifacts before installing RAIny from the store.

**Privacy policy:** `https://rainy.tcicerodev.com/privacy.html`. Update `site/privacy.html` and the Data safety form
whenever the app starts sending data somewhere new.

**Store description:** Google requires the sources and this statement in the description:

> RAIny is not a government app and does not represent any government agency. Current conditions, alerts and radar
> come from the National Weather Service (https://www.weather.gov) and NOAA (https://www.noaa.gov), earthquakes from
> the U.S. Geological Survey (https://earthquake.usgs.gov) and wildfires from the National Interagency Fire Center
> (https://www.nifc.gov).

**Government apps declaration:** RAIny is not made by or for a government.

**Data safety form:** suggested answers, to check against Google's wording:

| Data | Answer |
|---|---|
| Approximate and precise location | Collected and shared (sent to the National Weather Service). Optional. For app functionality |
| In-app search history | Collected and shared (place searches go to Photon). Optional. For app functionality |
| Encrypted in transit | Yes |
| Everything else | Not collected |

## iPhone

`ios/` is the iPhone app: the same pages, without widgets for now. It needs iOS 15.4 or later. Apps can only be built on
a Mac, so the **ios** workflow does it. It runs only when you start it from the Actions tab. Every run opens each page in an iPhone simulator and saves pictures as
**rainy-ios-screenshots**. There is no download to install on a phone: Apple requires a developer account for that.

### Send a build to TestFlight

1. Join the [Apple Developer Program](https://developer.apple.com/programs/).
2. In [App Store Connect](https://appstoreconnect.apple.com), create an app with the bundle ID `com.tcicerodev.rainy`.
   Register the ID first at developer.apple.com under Identifiers.
3. Under Users and Access > Integrations, create a team API key with the Admin role. You can download it only once.
   **Keep it private and never commit it.**
4. Add these repository secrets:

| Secret | Value |
|---|---|
| `APPLE_TEAM_ID` | the team ID from your membership details |
| `ASC_KEY_ID` | the key ID |
| `ASC_ISSUER_ID` | the issuer ID shown above the keys |
| `ASC_KEY_BASE64` | the `.p8` file as base64, made the same way as the Android key |

5. Run the **ios** workflow. With these secrets in place, every run also uploads the app.

App Store Connect asks for the same privacy answers as the Data safety form above, and the privacy policy address.
