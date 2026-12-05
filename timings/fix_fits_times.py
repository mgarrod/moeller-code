#!/usr/bin/env python3
"""Correct NINA FITS exposure times for the iKon-L (global shutter + mechanical shutter).

What it does, per frame
-----------------------
1. Reads NINA's DATE-OBS (UTC, PC clock at the "start exposure" call).
2. Interpolates your NTP offset log (from ntp_offset_log.ps1) at that instant.
   ntpq offset = (time server - PC), so a positive offset means the PC was BEHIND: add it.
3. Adds the MEASURED delay from NINA's DATE-OBS to the camera's FIRE output (default 897.22 ms,
   measured with a scope against the GPS PPS). FIRE marks the start of the exposure with the shutter
   already open (the camera opens the shutter before FIRE), so the shutter opening time is already
   inside this number:
                                         start = DATE-OBS + offset + fire_latency
4. mid = start + EXPTIME/2,  end = start + EXPTIME
   (the FIRE pulse is as long as EXPTIME, and the shutter ramps on either side are symmetric).

Header written (to a COPY of each file; originals are never touched)
------------------------------------------------------------------
  DATE-OBS  corrected exposure start = FIRE edge (so tools that add EXPTIME/2 get the right mid-time)
  DATE-NIN  NINA's original DATE-OBS
  DATE-AVG  corrected mid-exposure        MJD-AVG   same, as MJD (UTC)
  DATE-END  corrected end of full-open    MJD-OBS   updated only if already present
  TIMESYS   'UTC'      TIMEUNIT 's'
  TIMRDER   random timing error, s   (NTP jitter + latency scatter, in quadrature; scope SD 8.4 ms, n=5)
  TIMSYER   systematic timing error, s (default 0.010: possible asymmetry of the shutter ramps)
  TIMOFFMS  clock offset applied, ms      TIMLATMS  DATE-OBS -> FIRE latency applied, ms
  TIMQUAL   OK | GAP (nearest log rows too far apart) | NOLOG (no usable log row)

Running it twice is safe: if DATE-NIN already exists it is used as the original.

Usage
-----
  python fix_fits_times.py FRAMES_DIR_OR_FILES... --offsets ntp_offsets.csv --outdir C:\\Users\\CAS\Documents\\N.I.N.A\\2026-12-01\\SNAPSHOT\\timing-corrected
  python fix_fits_times.py frames/ --offsets ntp_offsets.csv --outdir C:\\Users\\CAS\\Documents\\N.I.N.A\\2026-12-01\\SNAPSHOT\\timing-corrected --report report.csv
"""
import argparse
import csv
import glob
import math
import os
import re
from datetime import datetime, timedelta, timezone

from astropy.io import fits

UTC = timezone.utc
FRAC = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?Z?$")


def parse_iso(s):
    """ISO time with any number of fractional digits -> aware UTC datetime (us resolution)."""
    m = FRAC.match(str(s).strip())
    if not m:
        raise ValueError(f"unrecognised time string: {s!r}")
    base, frac = m.groups()
    t = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
    if frac:
        t += timedelta(microseconds=round(float("0." + frac) * 1e6))
    return t


def iso(t, digits=3):
    q = 10 ** (6 - digits)
    t = t + timedelta(microseconds=(-t.microsecond) % q if t.microsecond % q >= q / 2 else -(t.microsecond % q))
    f = t.strftime("%Y-%m-%dT%H:%M:%S")
    us = f"{t.microsecond:06d}"[:digits]
    return f"{f}.{us}" if digits else f


def mjd(t):
    return 40587.0 + t.timestamp() / 86400.0


# ----------------------------------------------------------------------------- offset log
def read_offsets(path):
    """Rows of (epoch_s, offset_ms, jitter_ms). Rows with 'none' / blank offsets are kept as None."""
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            try:
                t = parse_iso(r["utc"]).timestamp()
            except (KeyError, ValueError):
                continue
            try:
                off = float(r["offset_ms"])
                jit = float(r["jitter_ms"]) if r.get("jitter_ms") not in (None, "") else 0.0
            except (ValueError, KeyError, TypeError):
                off = jit = None
            rows.append((t, off, jit))
    rows.sort()
    return rows


def lookup(rows, t, max_gap):
    """Interpolate offset at epoch t. Returns (offset_ms, jitter_ms, quality)."""
    valid = [r for r in rows if r[1] is not None]
    if not valid:
        return 0.0, 0.0, "NOLOG"
    before = [r for r in valid if r[0] <= t]
    after = [r for r in valid if r[0] >= t]
    if before and after:
        a, b = before[-1], after[0]
        gap = b[0] - a[0]
        # a 'none' row (no sync) between the two valid rows also makes the gap suspicious
        lost = any(a[0] < r[0] < b[0] and r[1] is None for r in rows)
        w = 0.0 if gap == 0 else (t - a[0]) / gap
        off = a[1] + w * (b[1] - a[1])
        jit = max(a[2], b[2])
        return off, jit, ("GAP" if (gap > max_gap or lost) else "OK")
    near = before[-1] if before else after[0]
    if abs(near[0] - t) <= max_gap:
        return near[1], near[2], "OK"
    return 0.0, 0.0, "NOLOG"


