#!/bin/bash
# Photo Sorter one-line installer for macOS. Paste this into Terminal:
#   curl -fsSL https://raw.githubusercontent.com/sshawn18/photo-sorter/main/install.sh | bash
# Everything is wrapped in main() so the whole script is read before anything runs.
main() {
  REPO="https://github.com/sshawn18/photo-sorter"
  DIR="${PHOTOSORTER_DIR:-$HOME/PhotoSorter}"
  export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

  [ "$(uname)" = "Darwin" ] || echo "Note: this installer is made for macOS."

  if [ -d "$DIR/.git" ]; then
    echo "Photo Sorter is already installed in $DIR - updating..."
    git -C "$DIR" pull --ff-only -q || echo "(couldn't update right now; using the installed version)"
  elif [ -f "$DIR/start.command" ]; then
    echo "Photo Sorter is already installed in $DIR."
  else
    # Use git if it is really installed (checking this way avoids Apple's install pop-up).
    if xcode-select -p >/dev/null 2>&1 || [ -x /opt/homebrew/bin/git ] || [ -x /usr/local/bin/git ] || [ -n "$PHOTOSORTER_USE_GIT" ]; then
      echo "Downloading Photo Sorter into $DIR ..."
      git clone -q "$REPO.git" "$DIR" || { echo "Download failed. Check your internet connection."; return 1; }
    else
      echo "Git isn't installed, so downloading a ZIP instead (no automatic updates)."
      tmp="$(mktemp -d)"
      curl -fsSL "$REPO/archive/refs/heads/main.zip" -o "$tmp/ps.zip" \
        && unzip -q "$tmp/ps.zip" -d "$tmp" \
        && mv "$tmp/photo-sorter-main" "$DIR" \
        || { echo "Download failed. Check your internet connection."; rm -rf "$tmp"; return 1; }
      rm -rf "$tmp"
    fi
  fi

  # A launcher on the Desktop so next time it is one double-click.
  if [ -d "$HOME/Desktop" ]; then
    L="$HOME/Desktop/Photo Sorter.command"
    printf '#!/bin/bash\nexec bash "%s/start.command"\n' "$DIR" > "$L"
    chmod +x "$L"
    echo "Added \"Photo Sorter\" to your Desktop - double-click it any time to start the app."
  fi

  [ -n "$PHOTOSORTER_NO_START" ] && { echo "Installed (not started)."; return 0; }
  echo "Starting Photo Sorter..."
  if [ -r /dev/tty ]; then exec bash "$DIR/start.command" < /dev/tty; else exec bash "$DIR/start.command"; fi
}
main "$@"
