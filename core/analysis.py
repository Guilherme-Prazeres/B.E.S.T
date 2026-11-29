"""Test-result maths. Pure numpy, no Qt, so it can be checked on its own.

Everything here works on the raw samples exactly as they arrive from the bench.
Nothing in this module changes the stored data: filters return new arrays.
"""
import math
from dataclasses import dataclass, field

import numpy as np

# The firmware sends one telemetry line every 50 ms (`interval` in the .ino).
SAMPLE_PERIOD_S = 0.05

# Start of each pull that is thrown away: the servo is still accelerating, the
# linkage is taking up slack, and the firmware's moving average is still catching up.
PLATEAU_SKIP_S = 0.5
# Start of each rest phase that is thrown away, for the same reasons in reverse.
REST_SKIP_S = 1.5
# A plateau needs at least this many samples before it is trusted.
MIN_PLATEAU_SAMPLES = 5

# Hampel filter: window of 2*K+1 samples, outlier if more than N sigmas from the median.
# A wider window estimates the spread better, so fewer normal samples are flagged by mistake.
HAMPEL_K = 5
HAMPEL_SIGMAS = 3.0
# Turns a median absolute deviation into an estimate of the standard deviation
# (exact for normally distributed noise).
MAD_TO_SIGMA = 1.4826

# Display smoothing: median over 2*K+1 samples.
DISPLAY_MEDIAN_K = 2

# The Kt fit needs the current to actually vary; below this spread it is skipped.
MIN_CURRENT_SPAN_A = 0.2

KGFCM_TO_NM = 0.0980665


# --------------------------------------------------------------------- filters
def _windows(x, k):
    """Every centred window of 2k+1 samples.

    The ends are padded by mirroring the neighbouring samples. Repeating the edge
    value instead would make the spread near the ends look smaller than it is.
    """
    x = np.asarray(x, dtype=float)
    padded = np.pad(x, k, mode="reflect" if x.size > k else "edge")
    return np.lib.stride_tricks.sliding_window_view(padded, 2 * k + 1)


def rolling_median(x, k=DISPLAY_MEDIAN_K):
    """Centred rolling median. Removes isolated spikes without smearing steps."""
    x = np.asarray(x, dtype=float)
    if x.size == 0:
        return x
    return np.median(_windows(x, k), axis=1)


def hampel(x, k=HAMPEL_K, n_sigmas=HAMPEL_SIGMAS):
    """Replaces outliers with the local median. Returns (cleaned copy, outlier mask).

    For each sample: take the median of its neighbours and their typical spread
    (MAD). A sample further than n_sigmas spreads from the median is an outlier.
    Unlike a plain median filter, samples that are not outliers stay untouched.
    """
    x = np.asarray(x, dtype=float)
    if x.size == 0:
        return x.copy(), np.zeros(0, dtype=bool)
    windows = _windows(x, k)
    median = np.median(windows, axis=1)
    mad = np.median(np.abs(windows - median[:, None]), axis=1)
    sigma = MAD_TO_SIGMA * mad
    # sigma == 0 means the neighbours are identical (a flat, quantised signal).
    # There is no spread to judge against, so nothing is flagged there.
    outliers = (sigma > 0) & (np.abs(x - median) > n_sigmas * sigma)
    cleaned = x.copy()
    cleaned[outliers] = median[outliers]
    return cleaned, outliers


# ---------------------------------------------------------------- test record
@dataclass
class Segment:
    """Consecutive samples received while the bench stayed in one test phase."""
    state: str
    samples: list = field(default_factory=list)  # rows of (torque, current, voltage)

    def steady(self, skip_s):
        """Rows after the first skip_s seconds, outliers replaced, as an (n, 3) array.

        All three columns are cut at the same rows, so each row still describes
        one instant.
        """
        skip = int(round(skip_s / SAMPLE_PERIOD_S))
        rows = np.asarray(self.samples[skip:], dtype=float).reshape(-1, 3)
        if rows.shape[0] == 0:
            return rows
        return np.column_stack([hampel(rows[:, i])[0] for i in range(3)])


