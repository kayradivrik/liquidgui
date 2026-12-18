"""CLI entry point for launching the GUI, background daemon, or power-user CLI commands."""

from __future__ import annotations

import sys

from .cli import handle_cli_args


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "daemon":
        from .daemon import main as daemon_main

        return daemon_main(sys.argv[2:])

    cli_exit = handle_cli_args(sys.argv[1:])
    if cli_exit is not None:
        return cli_exit

    from .gui.app import main as gui_main

    return gui_main(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
