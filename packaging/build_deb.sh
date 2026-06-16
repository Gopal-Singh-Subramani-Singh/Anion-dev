#!/usr/bin/env bash
set -e

ROOT_DIR="$(pwd)"
SHELL_DIR="$ROOT_DIR/ui/anion-shell"

echo "============================================="
echo "   Building Anion UI Assets                  "
echo "============================================="

cd "$SHELL_DIR"
echo "📦 Installing Node dependencies..."
npm install
echo "📦 Compiling TypeScript & Vite..."
npm run build

echo "📦 Building Electron Binaries (arm64 & x64)..."
npx electron-builder --linux --arm64 --x64 --dir

for TARGET_ARCH in "arm64" "amd64"; do
    echo "============================================="
    echo "   Packaging Anion $TARGET_ARCH Debian       "
    echo "============================================="

    STAGING_DIR="$SHELL_DIR/deb-staging-$TARGET_ARCH"
    OPT_DIR="$STAGING_DIR/opt/Anion"

    # Prepare Staging Directory
    echo "🧹 Preparing Debian staging environment for $TARGET_ARCH..."
    rm -rf "$STAGING_DIR"
    mkdir -p "$OPT_DIR"
    cp -r "$SHELL_DIR/deb-staging/"* "$STAGING_DIR/" 2>/dev/null || true # Copy skeleton if exists
    
    # Ensure DEBIAN directory exists
    mkdir -p "$STAGING_DIR/DEBIAN"
    cp -r "$ROOT_DIR/packaging/DEBIAN/"* "$STAGING_DIR/DEBIAN/" 2>/dev/null || true

    # Copy Electron output
    echo "📂 Copying compiled UI binaries..."
    if [ "$TARGET_ARCH" = "arm64" ]; then
        cp -r "$SHELL_DIR/release/linux-arm64-unpacked/"* "$OPT_DIR/"
    else
        cp -r "$SHELL_DIR/release/linux-unpacked/"* "$OPT_DIR/"
    fi

    # Copy Python Backend
    echo "🐍 Copying Python backend..."
    rsync -av --exclude='.venv' --exclude='__pycache__' --exclude='*.log' "$ROOT_DIR/system/" "$OPT_DIR/system/"

    # Obfuscate Python code (compile to .pyc and remove .py)
    echo "🔒 Compiling Python source to bytecode to hide raw source code..."
    python3 -m compileall -b "$OPT_DIR/system/"
    find "$OPT_DIR/system/" -type f -name "*.py" -delete

    # Fix Permissions for Terminal (.pyc)
    if [ -f "$OPT_DIR/system/anion_terminal1.pyc" ]; then
        chmod +x "$OPT_DIR/system/anion_terminal1.pyc"
    fi

    # Update setup_autostart to reference .pyc
    if [ -f "$OPT_DIR/system/setup_autostart.sh" ]; then
        sed -i 's/\.py/.pyc/g' "$OPT_DIR/system/setup_autostart.sh"
    fi

    # Copy Restart Script (auto-detects .py vs .pyc at runtime, no sed needed)
    if [ -f "$ROOT_DIR/anion_restart_all.sh" ]; then
        cp "$ROOT_DIR/anion_restart_all.sh" "$OPT_DIR/"
    fi

    # Copy CLI scripts (anion, anion-desktop, aria-voice, etc.)
    if [ -d "$ROOT_DIR/scripts" ]; then
        echo "📜 Copying CLI scripts..."
        cp -r "$ROOT_DIR/scripts" "$OPT_DIR/scripts"
        chmod +x "$OPT_DIR/scripts/"*
    fi

    # Ensure DEBIAN Architecture is correct
    if [ -f "$STAGING_DIR/DEBIAN/control" ]; then
        sed -i "s/Architecture: .*/Architecture: $TARGET_ARCH/" "$STAGING_DIR/DEBIAN/control"
    fi

    # Ensure postinst is executable
    if [ -f "$STAGING_DIR/DEBIAN/postinst" ]; then
        chmod +x "$STAGING_DIR/DEBIAN/postinst"
    fi

    # Build the .deb
    echo "🛠️ Compiling Debian Package for $TARGET_ARCH..."
    cd "$ROOT_DIR"
    dpkg-deb --build "$STAGING_DIR" "anion_1.0.0_$TARGET_ARCH.deb"

    # Cleanup staging to save space
    rm -rf "$STAGING_DIR"
    
    echo "✅ Created anion_1.0.0_$TARGET_ARCH.deb"
done

echo "============================================="
echo "🎉 Cross-Compilation Complete!"
echo "➡️ Outputs: anion_1.0.0_arm64.deb, anion_1.0.0_amd64.deb"
echo "============================================="
