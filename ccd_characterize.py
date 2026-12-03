#!/usr/bin/env python3
"""
CCD characterization: gain (e-/ADU), read noise (e- rms), dark current (e-/pix/s).

Methods
-------
Gain       : Janesick photon-transfer on flat pairs, using difference images
             g = [(F1 + F2) - (B1 + B2)] / [var(F1 - F2) - var(B1 - B2)]
             (F2 is scaled to F1's level before differencing to cancel small
             lamp drifts). Reported as the median over all flat pairs, plus a
             photon-transfer-curve slope fit if the flats span several levels.
Read noise : RN = g * sigma(B1 - B2) / sqrt(2), median over all bias pairs.
Dark       : bias-subtract each dark with the master bias, median-combine,
             D = g * mean(master_dark) / t_exp.

Usage
-----
    python ccd_characterize.py
    python ccd_characterize.py "C:\\path\\to\\calibration\\2026-10-28" --box 400 --plot

Requires: numpy, astropy  (matplotlib optional, for --plot)
    pip install numpy astropy matplotlib
"""

import argparse
import glob
import os
import sys

import numpy as np
from astropy.io import fits

try:
    from astropy.stats import sigma_clipped_stats
except ImportError:  # very old astropy
    sigma_clipped_stats = None

DEFAULT_BASE = r"C:\Users\mgarr\Downloads\calibration\2026-10-28"
FITS_EXT = ("*.fits", "*.fit", "*.fts", "*.FITS", "*.FIT", "*.FTS")
EXPTIME_KEYS = ("EXPTIME", "EXPOSURE", "EXP_TIME", "ITIME")
# Header keys worth checking for consistency across all frames
CHECK_KEYS = ("PREAMP", "PREAMPG", "GAIN", "EGAIN", "READTIME", "HSSPEED",
              "VSSPEED", "READMODE", "CCD-TEMP", "CCDTEMP", "TEMP", "SET-TEMP",
              "XBINNING", "YBINNING", "HBIN", "VBIN", "INSTRUME", "SERNO",
              "SERIALNO")


# --------------------------------------------------------------------------- #
# I/O
# --------------------------------------------------------------------------- #
def find_subdir(base, name):
    """Find a subfolder case-insensitively (e.g. 'flats', 'FLATS', 'Flat')."""
    wanted = name.lower().rstrip("s")
    for entry in os.listdir(base):
        full = os.path.join(base, entry)
        if os.path.isdir(full) and entry.lower().rstrip("s") == wanted:
            return full
    sys.exit(f"ERROR: no '{name}' folder found in {base}")


def list_fits(folder):
    files = set()
    for pat in FITS_EXT:
        files.update(glob.glob(os.path.join(folder, pat)))
    files = sorted(files)
    if not files:
        sys.exit(f"ERROR: no FITS files in {folder}")
    return files


def get_exptime(hdr):
    for k in EXPTIME_KEYS:
        if k in hdr:
            try:
                return float(hdr[k])
            except (TypeError, ValueError):
                pass
    return None


def get_binning(hdr):
    """Binning (bx, by) from common header keywords, or None if not present."""
    for kx, ky in (("XBINNING", "YBINNING"), ("HBIN", "VBIN"), ("BINX", "BINY")):
        if kx in hdr and ky in hdr:
            try:
                return int(hdr[kx]), int(hdr[ky])
            except (TypeError, ValueError):
                pass
    return None


def load_frames(files, region):
    """Return list of (name, 2-D float array cropped to region, header).
    Multi-frame cubes (3-D) are split into individual frames."""
    frames = []
    for f in files:
        with fits.open(f) as hdul:
            hdu = next((h for h in hdul if h.data is not None), None)
            if hdu is None:
                print(f"  warning: no image data in {os.path.basename(f)}, skipped")
                continue
            data = np.asarray(hdu.data, dtype=np.float64)
            hdr = hdu.header
        name = os.path.basename(f)
        if data.ndim == 2:
            frames.append((name, data, hdr))
        elif data.ndim == 3:
            for i, plane in enumerate(data):
                frames.append((f"{name}[{i}]", plane, hdr))
        else:
            print(f"  warning: unexpected shape {data.shape} in {name}, skipped")
    if not frames:
        sys.exit("ERROR: no usable frames")
    shape = frames[0][1].shape
    region_slice = make_region(shape, region)
    out = []
    for name, d, h in frames:
        if d.shape != shape:
            sys.exit(f"ERROR: {name} has shape {d.shape}, expected {shape}")
        out.append((name, d[region_slice], h))
    return out, shape, region_slice


