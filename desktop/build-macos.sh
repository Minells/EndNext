#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python_path=${ENDNEXT_BUILD_PYTHON:-.venv/bin/python}
identity=${ENDNEXT_CODESIGN_IDENTITY:-}
if [ "$(uname -s)" != Darwin ]; then
    printf '%s\n' 'Build the desktop bundle on macOS.' >&2
    exit 1
fi
if [ -n "$identity" ]; then
    set -- --codesign-identity "$identity"
else
    set --
fi
export PYTHONHASHSEED=0
if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
    SOURCE_DATE_EPOCH=$(git log -1 --format=%ct)
    export SOURCE_DATE_EPOCH
fi
PYINSTALLER_CONFIG_DIR="$PWD/build/desktop/cache" "$python_path" -m PyInstaller --noconfirm --windowed --name EndNext \
    --osx-bundle-identifier com.endnext.desktop --icon "$PWD/desktop/EndNext.icns" \
    --distpath dist/desktop --workpath build/desktop --specpath build/desktop \
    --paths src --collect-submodules endnext_desktop --collect-data endnext_desktop \
    --collect-data endnext --copy-metadata endnext \
    --collect-data jsonschema_specifications --collect-data openapi_spec_validator --collect-data openapi_schema_validator \
    --copy-metadata openapi-core "$@" desktop/launch.py

bundle="$PWD/dist/desktop/EndNext.app"
export CLANG_MODULE_CACHE_PATH="$PWD/build/desktop/swift-cache"
/usr/bin/swiftc -swift-version 5 -O \
    -target "$(uname -m)-apple-macosx12.0" \
    desktop/Launcher.swift -o "$bundle/Contents/MacOS/EndNextLauncher"
/usr/libexec/PlistBuddy -c "Set :CFBundleExecutable EndNextLauncher" "$bundle/Contents/Info.plist"
/usr/libexec/PlistBuddy \
    -c 'Add :CFBundleURLTypes array' \
    -c 'Add :CFBundleURLTypes:0 dict' \
    -c 'Add :CFBundleURLTypes:0:CFBundleURLName string com.endnext.result' \
    -c 'Add :CFBundleURLTypes:0:CFBundleURLSchemes array' \
    -c 'Add :CFBundleURLTypes:0:CFBundleURLSchemes:0 string endnext' \
    "$bundle/Contents/Info.plist"
version=$("$python_path" -c 'from importlib.metadata import version; print(version("endnext"))')
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $version" "$bundle/Contents/Info.plist"
if [ -n "$identity" ]; then
    /usr/bin/codesign --force --options runtime --timestamp --sign "$identity" "$bundle/Contents/MacOS/EndNextLauncher"
    /usr/bin/codesign --force --options runtime --timestamp --sign "$identity" "$bundle"
else
    /usr/bin/codesign --force --sign - --deep "$bundle"
fi
/usr/bin/codesign --verify --deep --strict "$bundle"
