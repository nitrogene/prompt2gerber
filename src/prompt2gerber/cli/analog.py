"""Analog sizing helper commands (`prompt2gerber analog ...`)."""

from __future__ import annotations

from typing import Annotated

import typer

from prompt2gerber.engines.analog import design_closed_form, evaluate_stability

analog_app = typer.Typer(
    help="Deterministic analog sizing helpers (e.g. TPS54331 buck compensation).",
    no_args_is_help=True,
)


@analog_app.command("buck")
def analog_buck(
    vout: Annotated[float, typer.Option("--vout", help="Target output voltage (V).")] = 5.0,
    cout: Annotated[
        float,
        typer.Option("--cout", help="Effective output capacitance (F)."),
    ] = 15.0e-6,
    iomax: Annotated[float, typer.Option("--iomax", help="Max load current (A).")] = 0.6,
    fco: Annotated[float, typer.Option("--fco", help="Target crossover frequency (Hz).")] = 20.0e3,
    pm: Annotated[float, typer.Option("--pm", help="Target phase margin (deg).")] = 65.0,
) -> None:
    """Compute Type II compensation (Rz, Cz, Cp) for a TPS54331 buck converter."""
    res = design_closed_form(vout=vout, cout_effective=cout, io_max=iomax, fco=fco, phase_margin_deg=pm)
    actual_fco, actual_pm, actual_gm = evaluate_stability(
        res.rz_e96, res.cz_e96, res.cp_e96, cout=cout, io=iomax, vout=vout
    )
    typer.echo(f"Ideal : Rz={res.rz_ideal:.1f} Ohm, Cz={res.cz_ideal*1e9:.2f} nF, Cp={res.cp_ideal*1e12:.1f} pF")
    typer.echo(f"E96   : Rz={res.rz_e96:.1f} Ohm, Cz={res.cz_e96*1e9:.2f} nF, Cp={res.cp_e96*1e12:.1f} pF")
    typer.echo(f"Bode  : Fco={actual_fco/1e3:.2f} kHz, PM={actual_pm:.1f} deg, GM={actual_gm:.1f} dB")
