# ccd_characterize.py

Measures three basic specifications of any CCD or CMOS camera from FITS calibration frames:

| Quantity | Unit | Method |
|---|---|---|
| **Gain** | e⁻/ADU | Janesick photon-transfer method on pairs of flats |
| **Read noise** | e⁻ rms | Standard deviation of bias-pair differences |
| **Dark current** | e⁻/pixel/s | Bias-subtracted, median-combined darks |

The script is camera-agnostic. It measures everything from the pixel data and never uses the gain value written in the FITS header.

---

## Requirements

- Python 3.8+
- `numpy`, `astropy`
- `matplotlib` (optional, only for `--plot`)

```
pip install numpy astropy matplotlib
```

---

## Subs needed

You need **three types** of calibration frames. Take all of them in one session, with the **same gain setting, readout speed, binning and sensor temperature**.

| Type | Folder | Script minimum | Recommended | How to take them |
|---|---|---|---|---|
| **Bias** | `bias/` | 2 | 20–50 | Shortest possible exposure, shutter closed / camera capped |
| **Flats** | `flats/` | 2 (one pair at the same exposure) | 10–16 (pairs at 5–8 light levels) | Even illumination, ~10–70 % of full scale, never saturated |
| **Darks** | `dark/` | 1 (2 for an error bar) | 5–10 | Shutter closed, cooled and stabilised, long exposure |

### Bias
- Read noise comes from consecutive pairs (1–2, 3–4, …), so more frames give a steadier median.
- The same frames are median-combined into a master bias, which is subtracted from the flats and darks.

### Flats
- Flats are used in **pairs with identical exposure times**. The script groups them by the header exposure time and pairs them in file order within each group.
- Take an **even number at each exposure**. An odd frame left over in a group is skipped.
- One pair is enough to measure the gain.
- Several pairs at different light levels (for example 1, 2, 5, 10, 20, 40 s) let the script also fit a photon-transfer curve, which confirms the gain and shows non-linearity.
- Pairs whose peak is above 90 % of saturation are skipped automatically.

### Darks
- At least 3 frames are needed for the median combine to reject cosmic rays.
- With deeply cooled cameras the dark signal is tiny, so **exposure length matters more than frame count**. 60 s darks may give only an upper limit; 900–1800 s darks give a real measurement.
- If all darks share one exposure time, the script uses that time. If they differ, it uses each frame's own time.

---

## Folder layout

Point the script at a folder containing three subfolders:

```
2026-10-28/
├── bias/    *.fits
├── flats/   *.fits
└── dark/    *.fits
```

- Folder names are case-insensitive, and a trailing "s" is optional (`flat`, `flats`, `dark`, `darks`, `bias` all work, as do uppercase versions). Note that `biases` is **not** recognised; use `bias`.
- Accepted extensions: `.fits`, `.fit`, `.fts` (any case).
- 3-D FITS cubes are split into individual frames.
- Every frame in all three folders must have the same image size.

---

## Usage

```
python ccd_characterize.py [FOLDER] [--box N] [--bin BX BY] [--saturation ADU] [--plot]
```

| Option | Default | Meaning |
|---|---|---|
| `FOLDER` | `C:\Users\mgarr\Downloads\calibration\2026-10-28` | Folder holding `bias/`, `flats/`, `dark/` |
| `--box N` | 400 | Side of the central square (pixels) used for statistics |
| `--bin BX BY` | from header, else 1 1 | Binning, if not written in the FITS headers |
| `--saturation ADU` | from `BITPIX` (65535 for 16-bit) | ADC saturation level, e.g. `16383` for a 14-bit camera |
| `--plot` | off | Save `photon_transfer_curve.png` in the calibration folder |

Examples:

```
python ccd_characterize.py
python ccd_characterize.py "D:\cal\cameraB" --plot
python ccd_characterize.py "D:\cal\cmos" --bin 2 2 --saturation 4095
```

---

## Methods

All statistics are sigma-clipped (4σ) within the central box, which rejects hot pixels and cosmic rays.

**Gain**

    g = [(F̄1 + F̄2) − (B̄1 + B̄2)] / [σ²(F1 − F2) − σ²(B1 − B2)]

- Before differencing, F2 is scaled to F1's level so that small lamp drifts cancel.
- The reported gain is the median over all flat pairs.
- If the pairs span more than a factor of 2 in signal, a photon-transfer slope fit is also reported.

**Read noise**

    RN = g × σ(B1 − B2) / √2

The value is the median over all bias pairs.

**Dark current**

    D = g × mean(master dark − master bias) / t

- If D is not significantly above zero, the script quotes a 2σ upper limit instead.

---

## Binning

Binning is read from `XBINNING`/`YBINNING`, `HBIN`/`VBIN` or `BINX`/`BINY`. If none of these is present, it is taken from `--bin`, or assumed to be 1×1 otherwise.

- Gain and read noise are reported **per read (per binned pixel)** and are not adjusted.
- Dark current is reported per binned pixel and, when binned, also **per physical pixel** (divided by BX × BY).
- The per-physical-pixel value assumes the camera **sums** binned pixels, as CCD on-chip binning and most software do. If a camera's driver **averages** them, use the per-binned-pixel value.

---

## Output

The script prints:
1. Frame counts, image size, binning and saturation level.
2. A header check listing gain setting, readout speed, temperature and binning keywords, flagging any that differ between frames.
3. Bias level, bias drift and read noise in ADU.
4. A table of per-pair gains, with the median and the PTC fit.
5. Per-frame dark levels.
6. A **RESULTS** block with gain, read noise and dark current.
7. Notes on anything suspicious: bias drift larger than read noise, gain scatter over 10 %, a negative or insignificant dark, or a PTC fit that disagrees with the pair median.

A header value such as `GAIN = 1` is the camera's **gain setting** (for some drivers an index, e.g. 1 = 2× pre-amp). It is shown for reference only and is not the measured e⁻/ADU.

---

## Tips

- Let the sensor temperature stabilise before taking darks, and take biases in the same session as the darks. Bias drift between sessions shows up directly in short-dark results.
- Keep the flat source stable. A flickering lamp inflates the variance and lowers the measured gain.
- Re-run for each gain setting and readout speed you use, because gain and read noise change with both.