def make_region(shape, box):
    ny, nx = shape
    box = min(box, ny, nx)
    y0, x0 = (ny - box) // 2, (nx - box) // 2
    return np.s_[y0:y0 + box, x0:x0 + box]


# --------------------------------------------------------------------------- #
# Statistics helpers
# --------------------------------------------------------------------------- #
def clipped(arr, sigma=4.0):
    """Sigma-clipped (mean, median, std) — rejects hot pixels / cosmic rays."""
    if sigma_clipped_stats is not None:
        return sigma_clipped_stats(arr, sigma=sigma, maxiters=5)
    a = arr.ravel()
    for _ in range(5):
        m, s = a.mean(), a.std()
        keep = np.abs(a - m) < sigma * s
        if keep.all():
            break
        a = a[keep]
    return a.mean(), np.median(a), a.std()


def check_headers(label, frames):
    """Warn if pre-amp, speed, temperature, binning etc. differ between frames."""
    print(f"  header check ({label}):")
    found = False
    for k in CHECK_KEYS:
        vals = [h.get(k) for _, _, h in frames if k in h]
        if not vals:
            continue
        found = True
        uniq = sorted({str(v) for v in vals})
        note = ""
        if k in ("GAIN", "PREAMP", "PREAMPG"):
            note = "   (camera gain setting, not the measured e-/ADU)"
        if len(uniq) == 1:
            print(f"    {k:9s} = {uniq[0]}{note}")
        else:
            # temperatures drift slightly; only flag big spreads
            try:
                fv = np.array(vals, dtype=float)
                spread = fv.max() - fv.min()
                flag = "  <-- CHECK" if spread > 1.0 or "TEMP" not in k else ""
                print(f"    {k:9s} ranges {fv.min():g} .. {fv.max():g}{flag}")
            except (TypeError, ValueError):
                print(f"    {k:9s} differs: {uniq}  <-- CHECK")
    if not found:
        print("    (no pre-amp / speed / temperature keywords found)")


def pairs(seq):
    """Consecutive non-overlapping pairs: (0,1), (2,3), ..."""
    return [(seq[i], seq[i + 1]) for i in range(0, len(seq) - 1, 2)]


