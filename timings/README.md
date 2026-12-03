# timings

Tools for getting accurate UTC exposure times into the FITS headers of images taken with NINA and the Andor iKon-L at the Moeller Observatory 1 m telescope.

The timestamp NINA writes (`DATE-OBS`) has two errors:

1. **PC clock error.** The PC clock can be off by up to seconds when it isn't disciplined.
2. **Start latency.** NINA stamps the time when it issues "start exposure", but the camera actually starts later.

This folder fixes both. A Raspberry Pi GPS time server keeps the PC clock on GPS time, a logger records the remaining clock offset while you observe, and a Python script rewrites each frame's times using that log and the measured camera latency.

```
 GPS antenna ──► Pi + GPS HAT ──NTP──► NINA PC ──► FITS frames
                 (chrony, PPS)         (ntpd)         │
                                         │            ▼
                         ntp_offset_log.ps1 ──► fix_fits_times.py ──► corrected copies
                         (offset CSV, 1/min)
```

---

## Files

| File | Runs on | Purpose |
|---|---|---|
| `Pi_GPS_Time_Server_Guide.pdf` | — | Parts list and setup guide for the Raspberry Pi GPS (PPS) time server, the PC NTP client, and the error budget |
| `ntp.conf` | NINA PC | NTP configuration for Meinberg NTP on Windows, with the Pi as the only time source |
| `ntp_offset_log.ps1` | NINA PC | PowerShell logger that records the NTP offset to the Pi once a minute |
| `start_ntp_offset_log.bat` | NINA PC | Double-click launcher for the logger |
| `fix_fits_times.py` | any PC | Writes corrected copies of FITS frames with true exposure start, mid and end times |

---

## 1. GPS time server (Raspberry Pi)

Build and configure the Pi by following `Pi_GPS_Time_Server_Guide.pdf`. In brief:

- A Raspberry Pi 4 with an Uputronics GPS/RTC board and an active GPS antenna with a clear view of the sky.
- `gpsd` reads NMEA and PPS from the GPS. `chrony` disciplines the Pi clock to PPS and serves NTP to the observatory LAN.
- Use a wired Ethernet connection and a fixed IP. In this setup the Pi is at `10.9.2.228`.

Useful checks on the Pi:

```
cgps -s                 # GPS fix and satellites
chronyc sources -v      # PPS should be marked '*' (selected)
chronyc tracking        # reference ID and RMS offset
```

A Pi with no GPS fix drifts. Don't trust its time until PPS is selected again.

---

## 2. NINA PC: NTP client (`ntp.conf`)

1. Install Meinberg NTP for Windows. This provides `ntpd` and `ntpq`.
2. Copy `ntp.conf` to `C:\Program Files (x86)\NTP\etc\ntp.conf`. Edit it in Notepad run as Administrator.
3. The key line points the PC only at the Pi and polls every 16–64 s:
   ```
   server 10.9.2.228 iburst minpoll 4 maxpoll 6 prefer
   ```
   The internet pool servers are commented out. Change the IP if the Pi's address changes.
4. Restart the service and check it:
   ```
   net stop ntp
   net start ntp
   ntpq -p                 # Pi marked '*'; 'offset' column is in ms
   w32tm /stripchart /computer:10.9.2.228 /samples:10 /dataonly
   ```
5. Allow UDP port 123 through the PC firewall.

---

## 3. During observing: log the clock offset

Double-click **`start_ntp_offset_log.bat`**, or run the script directly:

```
powershell -NoProfile -ExecutionPolicy Bypass -File ntp_offset_log.ps1
```

- Keep the `.bat` in the same folder as `ntp_offset_log.ps1`.
- `ntpq` must be on the PATH. The launcher warns you if it isn't.
- The logger appends one row a minute until you close the window or press Ctrl+C.
- Start it before the first science frame and leave it running all night.

**Output:** `C:\Users\CAS\moeller-code\timings\offet-logs\ntp_offsets.csv`. The folder is created if it doesn't exist. To change the location, edit `$out` at the top of the `.ps1`.

| Column | Meaning |
|---|---|
| `utc` | Time of the reading (ISO 8601, UTC) |
| `remote` | Selected NTP server (`none` = no server selected at that moment) |
| `stratum` | Server stratum |
| `reach` | Reachability register (octal; `377` = last 8 polls answered) |
| `delay_ms` | Round-trip delay to the server |
| `offset_ms` | **Server − PC.** Positive means the PC clock is behind |
| `jitter_ms` | Offset jitter |

Keep the CSV with that night's data. `fix_fits_times.py` needs it.

---

## 4. After observing: correct the FITS times (`fix_fits_times.py`)

### Requirements

```
pip install astropy
```

### What it computes

For each frame:

