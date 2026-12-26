# CANVAS add-ons for COSMOS

Two Kalico plugins and an optional cleaning macro for the **Elegoo Centauri Carbon with the CANVAS multicolor unit** running **COSMOS (OpenCentauri)** with AFC.

Tested on COSMOS 26.11.0 (Kalico + AFC), CC1 + CANVAS, PLA and PETG, multicolor prints with up to 27 tool changes and single-color prints of 4+ hours.

*Italian version: [README.it.md](README.it.md)*

## 1. tangle_assist: push instead of pause

Stock behaviour: the tangle switch in the toolhead pauses the print as soon as it trips. While printing, the CANVAS lane motors are off, so the extruder has to pull the filament through the lane gearbox. The tension trips the switch often, which causes false pauses and under-extrusion.

With the plugin, when the switch trips:

1. the motor of the active lane pushes the filament forward (default 50 mm/s);
2. as soon as the switch releases, the motor stops and the print continues;
3. only if the switch is still pressed after `max_time` (default 1.8 s) the motor stops and the print pauses.

Safety features:

- the stop is driven by a reactor timer, so it does not depend on the G-code queue;
- AFC always has priority: if AFC needs a lane motor during a push (tool change, unload), the push is stopped first, so the driver never answers "already running";
- **stall watchdog**: every 0.5 s it checks the 4 lane motors. While AFC is idle, a motor that stays on for 3 s at ≥ 90% duty with the hall sensor not moving, or running backwards, is switched off and a message is printed in the console. The drv8833 driver has no stall detection of its own. The watchdog does not act during AFC loads and unloads, where the lane motor pushes against the extruder on purpose;
- if the switch stays pressed without a push running (for example a lost start), the push is started again;
- the plugin does not act during tool changes, heating, or when not printing.

The plugin prints one line per intervention in the console, for example `Tensione su CANVAS_4: assist 50 mm/s (intervento 12)`. Messages are in Italian.

Commands:

| Command | Effect |
|---|---|
| `TANGLE_ASSIST_START LANE=CANVAS_n [SPEED=] [TIME=]` | push a lane (used by the switch macro) |
| `TANGLE_ASSIST_STOP` | stop the push |
| `TANGLE_ASSIST_ENABLE ENABLE=0/1` | disable / enable the assist |

Status (`printer.tangle_assist`): `enabled`, `events`, `last_result`, `hooked` (should be 4), `stall_stops`, `last_stall`, `stale_stops`, `retriggers`.

## 2. afc_automap: tool mapping by color and material

At every print start, before `PRINT_START` runs, the plugin reads the slicer header of the G-code file (`filament_colour`, `filament_type`, `filament used [mm]`). For every filament the print uses, it picks the loaded CANVAS lane with a matching material and the nearest color, and runs `SET_MAP` in AFC.

This avoids printing with the wrong spool when the slicer filament order does not match the AFC lane mapping. If a filament has no matching lane, the print is stopped **before heating** with an error message.

- Material match is lenient: one name must contain the other (`PETG` matches `PETG-GF`).
- `max_color_distance` (default 80, RGB distance) sets how different a color can be.
- Commands: `AFC_AUTOMAP` (run the mapping now), `AFC_AUTOMAP_ENABLE ENABLE=0/1`.

## 3. canvas_clean_nozzle.cfg: more thorough nozzle cleaning (optional)

The stock `CLEAN_NOZZLE` makes one pass over the V-blade and three over the brush. This macro replaces it, same position, with two phases:

1. hot, fan off: 3 scrapes on the V-blade and 6 passes over the brush. In the first cleaning of `PRINT_START` (stock target 200 °C) the hot phase runs at 230 °C, because PETG residue is still gummy at 200 °C and gets smeared instead of removed;
2. part fan at full speed for 2 s while the nozzle goes back to the target temperature, then 3 more scrapes and 6 more passes.

Parameters: `SCRAPES`, `PASSES`, `HOT_TEMP`, `Y_WIGGLE` (zig-zag towards the front, off by default), plus the stock `TARGET` and `RETRACT`.

