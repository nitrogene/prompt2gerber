"""TPS54331 Step-Down Buck Converter Type II Loop Compensation (ported from OBD2).

KB reference: `power-007` (TI SLVS839H Eq. 16-28, crossover & phase margin targets).
"""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass

from prompt2gerber.kb import get_rule_thresholds

_POWER_007 = get_rule_thresholds(
    "power-007",
    {"default_fco_hz": 20000.0, "default_phase_margin_deg": 65.0},
)

VGGM = 800.0
VREF = 0.8
ROA = 8.0e6
GMCOMP = 12.0
GM_EA = VGGM / ROA
FSW = 570.0e3

E96_BASE = [
    1.00, 1.02, 1.05, 1.07, 1.10, 1.13, 1.15, 1.18, 1.21, 1.24, 1.27, 1.30,
    1.33, 1.37, 1.40, 1.43, 1.47, 1.50, 1.54, 1.58, 1.62, 1.65, 1.69, 1.74,
    1.78, 1.82, 1.87, 1.91, 1.96, 2.00, 2.05, 2.10, 2.15, 2.21, 2.26, 2.32,
    2.37, 2.43, 2.49, 2.55, 2.61, 2.67, 2.74, 2.80, 2.87, 2.94, 3.01, 3.09,
    3.16, 3.24, 3.32, 3.40, 3.48, 3.57, 3.65, 3.74, 3.83, 3.92, 4.02, 4.12,
    4.22, 4.32, 4.42, 4.53, 4.64, 4.75, 4.87, 4.99, 5.11, 5.23, 5.36, 5.49,
    5.62, 5.76, 5.90, 6.04, 6.19, 6.34, 6.49, 6.65, 6.81, 6.98, 7.15, 7.32,
    7.50, 7.68, 7.87, 8.06, 8.25, 8.45, 8.66, 8.87, 9.09, 9.31, 9.53, 9.76,
]


def find_nearest_standard(value: float, series: list[float] | None = None) -> float:
    """Find the nearest standard value in the given decade base series."""
    base = series or E96_BASE
    if value <= 0:
        return value
    exp = math.floor(math.log10(value))
    mantissa = value / (10**exp)
    closest = min(base, key=lambda x: abs(x - mantissa))
    return round(closest * (10**exp), max(0, -exp + 3))


@dataclass(frozen=True)
class ClosedFormResult:
    """Closed-form Type II compensation values (TI SLVS839H Eq. 16-28)."""

    fco_target: float
    phase_loss_deg: float
    phase_boost_deg: float
    k_factor: float
    fz1: float
    fp1: float
    rz_ideal: float
    cz_ideal: float
    cp_ideal: float
    rz_e96: float
    cz_e96: float
    cp_e96: float


def design_closed_form(
    vout: float = 5.0,
    cout_effective: float = 15.0e-6,
    io_max: float = 0.6,
    resr: float = 0.005,
    fco: float = float(_POWER_007.get("default_fco_hz", 20.0e3)),
    phase_margin_deg: float = float(_POWER_007.get("default_phase_margin_deg", 65.0)),
) -> ClosedFormResult:
    """Compute ideal and E96 `(Rz, Cz, Cp)` compensation triplet."""
    ro = vout / io_max
    phase_esr = math.degrees(math.atan(2 * math.pi * fco * resr * cout_effective))
    phase_load = math.degrees(math.atan(2 * math.pi * fco * ro * cout_effective))
    phase_loss = phase_esr - phase_load
    phase_boost = phase_margin_deg - 90.0 - phase_loss

    k = math.tan(math.radians(phase_boost / 2.0 + 45.0))
    fz1 = fco / k
    fp1 = fco * k

    rz = (2.0 * math.pi * fco * vout * cout_effective * ROA) / (GMCOMP * VGGM * VREF)
    cz = 1.0 / (2.0 * math.pi * fz1 * rz)
    cp = 1.0 / (2.0 * math.pi * fp1 * rz)

    return ClosedFormResult(
        fco_target=fco,
        phase_loss_deg=phase_loss,
        phase_boost_deg=phase_boost,
        k_factor=k,
        fz1=fz1,
        fp1=fp1,
        rz_ideal=rz,
        cz_ideal=cz,
        cp_ideal=cp,
        rz_e96=find_nearest_standard(rz, E96_BASE),
        cz_e96=find_nearest_standard(cz, E96_BASE),
        cp_e96=find_nearest_standard(cp, E96_BASE),
    )


def loop_transfer_function(
    f: float,
    rz: float,
    cz: float,
    cp: float,
    cout: float,
    io: float,
    vout: float = 5.0,
    resr: float = 0.005,
) -> complex:
    """Calculate open-loop transfer function T(s) at frequency `f` (Hz)."""
    s = complex(0, 2.0 * math.pi * f)
    ro = vout / max(io, 1e-4)

    z_cap = 1.0 / (s * cout) + resr
    z_load = (ro * z_cap) / (ro + z_cap)
    g_mod = GMCOMP * z_load

    z_branch1 = rz + 1.0 / (s * cz)
    y_comp = 1.0 / z_branch1 + s * cp + 1.0 / ROA
    g_ea = GM_EA * (1.0 / y_comp)
    beta = VREF / vout
    return g_mod * beta * g_ea


def evaluate_stability(
    rz: float,
    cz: float,
    cp: float,
    cout: float,
    io: float,
    vout: float = 5.0,
    resr: float = 0.005,
) -> tuple[float, float, float]:
    """Return `(fco_hz, phase_margin_deg, gain_margin_db)` for a compensation triplet."""
    f_low, f_high = 100.0, 250.0e3
    for _ in range(40):
        f_mid = (f_low + f_high) / 2.0
        t_mid = loop_transfer_function(f_mid, rz, cz, cp, cout, io, vout, resr)
        if abs(t_mid) > 1.0:
            f_low = f_mid
        else:
            f_high = f_mid

    fco = (f_low + f_high) / 2.0
    t_fco = loop_transfer_function(fco, rz, cz, cp, cout, io, vout, resr)
    pm = 180.0 + math.degrees(cmath.phase(t_fco))
    while pm > 180:
        pm -= 360
    while pm < -180:
        pm += 360

    gm_db = 99.0
    for f_scan in range(int(max(fco + 1e3, 5e3)), int(FSW / 2), 500):
        t_scan = loop_transfer_function(f_scan, rz, cz, cp, cout, io, vout, resr)
        if math.degrees(cmath.phase(t_scan)) <= -180.0:
            gm_db = -20.0 * math.log10(abs(t_scan))
            break

    return fco, pm, gm_db
