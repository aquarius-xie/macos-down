#!/bin/zsh

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
DIST_DIR="$ROOT_DIR/dist"
APP_NAME="macos-live-wallpaper-downloader"
PY_FILE="macos_live_wallpaper_downloader.py"
ZIP_NAME="${APP_NAME}-macos.zip"
VENV_DIR="$ROOT_DIR/.build-venv"

rm -rf "$DIST_DIR"
mkdir -p "$DIST_DIR"

rm -rf "$VENV_DIR"
python3 -m venv "$VENV_DIR"
source "$VENV_DIR/bin/activate"
python3 -m pip install --upgrade pip pyinstaller

python3 -m PyInstaller \
  --noconfirm \
  --clean \
  --name "$APP_NAME" \
  --console \
  --onefile \
  "$ROOT_DIR/$PY_FILE"

mv "$ROOT_DIR/dist/$APP_NAME" "$DIST_DIR/$APP_NAME"
rm -rf "$ROOT_DIR/build" "$ROOT_DIR/${APP_NAME}.spec"
deactivate
rm -rf "$VENV_DIR"

cat > "$DIST_DIR/${APP_NAME}.command" <<EOF
#!/bin/zsh
SCRIPT_DIR="\$(cd "\$(dirname "\$0")" && pwd)"
"\$SCRIPT_DIR/$APP_NAME"
echo
read -k 1 "?Press any key to close..."
echo
EOF

chmod +x "$DIST_DIR/$APP_NAME" "$DIST_DIR/${APP_NAME}.command"

cd "$DIST_DIR"
zip -r "$ZIP_NAME" "$APP_NAME" "${APP_NAME}.command"

rm -f "$APP_NAME" "${APP_NAME}.command"

echo
echo "Built release package:"
echo "  $DIST_DIR/$ZIP_NAME"
