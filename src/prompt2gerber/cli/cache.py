"""Cache management commands (`prompt2gerber cache ...`)."""

from __future__ import annotations

import typer

from prompt2gerber.engines.freerouting.fastroute_manager import get_default_runtime_dir

cache_app = typer.Typer(help="Manage prompt2gerber local runtime cache.", no_args_is_help=True)


@cache_app.command("path")
def cache_path() -> None:
    """Print the local runtime cache directory path."""
    typer.echo(str(get_default_runtime_dir()))


@cache_app.command("clean")
def cache_clean() -> None:
    """Remove cached portable FastRoute runtime."""
    import prompt2gerber.cli as cli_pkg

    removed, target_dir = cli_pkg.clean_runtime_cache()
    if removed:
        typer.echo(f"Removed cache directory: {target_dir}")
    else:
        typer.echo(f"Cache directory already clean: {target_dir}")