```
start = DATE-OBS(NINA) + clock offset + FIRE latency
mid   = start + EXPTIME / 2
end   = start + EXPTIME
```

- **Clock offset** is interpolated from the offset log at the frame's `DATE-OBS`. Because the log records server − PC, the offset is added.
- **FIRE latency** is the measured delay from NINA's `DATE-OBS` to the rising edge of the camera's FIRE output, timed with an oscilloscope against GPS PPS. The default is 897.22 ms (SD 8.4 ms, n = 5).
  - FIRE goes high once the mechanical shutter is already open, so the shutter opening time is included in this figure.
  - The FIRE pulse lasts EXPTIME, and the shutter ramps on either side are treated as symmetric.

### Usage

```
python fix_fits_times.py INPUTS... --outdir OUTDIR [--offsets ntp_offsets.csv] [options]
```

`INPUTS` can be FITS files, folders, or both. Folders are scanned for `.fits`, `.fit` and `.fts` files.

Examples:

```
python fix_fits_times.py "C:\Users\CAS\Documents\N.I.N.A\2026-12-01\SNAPSHOT" ^
    --offsets "C:\Users\CAS\moeller-code\timings\offet-logs\ntp_offsets.csv" ^
    --outdir  "C:\Users\CAS\Documents\N.I.N.A\2026-12-01\SNAPSHOT\fixed" ^
    --report  report.csv

# No offset log for this night: apply a constant offset (frames are flagged NOLOG)
python fix_fits_times.py frames\ --outdir frames\fixed --const-offset-ms 0.4
```

| Option | Default | Meaning |
|---|---|---|
| `--outdir` | *required* | Folder for the corrected copies. Must differ from the input folder |
| `--offsets` | none | Offset CSV from `ntp_offset_log.ps1` |
| `--const-offset-ms` | 0 | Constant clock offset to use when there is no `--offsets` log |
| `--latency-ms` | 897.22 | `DATE-OBS` → FIRE delay, ms |
| `--latency-scatter-ms` | 10 | 1σ scatter of that delay, ms. This rounds up the measured 8.4 ms because the sample was small |
| `--sys-err-ms` | 30 | Systematic error to record, ms. Allows for possible asymmetry of the shutter ramps |
| `--max-gap-s` | 180 | Largest gap allowed between log rows around a frame before it is flagged |
| `--report` | none | Write a CSV summarising every frame |

### Header keywords written

Originals are never modified. Corrected copies are written to `--outdir`.

| Keyword | Content |
|---|---|
| `DATE-OBS` | Corrected exposure start (FIRE edge), UTC |
| `DATE-NIN` | NINA's original `DATE-OBS` |
| `DATE-AVG` / `MJD-AVG` | Corrected mid-exposure, UTC / MJD |
| `DATE-END` | Corrected end of exposure |
| `MJD-OBS` | Corrected start as MJD. Updated only if the keyword already exists |
| `TIMESYS`, `TIMEUNIT` | `UTC`, `s` |
| `TIMRDER` | Random timing error, s: NTP jitter and latency scatter added in quadrature |
| `TIMSYER` | Systematic timing error, s |
| `TIMOFFMS` | Clock offset applied, ms |
| `TIMLATMS` | Latency applied, ms |
| `TIMQUAL` | Quality flag (see below) |
| `HISTORY` | Note that the times were corrected |

**`TIMQUAL` values:**

- **`OK`**: logged offsets bracket the frame within `--max-gap-s`.
- **`GAP`**: the surrounding log rows are too far apart, or the PC lost sync (`none` rows) between them.
- **`NOLOG`**: there was no usable log row near the frame, or no log was given. The offset applied is 0 or `--const-offset-ms`.

The script prints each frame's offset, mid-time and flag, and warns about any frame that isn't `OK`.

Running it again on already-corrected files is safe. If `DATE-NIN` exists, it is used as the original time, so corrections are never applied twice.

### Using the results

- For photometry, use **`DATE-AVG`** (or `MJD-AVG`) as the frame time. Tools that compute `DATE-OBS + EXPTIME/2` also get the right answer, because `DATE-OBS` is now the true start.
- Quote the timing uncertainty from `TIMRDER` and `TIMSYER` when you submit data, for example to the AAVSO or ETD.

---

## Notes

- The latency (897.22 ms) was measured for the iKon-L under NINA on this PC. Re-measure it, and pass `--latency-ms`, if the camera, driver, NINA version, readout mode or PC changes.
- The PDF guide was written with the Andor Marana (rolling shutter) in mind. Its rolling-shutter skew section doesn't apply to the iKon-L, which is a CCD with a mechanical shutter.
- `ntp_offset_log.ps1` is marked "untested" in its header. Check that the first few rows of the CSV look sensible on the first night.
