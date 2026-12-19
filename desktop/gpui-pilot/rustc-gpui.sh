#!/bin/sh
# GPUI 0.3.0 uses std::mem::DropGuard before its stabilization and does not
# declare the feature. Scope the build workaround to that dependency.
compiler=$1
shift
if [ "${1:-}" = "--crate-name" ] && [ "${2:-}" = "gpui" ]; then
    RUSTC_BOOTSTRAP=gpui exec "$compiler" '-Zcrate-attr=feature(drop_guard)' "$@"
fi
exec "$compiler" "$@"
