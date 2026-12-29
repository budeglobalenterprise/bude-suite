# The release this backend ships in. build_all_release.ps1 checks it.
__version__ = "2026.12.9"

# The oldest app that works with this backend. Raise it only when a change here
# breaks older apps; they then ask people to update.
MIN_APP_VERSION = "2026.9.1"