Install: upload `canvas_clean_nozzle.cfg` and add `[include canvas_clean_nozzle.cfg]` at the end of `printer.cfg`, after the other includes, then `FIRMWARE_RESTART`. No plugin needed.

### Holder for the Bambu Lab P2S silicone pad

`Porta_pad_p2s.step` is a holder that lets you fit the silicone wiper pad of the Bambu Lab P2S in place of the stock pad on the CC1 CANVAS version (STEP, to print). The cleaning macro above works with it at the stock position.

## Installation

Klipper will not start if the config sections are present before the plugin files are in the plugins folder, so the installation has two steps.

1. Upload `tangle_assist.py`, `afc_automap.py` and `canvas_tangle_assist.cfg` to the config folder (`/etc/klipper/config`) from Mainsail or Fluidd.
2. Temporarily comment out the `[tangle_assist]` and `[afc_automap]` sections in `canvas_tangle_assist.cfg`.
3. Add at the end of `printer.cfg`, before the `#*#` SAVE_CONFIG block:
   ```
   [include canvas_tangle_assist.cfg]
   ```
4. Run `FIRMWARE_RESTART`, then `RUN_SHELL_COMMAND CMD=INSTALL_TANGLE_ASSIST` (copies the plugins to `/etc/klipper/plugins`).
5. Uncomment the two sections and **restart the Klipper service** (a `FIRMWARE_RESTART` does not reload plugin code).
6. Check in the console: `printer.tangle_assist.hooked` should be 4 and `printer.afc_automap.hooked` true.

After a COSMOS update the plugins folder is usually kept. After a full COSMOS restore, repeat the installation. Keep a backup of your config folder.

To remove: delete the include line from `printer.cfg` and restart Klipper.

## Configuration

```ini
[tangle_assist]
speed: 50              # mm/s push speed
max_time: 1.8          # s maximum push per event, then pause
disengage_distance: 0  # mm short retract after the push (0 = off, recommended)
disengage_speed: 30
stall_time: 3          # s before a stalled motor is switched off
stall_duty: 90         # % duty considered a stall

[afc_automap]
enabled: True
max_color_distance: 80
```

`disengage_distance` is 0 because the 0.5 mm retract sometimes left the motor stalled backwards: the drv8833 move stops only after one hall pulse (about 3 mm), so a short move that stalls never ends.

## Probe errors ("Probe triggered prior to movement")

The CC1 probes with 4 load cells under the bed. If bed meshing fails at random points with `Probe triggered prior to movement`, `TAP_CHRONOLOGY` or `TAP_BREAK_CONTACT_TOO_LATE`:

1. Clean the nozzle: a small blob of PETG is enough to spoil the taps.
2. Check the load cells with the printer idle: `LOAD_CELL_TARE`, then `LOAD_CELL_READ` a few times. With nothing on the bed, all 4 channels should stay within a few grams. Then press a corner and release it: all channels should go back close to zero.
3. A channel that jumps by tens of grams at rest, or stays offset after a press, points to a mechanical problem: something touching or binding the bed (cables, bed edge against the frame, wiper, debris under the bed). On my machine the cause was the decorative plastic cover under the aluminium bed plate: the plate fits tightly inside it and is screwed to it, so when the bed heats up the plate cannot expand freely and the whole assembly binds. Before removing it, one channel stayed at −1 kg after a press; after removing it, all channels went back within a few grams. I had to break the cover to take it off without unsoldering the heated bed wires: do this only if you are comfortable with it, and keep the bed wiring clear of the frame.
4. A longer heatsoak also helps the load cells settle: set `heatsoak = 4` (minutes) in `cosmos.conf` and reboot the whole machine.

## Hardware tip

A softer spring in the 4-in-1 hub made a clear difference: the stock spring is much stiffer than Bambu's.

## Limits

- Only tested on one machine (CC1 + one CANVAS unit).
- TPU 95A through the CANVAS does not work well: the lane odometer slips and the assist cannot fix that.

## License

GNU GPLv3, like Klipper and Kalico.
