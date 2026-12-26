# CANVAS tangle assist for COSMOS (Kalico + AFC + drv8833)
#
# Spinge la lane attiva quando lo switch tangle scatta, con:
#  - stop garantito da un timer del reactor (non dipende dalla coda G-code)
#  - rilascio dell'innesto (disengage) come fa AFC dopo ogni movimento
#  - nessun intervento se AFC sta muovendo il motore (cambio colore)
#
# Config:
#   [tangle_assist]
#   speed: 40            # mm/s spinta
#   max_time: 1.5        # s massimi di motore acceso per evento
#   disengage_distance: 0.5
#   disengage_speed: 30
#   button: toolhead_tangle_detection
#   stall_time: 3        # s: motore bloccato (duty >= stall_duty, hall fermo) -> stop
#   stall_duty: 90
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging


class TangleAssist:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.speed = config.getfloat("speed", 40.0, above=0.0, maxval=100.0)
        self.max_time = config.getfloat("max_time", 1.5, above=0.0, maxval=5.0)
        self.disengage_distance = config.getfloat(
            "disengage_distance", 0.5, minval=0.0, maxval=5.0)
        self.disengage_speed = config.getfloat(
            "disengage_speed", 30.0, above=0.0, maxval=100.0)
        self.button_name = config.get("button", "toolhead_tangle_detection")
        self.enabled = True
        self.events = 0
        self.lane_name = None
        self.motor = None
        self.started = 0.0
        self.last_result = ""
        self.timer = self.reactor.register_timer(self._timeout)
        self.gcode = self.printer.lookup_object("gcode")
        self.gcode.register_command(
            "TANGLE_ASSIST_START", self.cmd_START, desc="Avvia la spinta della lane")
        self.gcode.register_command(
            "TANGLE_ASSIST_STOP", self.cmd_STOP, desc="Ferma la spinta e rilascia la lane")
        self.gcode.register_command(
            "TANGLE_ASSIST_ENABLE", self.cmd_ENABLE, desc="ENABLE=0/1")
        self.printer.register_event_handler("klippy:shutdown", self._shutdown)
        self.printer.register_event_handler("klippy:ready", self._hook_motors)
        self._own_call = False   # True mentre il plugin comanda un motore
        self._ext_gen = {}       # contatore di comandi esterni (AFC) per motore
        self.hooked = 0
        # watchdog: ferma un motore CANVAS bloccato (duty alto, hall fermo)
        self.stall_time = config.getfloat("stall_time", 3.0, minval=1.0, maxval=30.0)
        self.stall_duty = config.getfloat("stall_duty", 90.0, minval=10.0, maxval=100.0)
        self._motors = {}        # id(motor) -> (lane, motor)
        self._stall_since = {}
        self.stall_stops = 0
        self.last_stall = ""
        self.wd_timer = self.reactor.register_timer(self._watchdog)
        self.stale_stops = 0     # motori trovati accesi a vuoto all'avvio spinta
        self.retriggers = 0      # spinte rilanciate perche' lo switch e' rimasto premuto
        self._pressed_since = None

    def _hook_motors(self):
        """Avvolge i comandi dei motori CANVAS: se AFC usa un motore mentre
        il plugin lo sta muovendo, il movimento del plugin viene fermato prima,
        cosi' il driver non rifiuta il comando di AFC ("already running")."""
        for name, obj in self.printer.lookup_objects():
            if not name.startswith("AFC_canvas_lane "):
                continue
            motor = getattr(obj, "canvas_motor", None)
            if motor is None or getattr(motor, "_tangle_hooked", False):
                continue
            self._ext_gen[id(motor)] = 0
            self._motors[id(motor)] = (name.split(" ", 1)[1], motor)
            for meth in ("drv8833_set_speed", "drv8833_move"):
                orig = getattr(motor, meth)
                setattr(motor, meth, self._make_wrapper(motor, orig))
            motor._tangle_orig_set_speed = motor.__class__.drv8833_set_speed.__get__(motor)
            motor._tangle_hooked = True
            self.hooked += 1
            logging.info("tangle_assist: agganciato %s", name)
        if self._motors:
            self.reactor.update_timer(self.wd_timer, self.reactor.monotonic() + 1.0)

    def _make_wrapper(self, motor, orig):
        def wrapper(*args, **kwargs):
            if not self._own_call:
                self._ext_gen[id(motor)] = self._ext_gen.get(id(motor), 0) + 1
                if motor is self.motor:
                    # AFC prende il motore durante una spinta: la spinta finisce qui
                    self.motor = None
                    self.lane_name = None
                    self.reactor.update_timer(self.timer, self.reactor.NEVER)
                    self.last_result = "spinta interrotta da AFC"
                if motor.active:
                    motor._tangle_orig_set_speed(0.0)
            return orig(*args, **kwargs)
        return wrapper

    def _call(self, fn, *args, **kwargs):
        self._own_call = True
        try:
            return fn(*args, **kwargs)
        finally:
            self._own_call = False

    # --- helpers -------------------------------------------------------
    def _afc_idle(self, eventtime):
        afc = self.printer.lookup_object("AFC", None)
        if afc is None:
            return False
        state = getattr(afc, "current_state", None)
        return getattr(state, "value", state) == "Idle"

    def _button_pressed(self):
        btn = self.printer.lookup_object("gcode_button " + self.button_name, None)
        return bool(btn is not None and btn.last_state)

    def _printing(self, eventtime):
        ps = self.printer.lookup_object("print_stats", None)
        return ps is not None and ps.get_status(eventtime)["state"] == "printing"

    def _release(self, eventtime, reason):
        """Ferma il motore e rilascia l'innesto, solo se il motore e' nostro."""
        motor, lane = self.motor, self.lane_name
        self.motor = None
        self.lane_name = None
        self.reactor.update_timer(self.timer, self.reactor.NEVER)
        if motor is None:
            return
        try:
            # il motore e' ancora nostro (AFC non l'ha preso, altrimenti
            # il wrapper avrebbe azzerato self.motor): fermalo sempre
            self._call(motor.drv8833_set_speed, 0.0)
            if self.disengage_distance > 0.0 and self._afc_idle(eventtime):
                self._call(motor.drv8833_move, self.disengage_speed,
                           -self.disengage_distance, wait_for_completion=False)
                gen = self._ext_gen.get(id(motor), 0)
                # rete di sicurezza: il disengage non puo' durare piu' di 0,5 s
                self.reactor.register_callback(
                    lambda e, m=motor, g=gen: self._safety_stop(e, m, g),
                    eventtime + 0.5)
        except Exception:
            logging.exception("tangle_assist: errore nello stop")
            try:
                self._call(motor.drv8833_set_speed, 0.0)
            except Exception:
                pass
        self.last_result = "%s: %s dopo %.2f s" % (lane, reason, eventtime - self.started)

    def _safety_stop(self, eventtime, motor, gen):
        # ferma il disengage se e' ancora attivo e nessun altro ha usato il motore
        if (motor is not self.motor and motor.active
                and self._ext_gen.get(id(motor), 0) == gen):
            self._call(motor.drv8833_set_speed, 0.0)

    def _force_stop(self, motor):
        try:
            self._call(motor.drv8833_set_speed, 0.0)
        except Exception:
            logging.exception("tangle_assist: errore stop motore bloccato")
        # comando di stop diretto al driver, anche se l'host crede il motore fermo
        hc = getattr(motor, "hall_controller", None)
        if hc is not None:
            try:
                hc.stop()
            except Exception:
                logging.exception("tangle_assist: errore stop diretto")
        motor.active = False

    def _watchdog(self, eventtime):
        for key, (lane, motor) in list(self._motors.items()):
            hc = getattr(motor, "hall_controller", None)
            duty = float(getattr(hc, "last_duty_cycle", 0.0) or 0.0)
            try:
                hall = float(motor.get_status(eventtime).get("hall_speed", 0.0) or 0.0)
            except Exception:
                hall = 0.0
            running = bool(getattr(motor, "active", False))
            # solo con AFC fermo: durante carico/scarico AFC spinge il motore
            # contro l'estrusore di proposito, e non va interrotto
            stalled = (running and duty >= self.stall_duty and abs(hall) < 0.5
                       and self._afc_idle(eventtime))
            backwards = (running and motor is not self.motor
                         and getattr(motor, "direction_name", "") == "backwards"
                         and self._afc_idle(eventtime))
            stalled = stalled or backwards
            if not stalled:
                self._stall_since.pop(key, None)
                continue
            since = self._stall_since.setdefault(key, eventtime)
            if eventtime - since >= self.stall_time:
                self._stall_since.pop(key, None)
                if motor is self.motor:
                    self.motor = None
                    self.lane_name = None
                    self.reactor.update_timer(self.timer, self.reactor.NEVER)
                self._force_stop(motor)
                self.stall_stops += 1
                self.last_stall = "%s fermato: bloccato %.1f s a duty %.0f%%" % (
                    lane, eventtime - since, duty)
                logging.warning("tangle_assist: %s", self.last_stall)
                msg = "RESPOND TYPE=error MSG=\"Motore %s bloccato: fermato dal watchdog\"" % lane
                self.reactor.register_callback(lambda e, m=msg: self.gcode.run_script(m))
        self._check_stuck_press(eventtime)
        return eventtime + 0.5

    def _check_stuck_press(self, eventtime):
        """Se lo switch resta premuto senza che nessuna spinta sia in corso
        (es. il comando di avvio e' stato perso), rilancia la spinta."""
        if (not self.enabled or self.motor is not None
                or not self._button_pressed() or not self._printing(eventtime)
                or not self._afc_idle(eventtime)):
            self._pressed_since = None
            return
        if self._pressed_since is None:
            self._pressed_since = eventtime
            return
        if eventtime - self._pressed_since < self.max_time + 2.0:
            return
        self._pressed_since = None
        afc = self.printer.lookup_object("AFC", None)
        lane = getattr(afc, "current", None) if afc is not None else None
        if not lane:
            return
        self.retriggers += 1
        script = "TANGLE_ASSIST_START LANE=%s" % lane
        self.reactor.register_callback(lambda e, sc=script: self.gcode.run_script(sc))

    def _timeout(self, eventtime):
        lane = self.lane_name
        self._release(eventtime, "timeout")
        if (lane is not None and self._printing(eventtime)
                and self._afc_idle(eventtime) and self._button_pressed()):
            msg = ("RESPOND TYPE=error MSG=\"Tensione persistente su %s dopo "
                   "assist: pausa\"\nPAUSE" % lane)
            self.reactor.register_callback(lambda e: self.gcode.run_script(msg))
        return self.reactor.NEVER

    def _shutdown(self):
        if self.motor is not None:
            try:
                self._call(self.motor.drv8833_set_speed, 0.0)
            except Exception:
                pass

    # --- G-code --------------------------------------------------------
    def cmd_START(self, gcmd):
        eventtime = self.reactor.monotonic()
        lane_name = gcmd.get("LANE")
        speed = gcmd.get_float("SPEED", self.speed, above=0.0, maxval=100.0)
        max_time = gcmd.get_float("TIME", self.max_time, above=0.0, maxval=5.0)
        if not self.enabled:
            gcmd.respond_info("tangle_assist disabilitato")
            return
        if not self._afc_idle(eventtime):
            gcmd.respond_info("tangle_assist: AFC occupato, nessuna spinta")
            return
        lane = self.printer.lookup_object("AFC_canvas_lane " + lane_name, None)
        motor = getattr(lane, "canvas_motor", None)
        if motor is not None and not getattr(motor, "_tangle_hooked", False):
            self._hook_motors()
        if motor is None:
            raise gcmd.error("tangle_assist: lane %s senza motore CANVAS" % lane_name)
        if self.motor is not None and self.motor is not motor:
            self._release(eventtime, "cambio lane")
        self.motor = motor
        self.lane_name = lane_name
        self.started = eventtime
        self.events += 1
        if motor.active:
            # AFC e' Idle (controllato sopra): il motore acceso e' un residuo,
            # di solito il disengage rimasto appeso. Lo fermo e spingo lo stesso.
            self._force_stop(motor)
            self.stale_stops += 1
        self._call(motor.drv8833_set_speed, speed)
        self.reactor.update_timer(self.timer, eventtime + max_time)
        gcmd.respond_info("Tensione su %s: assist %.0f mm/s (intervento %d)"
                          % (lane_name, speed, self.events))

    def cmd_STOP(self, gcmd):
        if self.motor is None:
            return
        self._release(self.reactor.monotonic(), "rilascio switch")
        gcmd.respond_info("Tensione rilasciata, assist fermo (%s)" % self.last_result)

    def cmd_ENABLE(self, gcmd):
        self.enabled = bool(gcmd.get_int("ENABLE", 1, minval=0, maxval=1))
        if not self.enabled:
            self._release(self.reactor.monotonic(), "disabilitato")
        gcmd.respond_info("tangle_assist %s" % ("attivo" if self.enabled else "disattivo"))

    def get_status(self, eventtime):
        return {
            "enabled": self.enabled,
            "active_lane": self.lane_name or "",
            "events": self.events,
            "speed": self.speed,
            "max_time": self.max_time,
            "last_result": self.last_result,
            "hooked": self.hooked,
            "ext_calls": sum(self._ext_gen.values()),
            "stall_stops": self.stall_stops,
            "last_stall": self.last_stall,
            "stale_stops": self.stale_stops,
            "retriggers": self.retriggers,
        }


def load_config(config):
    return TangleAssist(config)