class TestRecord:
    """Raw samples of one test run, split into segments by firmware state."""

    def __init__(self):
        self.segments = []

    def clear(self):
        self.segments = []

    def add(self, state, torque, current, voltage):
        if not self.segments or self.segments[-1].state != state:
            self.segments.append(Segment(state))
        self.segments[-1].samples.append((torque, current, voltage))


# -------------------------------------------------------------------- results
def _mean_std(values):
    """(mean, sample standard deviation). The deviation is None with fewer than 2 values."""
    if not values:
        return None
    mean = float(np.mean(values))
    std = float(np.std(values, ddof=1)) if len(values) > 1 else None
    return mean, std


def fit_kt(points):
    """Least-squares line torque = kt * current + offset through (current, torque) points.

    Returns (kt, r_squared) or None when the current does not vary enough.
    The slope does not move if every torque or every current reading carries
    the same constant error, which is what makes it better than one ratio.
    """
    if len(points) < 3:
        return None
    current, torque = points[:, 0], points[:, 1]
    if current.max() - current.min() < MIN_CURRENT_SPAN_A:
        return None
    kt, offset = np.polyfit(current, torque, 1)
    residual = torque - (kt * current + offset)
    total = torque - torque.mean()
    r_squared = 1.0 - float(residual @ residual) / float(total @ total) if total @ total > 0 else 0.0
    return float(kt), r_squared


def compute_results(record):
    """Turns a TestRecord into the numbers shown in the results list.

    Returns a dict:
      values   key -> (mean, std) or None; std is None when it cannot be computed
      pulls    number of pulls that had a usable plateau
      kt_method "fit", "ratio" or None
      kt_r2    R² of the fit (None unless kt_method == "fit")
      outliers number of plateau readings the Hampel filter replaced. With windows this
               short it also flags a few percent of ordinary noisy samples, which is
               harmless (they move to the local median) but makes the count a rough guide.
    """
    pull_means = []      # one (torque, current, voltage) row per pull
    fit_points = []      # (current, torque) rows, loaded and at rest
    outliers = 0

    for segment in record.segments:
        if segment.state == "PULLING":
            skip_s = PLATEAU_SKIP_S
        elif segment.state in ("STARTING", "COOLDOWN"):
            skip_s = REST_SKIP_S if segment.state == "COOLDOWN" else 0.0
        else:
            continue  # DIRECTION_CHECK moves the servo on purpose; not a steady point

        skip = int(round(skip_s / SAMPLE_PERIOD_S))
        raw = np.asarray(segment.samples[skip:], dtype=float).reshape(-1, 3)
        if raw.shape[0] < MIN_PLATEAU_SAMPLES:
            continue
        steady = segment.steady(skip_s)

        fit_points.append(steady[:, [1, 0]])
        if segment.state == "PULLING":
            pull_means.append(steady.mean(axis=0))
            outliers += int(np.sum(steady != raw))

    values = {key: None for key in
              ("max_torque", "max_current", "test_voltage", "resistance", "kt", "kv", "power")}
    result = {"values": values, "pulls": len(pull_means), "kt_method": None, "kt_r2": None,
              "outliers": outliers}
    if not pull_means:
        return result

    torque = [float(p[0]) for p in pull_means]
    current = [float(p[1]) for p in pull_means]
    voltage = [float(p[2]) for p in pull_means]

    values["max_torque"] = _mean_std(torque)
    values["max_current"] = _mean_std(current)
    values["test_voltage"] = _mean_std(voltage)
    values["power"] = _mean_std([v * i for v, i in zip(voltage, current)])
    # Ratios are undefined without current
    values["resistance"] = _mean_std([v / i for v, i in zip(voltage, current) if i > 0])

    fit = fit_kt(np.vstack(fit_points))
    if fit and fit[0] > 0:
        values["kt"] = (fit[0], None)
        result["kt_method"], result["kt_r2"] = "fit", fit[1]
    else:
        ratios = [t / i for t, i in zip(torque, current) if i > 0]
        values["kt"] = _mean_std(ratios)
        result["kt_method"] = "ratio" if ratios else None

    kt = values["kt"][0] if values["kt"] else None
    if kt and kt > 0:
        # Ideal-motor relation Kv = 60 / (2π·Kt), with Kt in N·m/A
        values["kv"] = (60.0 / (2 * math.pi * kt * KGFCM_TO_NM), None)
    return result
