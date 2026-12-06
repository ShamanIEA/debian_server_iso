# Erase the one-time welcome from tty1 after the first interactive root login.
if [ -n "$BASH_VERSION" ] && [ "$(id -u)" = 0 ] && [ -f /run/deb-mag-welcome-visible ]; then
    case $- in
        *i*) /usr/local/sbin/deb-mag/scripts/hide-welcome.sh login || true ;;
    esac
fi
if [ -n "$BASH_VERSION" ] && [ -f "$HOME/.bashrc" ]; then . "$HOME/.bashrc"; fi
