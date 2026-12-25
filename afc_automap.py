# AFC automap for COSMOS (Kalico + AFC)
#
# A ogni avvio stampa (prima di PRINT_START) legge dal G-code di Orca i colori,
# i materiali e l'uso dei filamenti, e assegna ogni T usato alla lane del
# CANVAS con lo stesso materiale e il colore piu' vicino (SET_MAP di AFC).
# Se un filamento usato non trova una lane, la stampa viene annullata subito,
# prima di scaldare, con un messaggio chiaro.
#
# Config:
#   [afc_automap]
#   enabled: True
#   max_color_distance: 80     # distanza RGB massima per considerare "stesso colore"
#   wrap_command: PRINT_START
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import os
import re


def _hex_to_rgb(s):
    s = (s or "").strip().lstrip("#")
    if len(s) >= 6:
        try:
            return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return None
    return None


def _dist(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


class AFCAutomap:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.enabled = config.getboolean("enabled", True)
        self.max_dist = config.getfloat("max_color_distance", 80.0, minval=0.0)
        self.wrap_name = config.get("wrap_command", "PRINT_START").upper()
        self.gcode = self.printer.lookup_object("gcode")
        self.orig_handler = None
        self.last_result = ""
        self.gcode.register_command("AFC_AUTOMAP", self.cmd_AUTOMAP,
                                    desc="Abbina i T del file in stampa alle lane per colore")
        self.gcode.register_command("AFC_AUTOMAP_ENABLE", self.cmd_ENABLE,
                                    desc="ENABLE=0/1")
        self.printer.register_event_handler("klippy:ready", self._wrap)

    # --- aggancio a PRINT_START ---------------------------------------
    def _wrap(self):
        try:
            old = self.gcode.register_command(self.wrap_name, None)
        except Exception:
            logging.exception("afc_automap: impossibile leggere %s", self.wrap_name)
            old = None
        if old is None:
            logging.error("afc_automap: comando %s non trovato, automap inattivo",
                          self.wrap_name)
            self.last_result = "%s non trovato" % self.wrap_name
            return
        self.orig_handler = old
        self.gcode.register_command(self.wrap_name, self._wrapped,
                                    desc="PRINT_START con abbinamento automatico colori")
        logging.info("afc_automap: agganciato a %s", self.wrap_name)

    def _wrapped(self, gcmd):
        if self.enabled:
            # in caso di errore la stampa si ferma qui, prima di scaldare
            self._apply(gcmd, from_print_start=True)
        return self.orig_handler(gcmd)

    # --- lettura del file ---------------------------------------------
    def _current_file(self):
        vsd = self.printer.lookup_object("virtual_sdcard", None)
        if vsd is None:
            return None
        try:
            path = vsd.file_path()
            if path:
                return path
        except Exception:
            pass
        cur = getattr(vsd, "current_file", None)
        return getattr(cur, "name", None)

    def _read_slicer_info(self, path):
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - 200000))
            tail = f.read().decode("utf-8", "replace")
        info = {}
        for key in ("filament_colour", "filament_type", "filament used [mm]"):
            m = re.search(r"^;\s*" + re.escape(key) + r"\s*=\s*(.*)$", tail, re.M)
            if m:
                info[key] = m.group(1).strip()
        colors = [c.strip() for c in info.get("filament_colour", "").split(";") if c.strip()]
        types = [t.strip().strip('"').upper() for t in info.get("filament_type", "").split(";")
                 if t.strip()]
        used = []
        for v in info.get("filament used [mm]", "").split(","):
            try:
                used.append(float(v))
            except ValueError:
                used.append(None)
        return colors, types, used

    # --- abbinamento ---------------------------------------------------
    def _lanes(self):
        afc = self.printer.lookup_object("AFC", None)
        lanes = getattr(afc, "lanes", {}) if afc is not None else {}
        out = []
        for name, lane in lanes.items():
            ready = bool(getattr(lane, "prep_state", False)) and bool(getattr(lane, "load_state", False))
            out.append({
                "name": name,
                "color": _hex_to_rgb(getattr(lane, "color", "")),
                "hex": getattr(lane, "color", "") or "",
                "material": str(getattr(lane, "material", "") or "").upper(),
                "ready": ready,
            })
        return out

    def _apply(self, gcmd, from_print_start=False):
        path = self._current_file()
        if not path or not os.path.exists(path):
            self.last_result = "file in stampa non trovato"
            gcmd.respond_info("AFC_AUTOMAP: file in stampa non trovato, mappatura invariata")
            return
        colors, types, used = self._read_slicer_info(path)
        if not colors:
            self.last_result = "colori non presenti nel file"
            gcmd.respond_info("AFC_AUTOMAP: il file non contiene i colori dei filamenti, "
                              "mappatura invariata")
            return
        lanes = self._lanes()
        taken = set()
        plan, missing = [], []
        for i, col in enumerate(colors):
            if i < len(used) and used[i] is not None and used[i] <= 0.0:
                continue                          # filamento non usato nel file
            rgb = _hex_to_rgb(col)
            mat = types[i] if i < len(types) else ""
            best, best_d = None, None
            for ln in lanes:
                if not ln["ready"] or ln["name"] in taken or ln["color"] is None:
                    continue
                if mat and ln["material"] and mat not in ln["material"] and ln["material"] not in mat:
                    continue
                d = _dist(rgb, ln["color"]) if rgb else 0.0
                if best_d is None or d < best_d:
                    best, best_d = ln, d
            if best is None or best_d > self.max_dist:
                missing.append("T%d %s %s" % (i, mat or "?", col))
                continue
            taken.add(best["name"])
            plan.append((i, best["name"], col, mat, best_d))
        if missing:
            self.last_result = "mancano: " + ", ".join(missing)
            msg = ("AFC_AUTOMAP: nessuna lane pronta per %s. Carica la bobina o imposta "
                   "colore/materiale della lane in AFC, poi rilancia la stampa."
                   % ", ".join(missing))
            raise gcmd.error(msg)
        for i, lane_name, col, mat, d in plan:
            self.gcode.run_script_from_command("SET_MAP LANE=%s MAP=T%d" % (lane_name, i))
        self.last_result = ", ".join("T%d %s %s -> %s" % (i, mat, col, ln)
                                     for i, ln, col, mat, d in plan)
        gcmd.respond_info("AFC_AUTOMAP: " + self.last_result)

    # --- comandi --------------------------------------------------------
    def cmd_AUTOMAP(self, gcmd):
        self._apply(gcmd)

    def cmd_ENABLE(self, gcmd):
        self.enabled = bool(gcmd.get_int("ENABLE", 1, minval=0, maxval=1))
        gcmd.respond_info("afc_automap %s" % ("attivo" if self.enabled else "disattivo"))

    def get_status(self, eventtime):
        return {"enabled": self.enabled, "hooked": self.orig_handler is not None,
                "last_result": self.last_result}


def load_config(config):
    return AFCAutomap(config)
