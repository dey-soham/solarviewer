"""
The corona's plasma in numbers: how dense models of it have it at a height,
the frequency at which such a plasma radiates, and so how high the source of
a radio burst is and how fast it moves.

The plasma levels on the solar disk, the spectrum viewer's drift and the
Solar radio calculator all go by these functions. Heights are heliocentric,
in solar radii; densities are electrons in a cm³; frequencies are in MHz.

No Qt, sunpy or astropy here.
"""

import math
from typing import NamedTuple

R_SUN_KM = 695700.0
LIGHT_KM_S = 299792.458
PLASMA_MHZ = 8.98e-3  # the plasma frequency of one electron in a cm³
GYRO_MHZ = 2.80  # the electron gyrofrequency in a field of one gauss
HARMONICS = ((1, "F", "Fundamental"), (2, "H", "Harmonic"))


class DensityModel(NamedTuple):
    """The electron density of the corona against height: ``base`` x
    10^(``scale`` / r), or the sum of the ``powers`` (a, b): a / r^b."""

    name: str
    source: str
    formula: str
    base: float = 0.0
    scale: float = 0.0
    powers: tuple = ()

    def density(self, height):
        if self.powers:
            return sum(a * height**-b for a, b in self.powers)
        return self.base * 10 ** (self.scale / height)

    def height(self, density):
        """Where the density is that; None where the model has none, above
        the surface (it falls all the way out)."""
        if self.powers:
            return self._power_height(density)
        if density <= self.base:
            return None
        height = self.scale / math.log10(density / self.base)
        return height if height > 1 else None

    def _power_height(self, density):
        if not 0 < density < self.density(1.0):
            return None
        # (in logarithms the density falls ever less steeply: Newton's steps
        # from the surface come up to the height from below)
        height = 1.0
        for _ in range(60):
            there = self.density(height)
            slope = sum(a * b * height**-b for a, b in self.powers) / there
            step = math.log(there / density) / slope
            height *= math.exp(step)
            if abs(step) < 1e-13:
                break
        return height


MODELS = {
    model.name: model
    for model in (
        DensityModel(
            "Newkirk", "Newkirk 1961, ApJ 133, 983: the quiet corona near solar maximum",
            "n = 4.2 × 10⁴ × 10^(4.32 / r)", base=4.2e4, scale=4.32,
        ),
        DensityModel(
            "Saito", "Saito, Poland and Munro 1977, Solar Physics 55, 121: the background corona near solar minimum",
            "n = 1.36 × 10⁶ r^−2.14 + 1.68 × 10⁸ r^−6.13", powers=((1.36e6, 2.14), (1.68e8, 6.13)),
        ),
        DensityModel(
            "Leblanc", "Leblanc, Dulk and Bougeret 1998, Solar Physics 183, 165: from type III bursts, out to 1 au",
            "n = 3.3 × 10⁵ r^−2 + 4.1 × 10⁶ r^−4 + 8 × 10⁷ r^−6", powers=((3.3e5, 2), (4.1e6, 4), (8.0e7, 6)),
        ),
        DensityModel(
            "Baumbach-Allen", "Allen 1947, MNRAS 107, 426, after Baumbach 1937: the corona at eclipses",
            "n = 10⁸ × (2.99 r^−16 + 1.55 r^−6 + 0.036 r^−1.5)",
            powers=((2.99e8, 16), (1.55e8, 6), (3.6e6, 1.5)),
        ),
    )
}


def plasma_frequency(density):
    """The plasma frequency where there are ``density`` electrons in a cm³."""
    return PLASMA_MHZ * math.sqrt(density)


def density_at(frequency, harmonic=1):
    """The density of a plasma that radiates at ``frequency``, its plasma
    frequency (``harmonic`` 1) or twice that (2)."""
    return (frequency / harmonic / PLASMA_MHZ) ** 2


def emission_height(frequency, harmonic=1, model="Newkirk", times=1.0):
    """The height a ``frequency`` comes from in ``model``, ``times`` as dense
    as it is; None where the model does not have that density."""
    return MODELS[model].height(density_at(frequency, harmonic) / times)


def drift_rate(t1, f1, t2, f2, model="Newkirk", times=1.0):
    """A burst's drift between two points (seconds, MHz): dict with ``dt``
    (s), ``df`` (MHz), ``rate`` (MHz/s) and the radial speeds ``v_f`` and
    ``v_h`` (km/s; fundamental or harmonic emission in ``model``; None
    where the model doesn't reach)."""
    if t2 < t1:
        t1, f1, t2, f2 = t2, f2, t1, f1
    dt, df = t2 - t1, f2 - f1
    result = {"dt": dt, "df": df, "rate": df / dt if dt else float("nan")}
    for key, harmonic in (("v_f", 1), ("v_h", 2)):
        r1, r2 = (emission_height(f, harmonic, model, times) for f in (f1, f2))
        result[key] = (r2 - r1) * R_SUN_KM / dt if dt and r1 and r2 else None
    return result


def drift_speed(rate, frequency, harmonic=1, model="Newkirk", times=1.0):
    """The radial speed (km/s) of a source drifting by ``rate`` (MHz/s) as it
    passes ``frequency``; None where the model doesn't reach."""
    step = 1e-5 * frequency
    ends = [emission_height(f, harmonic, model, times) for f in (frequency - step, frequency + step)]
    return None if None in ends else rate * (ends[1] - ends[0]) / (2 * step) * R_SUN_KM


def speed_text(speed):
    """A source's ``speed`` (km/s), and how much of the speed of light it is;
    None is where the model has no source of that frequency."""
    return "outside the model" if speed is None else f"{speed:,.0f} km/s ({speed / LIGHT_KM_S:.2g} c)"
