# Device and TestFlight handoff

## Next internal build: 0.1.0 (15)

Read from App Store Connect at 2026-12-15T17:45Z: build `14` is the newest upload
and `15` is unused. Build 14 was made from `05e540c` (#73), so it has neither the
Chat and Web Planner entries nor dictation. If anyone has uploaded since that
reading, use the next free number in both places below.

Upload from a clean checkout of `development` that contains this file's change.
With `ASC_KEY_ID`, `ASC_ISSUER_ID`, `ASC_TEAM_ID` and `ASC_KEY_PATH` already set in
the shell, and `SCRATCH` set to an absolute directory on the scratch volume, run
from the repository root:

```sh
apps/ios/scripts/testflight_upload.sh --version 0.1.0 --build 15 --output-dir "$SCRATCH/confetti-testflight-0.1.0-15"
```

The folder is lower-case `scripts`. Git also tracks a capitalised `apps/ios/Scripts`
with the Python helpers; macOS merges the two on a case-insensitive volume, but the
upload script is missing from the capitalised path on a case-sensitive one. Add
`--dry-run` to check the arguments without building, or `--skip-upload` to archive
and validate without uploading.

The output directory must be used for this build only: the script replaces its
archive, export and receipt. Success is `"upload": "submitted"` in `receipt.json`
with `0.1.0` / `15` for the app and both extensions. Then wait for App Store Connect
to finish processing and assign the build to the existing internal testing group.

### What needs the web redeploy

The iPhone build and the household web server can be updated in either order.
Redeploys are manual; see `deploy/lan/node-kit/README.md`. This change has no API or
database part.

| | Web server without this change | Web server with this change |
|---|---|---|
| Chat and Web Planner open signed in | Yes | Yes |
| Ended web session returns to native sign-in | Yes | Yes |
| Dictate button in Chat | Not shown; typing and the keyboard microphone still work | Shown; needs HTTPS |
| Phone layout that keeps the bottom navigation off the Chat composer | No | Yes |

### Check on a phone

The simulator cannot prove these: the speech and microphone permission prompts,
a real recording, Stop, Use transcript, and an interruption such as a phone call.
Dictation uses on-device recognition only and never sends a message by itself.

## First-time setup

1. Run the package and simulator tests below and inspect fixture screens before signing.
2. Copy `Config/Local.xcconfig.example` to `Config/Local.xcconfig`. Fill `DEVELOPMENT_TEAM` with the paid Apple team locally. Keep all signing settings there. Run `xcodegen generate` in `apps/ios`, then open `FamilyGifting.xcodeproj`. Automatic signing is configured in Local.xcconfig; select the paid team in Xcode and register `dev.familygifting.app` if required.
3. On the two phones, enable Developer Mode for direct Xcode testing if used. Install and test local-network permission, `/health`, registration/login, 24-hour expiry, all web fallback destinations, idea capture, foreground refresh, and large text/VoiceOver on the family LAN. HTTPS requires a device-trusted certificate.
4. In App Store Connect create the iOS app for this bundle ID. Set privacy disclosures for the actual server/account/gifting data, age rating, export-compliance answers, support/privacy policy URLs, and beta information. The project declares ITSAppUsesNonExemptEncryption = NO for the current system-provided encryption; verify this remains accurate for the actual app and answer any App Store Connect questions.
5. Upload with the command above. It sets the version and build number for that archive, so `project.yml` does not need a bump.
6. After processing, use internal testers only: the LAN-only server is unreachable by Apple’s external beta review. Add the two adults as App Store Connect internal testers with an eligible role, create an internal TestFlight group and assign the build. Install TestFlight and accept invitations. Phones must reach the private server; TestFlight does not expose the LAN publicly. Builds expire after 90 days; upload a new build before expiry.

## Offline checks

```sh
cd apps/ios
python3 Scripts/generate-tokens.py --check
cd FamilyGiftingKit
swift test -j 2
cd ..
xcodegen generate
cd ../..
xcodebuild -project apps/ios/FamilyGifting.xcodeproj -scheme FamilyGifting \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
  -derivedDataPath apps/ios/.build/DerivedData build
```

SwiftPM may need `--disable-sandbox` where nested sandboxing is unsupported; that does not relax the outer workspace sandbox. Never work around a sandbox refusal of xcodebuild/simctl. Use only one xcodebuild, do not boot additional simulators or shut down another task's simulator. Fixture launch arguments: `--fixture sample`, `--fixture empty`, `--fixture christmas`, `--fixture signin`. Fixtures never use the network; web fallback screens show a connection placeholder in fixture mode.

`Scripts/refresh-openapi.py` exports the FastAPI app without lifespan startup or DB/LAN calls, using an environment with the server dependencies installed. Handwritten DTOs reference this snapshot; additions require schema fixture tests. The export script removes documentation examples before saving so arbitrary server sample names/links do not enter the public iOS fixture corpus.

The upload script reads `ASC_KEY_ID`, `ASC_ISSUER_ID`, and `ASC_TEAM_ID` from the environment. Supply the key file through `ASC_KEY_PATH` or `--key-path PATH`; never pass credential values as arguments. Place its output directory on the designated scratch volume.
