#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

profile=${ENDNEXT_NOTARY_PROFILE:-}
identity=${ENDNEXT_CODESIGN_IDENTITY:-}
if [ -n "$profile" ] && [ -z "$identity" ]; then
    printf '%s\n' 'Set a Developer ID Application identity before requesting notarization.' >&2
    exit 1
fi
desktop/build-macos.sh
bundle="$PWD/dist/desktop/EndNext.app"
archive="$PWD/dist/desktop/EndNext-macOS-$(uname -m).zip"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/endnext-macos.XXXXXX")
trap 'rm -rf "$scratch"' EXIT

if [ -n "$profile" ]; then
    /usr/bin/ditto -c -k --sequesterRsrc --keepParent "$bundle" "$scratch/submission.zip"
    /usr/bin/xcrun notarytool submit "$scratch/submission.zip" --keychain-profile "$profile" --wait
    /usr/bin/xcrun stapler staple "$bundle"
fi
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$bundle" "$scratch/EndNext.zip"
/usr/bin/ditto -x -k "$scratch/EndNext.zip" "$scratch/extracted"
product="$scratch/extracted/EndNext.app"
/usr/bin/codesign --verify --deep --strict "$product"
if [ -n "$profile" ]; then
    /usr/bin/xcrun stapler validate "$product"
    /usr/sbin/spctl --assess --type execute --verbose=2 "$product"
fi
mv "$scratch/EndNext.zip" "$archive"
/usr/bin/shasum -a 256 "$archive"