# --------------------------------------------------------------------------- #
# Main analysis
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("base", nargs="?", default=DEFAULT_BASE,
                    help="folder containing bias/, flats/, dark/")
    ap.add_argument("--box", type=int, default=400,
                    help="side of central analysis box in pixels (default 400)")
    ap.add_argument("--bin", type=int, nargs=2, metavar=("BX", "BY"),
                    help="binning, if not in the FITS headers (e.g. --bin 2 2)")
    ap.add_argument("--saturation", type=float, default=None,
                    help="ADC saturation level in ADU (default: from BITPIX, "
                         "65535 for 16-bit)")
    ap.add_argument("--plot", action="store_true",
                    help="save a photon-transfer-curve plot (needs matplotlib)")
    args = ap.parse_args()

    base = args.base
    if not os.path.isdir(base):
        sys.exit(f"ERROR: folder not found: {base}")

    flat_dir = find_subdir(base, "flats")
    bias_dir = find_subdir(base, "bias")
    dark_dir = find_subdir(base, "dark")

    print(f"Calibration folder: {base}")
    print(f"Analysis region   : central {args.box} x {args.box} px\n")

    # ---------------- load ----------------
    print("Loading frames ...")
    biases, shape, reg = load_frames(list_fits(bias_dir), args.box)
    flats, fshape, _ = load_frames(list_fits(flat_dir), args.box)
    darks, dshape, _ = load_frames(list_fits(dark_dir), args.box)

    # All three sets must share image size and binning, or bias subtraction is wrong
    if len({shape, fshape, dshape}) > 1:
        sys.exit(f"ERROR: image size differs between sets: bias {shape}, "
                 f"flats {fshape}, darks {dshape}")
    if args.bin:
        bx, by = args.bin
        bin_src = "from --bin"
    else:
        hb = get_binning(biases[0][2])
        bx, by = hb if hb else (1, 1)
        bin_src = "from header" if hb else "not in header, assumed; use --bin"

    hdr0 = flats[0][2]
    if args.saturation:
        sat = args.saturation
    else:
        bitpix = abs(int(hdr0.get("BITPIX", 16)))
        sat = 2.0 ** min(bitpix, 16) - 1      # float/32-bit files: assume 16-bit ADC
    print(f"  image {shape[1]} x {shape[0]} px, binning {bx}x{by} ({bin_src}), "
          f"saturation {sat:g} ADU | "
          f"{len(biases)} bias, {len(flats)} flat, {len(darks)} dark frames\n")
    for label, fr in (("bias", biases), ("flats", flats), ("darks", darks)):
        check_headers(label, fr)
    print()

    # ---------------- bias ----------------
    bias_stack = np.array([d for _, d, _ in biases])
    master_bias = np.median(bias_stack, axis=0)
    bias_means = np.array([clipped(d)[0] for d in bias_stack])
    bias_level = clipped(master_bias)[0]

    bias_diff_var = []
    for (_, b1, _), (_, b2, _) in pairs(biases):
        bias_diff_var.append(clipped(b1 - b2)[2] ** 2)
    bias_diff_var = np.array(bias_diff_var)
    var_bdiff = np.median(bias_diff_var)          # var(B1 - B2), ADU^2
    rn_adu = np.sqrt(var_bdiff / 2.0)

    drift = bias_means.max() - bias_means.min()
    print("BIAS")
    print(f"  bias level            : {bias_level:9.2f} ADU")
    print(f"  bias drift (min-max)  : {drift:9.2f} ADU across {len(biases)} frames")
    print(f"  read noise            : {rn_adu:9.3f} ADU  "
          f"(from {len(bias_diff_var)} bias pairs)\n")

    # ---------------- gain (photon transfer) ----------------
    # Group flats by exposure time, keep file order within each group
    groups = {}
    for name, d, h in flats:
        t = get_exptime(h)
        groups.setdefault(t, []).append((name, d))

    print("FLATS / GAIN")
    print(f"  {'pair':40s} {'signal ADU':>11s} {'var(diff)':>11s} {'gain e-/ADU':>12s}")
    gains, sig_pts, var_pts = [], [], []
    for t in sorted(groups, key=lambda x: (x is None, x)):
        grp = groups[t]
        if len(grp) % 2:
            print(f"  (exp {t}s: odd number of flats, last one "
                  f"'{grp[-1][0]}' unused)")
        for (n1, f1), (n2, f2) in pairs(grp):
            s1 = clipped(f1 - master_bias)[0]
            s2 = clipped(f2 - master_bias)[0]
            raw_peak = max(np.percentile(f1, 99.9), np.percentile(f2, 99.9))
            flag = ""
            if raw_peak > 0.9 * sat:
                flag = "  SATURATED? skipped"
            elif abs(s1 - s2) / max(s1, s2) > 0.05:
                flag = "  (>5% level mismatch)"
            if s1 <= 0 or s2 <= 0:
                flag = "  no signal, skipped"
            label = f"{n1} / {n2}"[:40]
            if "skipped" in flag:
                print(f"  {label:40s} {'':>11s} {'':>11s} {'':>12s}{flag}")
                continue
            # scale F2 to F1 level, then difference (cancels flat-field PRNU)
            diff = (f1 - master_bias) - (f2 - master_bias) * (s1 / s2)
            var_diff = clipped(diff)[2] ** 2
            denom = var_diff - var_bdiff
            if denom <= 0:
                print(f"  {label:40s} {s1+s2:11.1f} {var_diff:11.2f} "
                      f"{'n/a':>12s}  (signal too low)")
                continue
            g = (s1 + s2) / denom        # (F1+F2) - (B1+B2), bias already removed
            gains.append(g)
            sig_pts.append((s1 + s2) / 2.0)
            var_pts.append(denom / 2.0)  # shot-noise variance per frame
            print(f"  {label:40s} {s1+s2:11.1f} {var_diff:11.2f} {g:12.4f}{flag}")

    if not gains:
        sys.exit("ERROR: no usable flat pairs — check flat exposure levels")
    gains = np.array(gains)
    gain = float(np.median(gains))
    gain_err = float(1.2533 * gains.std(ddof=1) / np.sqrt(len(gains))) \
        if len(gains) > 1 else float("nan")

    # Photon-transfer slope fit (var = signal / g) if levels span > 2x
    sig_pts, var_pts = np.array(sig_pts), np.array(var_pts)
    ptc_gain = None
    if len(sig_pts) >= 3 and sig_pts.max() / sig_pts.min() > 2:
        slope = np.sum(sig_pts * var_pts) / np.sum(sig_pts ** 2)  # fit through origin
        ptc_gain = 1.0 / slope

    print(f"\n  gain (median of {len(gains)} pairs): {gain:.4f} "
          f"± {gain_err:.4f} e-/ADU")
    if ptc_gain:
        print(f"  gain (PTC slope fit)       : {ptc_gain:.4f} e-/ADU")
    print()

    # ---------------- dark ----------------
    exps = [get_exptime(h) for _, _, h in darks]
    if any(e is None for e in exps):
        sys.exit("ERROR: could not read exposure time from dark headers")
    if len(set(exps)) > 1:
        print(f"  warning: darks have mixed exposure times {sorted(set(exps))}; "
              "using each frame's own time")
    dark_rates = np.array([clipped(d - master_bias)[0] / t
                           for (_, d, _), t in zip(darks, exps)])  # ADU/pix/s
    dark_stack = np.array([(d - master_bias) / t for (_, d, _), t in zip(darks, exps)])
    master_dark = np.median(dark_stack, axis=0)                   # cosmic-ray reject
    dark_adu_s = clipped(master_dark)[0]
    dark_err_adu_s = dark_rates.std(ddof=1) / np.sqrt(len(dark_rates)) \
        if len(dark_rates) > 1 else float("nan")

    print("DARK")
    print(f"  {len(darks)} frames, exposure {exps[0]:g} s")
    for (n, _, _), r in zip(darks, dark_rates):
        print(f"    {n:40s} {r * exps[0]:+8.3f} ADU above bias")
    print(f"  dark signal (master)  : {dark_adu_s * exps[0]:+.4f} ADU per {exps[0]:g} s\n")

    # ---------------- results ----------------
    rn_e = gain * rn_adu
    dark_e = gain * dark_adu_s
    dark_e_err = gain * dark_err_adu_s

    print("=" * 62)
    print("RESULTS")
    print("=" * 62)
    print(f"  Gain         : {gain:.3f} ± {gain_err:.3f} e-/ADU")
    print(f"  Read noise   : {rn_e:.2f} e- rms   ({rn_adu:.2f} ADU)")
    print(f"  Dark current : {dark_e:.5f} ± {dark_e_err:.5f} e-/pix/s")
    nb = bx * by
    if nb > 1:
        print(f"  (binning {bx}x{by}: values above are per binned pixel)")
        print(f"  Dark current : {dark_e / nb:.5f} ± {dark_e_err / nb:.5f} "
              f"e-/physical pix/s")
        print(f"  Read noise / gain are per read and not divided by binning.")
    print("=" * 62)

    # ---------------- sanity notes ----------------
    notes = []
    if dark_e_err == dark_e_err and abs(dark_e) < 2 * dark_e_err:
        notes.append(f"Dark current is not significantly above zero; quote it as "
                     f"< {abs(dark_e) + 2 * dark_e_err:.5f} e-/pix/s (2-sigma upper "
                     f"limit). Longer darks (e.g. 900-1800 s) would measure it.")
    if dark_e < 0:
        notes.append("Negative dark: bias level likely drifted between the bias and "
                     "dark sessions. Take biases interleaved with the darks.")
    if drift > 2 * rn_adu:
        notes.append(f"Bias level drifted {drift:.1f} ADU — larger than the read "
                     "noise. This directly biases a short-dark measurement.")
    if len(gains) > 1 and gains.std(ddof=1) / gain > 0.1:
        notes.append("Gain scatter between pairs is >10%; check lamp stability "
                     "and that pairs really share the same exposure.")
    if ptc_gain and abs(ptc_gain - gain) / gain > 0.1:
        notes.append("PTC-fit gain differs from pair median by >10%; look at the "
                     "plot (--plot) for non-linearity at high signal.")
    if notes:
        print("\nNotes:")
        for n in notes:
            print(f"  - {n}")

    # ---------------- optional plot ----------------
    if args.plot:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            fig, ax = plt.subplots(figsize=(6, 4.5))
            ax.loglog(sig_pts, var_pts, "o", label="flat pairs")
            xs = np.logspace(np.log10(sig_pts.min() * 0.8),
                             np.log10(sig_pts.max() * 1.2), 50)
            ax.loglog(xs, xs / gain, "-", label=f"g = {gain:.3f} e-/ADU")
            ax.set_xlabel("mean signal (ADU, bias-subtracted)")
            ax.set_ylabel("shot-noise variance (ADU²)")
            ax.set_title("Photon transfer curve")
            ax.legend()
            ax.grid(True, which="both", alpha=0.3)
            out = os.path.join(base, "photon_transfer_curve.png")
            fig.tight_layout()
            fig.savefig(out, dpi=120)
            print(f"\nPTC plot saved to {out}")
        except ImportError:
            print("\n(matplotlib not installed; skipping plot)")


if __name__ == "__main__":
    main()