# ----------------------------------------------------------------------------- main
def collect(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for ext in ("*.fits", "*.fit", "*.fts", "*.FITS", "*.FIT"):
                out += glob.glob(os.path.join(p, ext))
        else:
            out.append(p)
    return sorted(set(out))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="FITS files and/or folders")
    ap.add_argument("--offsets", help="CSV from ntp_offset_log.ps1 (omit for frames with no offset log)")
    ap.add_argument("--const-offset-ms", type=float, default=0.0,
                    help="with no --offsets: constant clock offset to apply, ms (default 0; frames get TIMQUAL=NOLOG)")
    ap.add_argument("--outdir", required=True, help="folder for corrected copies (must differ from inputs)")
    ap.add_argument("--latency-ms", type=float, default=897.22,
                    help="measured delay from NINA DATE-OBS to the FIRE rising edge, ms (default 897.22)")
    ap.add_argument("--latency-scatter-ms", type=float, default=10.0,
                    help="random scatter (1 sigma) of that latency, ms. Measured SD was 8.4 ms from 5 frames; "
                         "default 10 rounds up because 5 frames is a small sample")
    ap.add_argument("--sys-err-ms", type=float, default=10.0,
                    help="systematic timing error to record in TIMSYER, ms (default 10)")
    ap.add_argument("--max-gap-s", type=float, default=180.0,
                    help="largest allowed gap between log rows around a frame, s (default 180)")
    ap.add_argument("--report", help="write a CSV report of every frame")
    a = ap.parse_args()

    files = collect(a.inputs)
    if not files:
        raise SystemExit("no FITS files found")
    os.makedirs(a.outdir, exist_ok=True)
    for f in files:
        if os.path.abspath(os.path.dirname(f)) == os.path.abspath(a.outdir):
            raise SystemExit("--outdir must be a different folder from the inputs (originals are never overwritten)")

    offs = read_offsets(a.offsets) if a.offsets else []
    if a.offsets and not offs:
        raise SystemExit(f"no usable rows in {a.offsets}")

    report = []
    for f in files:
        hdul = fits.open(f, memmap=False)  # read-only: the original is never modified
        h = hdul[0].header
        exptime = float(h.get("EXPTIME", h.get("EXPOSURE", 0.0)))
        original = h.get("DATE-NIN") or h["DATE-OBS"]
        t_nina = parse_iso(original)
        if offs:
            off_ms, jit_ms, qual = lookup(offs, t_nina.timestamp(), a.max_gap_s)
        else:
            off_ms, jit_ms, qual = a.const_offset_ms, 0.0, "NOLOG"

        t_start = t_nina + timedelta(milliseconds=off_ms + a.latency_ms)
        t_mid = t_start + timedelta(seconds=exptime / 2)
        t_end = t_start + timedelta(seconds=exptime)

        rder = math.sqrt(jit_ms ** 2 + a.latency_scatter_ms ** 2) / 1000.0
        h["DATE-NIN"] = (original, "NINA original DATE-OBS (UTC)")
        h["DATE-OBS"] = (iso(t_start), "corrected start = FIRE edge (UTC)")
        h["DATE-AVG"] = (iso(t_mid), "corrected mid-exposure (UTC)")
        h["DATE-END"] = (iso(t_end), "corrected end of full-open (UTC)")
        h["MJD-AVG"] = (round(mjd(t_mid), 10), "mid-exposure, MJD (UTC)")
        if "MJD-OBS" in h:
            h["MJD-OBS"] = round(mjd(t_start), 10)
        h["TIMESYS"] = ("UTC", "time scale")
        h["TIMEUNIT"] = ("s", "time unit for TIMRDER/TIMSYER")
        h["TIMRDER"] = (round(rder, 4), "random timing error, s")
        h["TIMSYER"] = (round(a.sys_err_ms / 1000.0, 4), "systematic timing error, s")
        h["TIMOFFMS"] = (round(off_ms, 3), "NTP clock offset applied (server-PC), ms")
        h["TIMLATMS"] = (a.latency_ms, "DATE-OBS to FIRE latency applied, ms")
        h["TIMQUAL"] = (qual, "OK|GAP|NOLOG")
        h.add_history("Times corrected by fix_fits_times.py; see DATE-NIN for the original DATE-OBS")

        dest = os.path.join(a.outdir, os.path.basename(f))
        hdul.writeto(dest, overwrite=True)
        hdul.close()
        report.append(dict(file=os.path.basename(f), date_nin=original, date_obs=iso(t_start),
                           date_avg=iso(t_mid), date_end=iso(t_end), offset_ms=round(off_ms, 3),
                           jitter_ms=round(jit_ms, 3), exptime=exptime, quality=qual))

    print(f"{len(report)} frame(s) written to {a.outdir}")
    bad = [r for r in report if r["quality"] != "OK"]
    for r in report:
        print(f"  {r['file']}: offset {r['offset_ms']:+.3f} ms, mid {r['date_avg']}, {r['quality']}")
    if bad:
        print(f"WARNING: {len(bad)} frame(s) not 'OK' (see TIMQUAL).")
    if a.report:
        with open(a.report, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(report[0]))
            w.writeheader()
            w.writerows(report)
        print(f"report: {a.report}")


if __name__ == "__main__":
    main()
