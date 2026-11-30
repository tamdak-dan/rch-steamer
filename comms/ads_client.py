import time

import pyads
from PySide6.QtCore import QObject, QThread, Signal, Slot, QTimer

# When the PLC's AMS Net ID isn't configured, it's asked for over the network
# (see AdsWorker._discover_net_id). Wait this long between attempts while the
# PLC can't be reached, so a missing PLC doesn't mean a query every poll.
NET_ID_RETRY_S = 5


# ---------------------------------------------------------------------------
# Tag map: the single place you edit when the PLC symbol list changes.
#   key   = the name your UI code uses
#   value = (ADS symbol name, pyads type)
# ---------------------------------------------------------------------------
TAG_MAP = {
    #general tags
    "PLC_nHeartbeat": ("GVL_HMI.stHmiStatus.nPlcHeartbeat", pyads.PLCTYPE_UDINT),  # heartbeat counter
    "PLC_sMachineState": ("GVL_HMI.stHmiStatus.sStateName", pyads.PLCTYPE_STRING), # machine state
    "PLC_bAnyFault": ("GVL_HMI.stHmiStatus.stFaults.bAnyFault", pyads.PLCTYPE_BOOL),   # fault indicator
    "PLC_bFaultReset": ("GVL_HMI.stHmiCommand.bFaultReset", pyads.PLCTYPE_BOOL),  # reset pulse

    #run screen
    "PLC_nSteamFlowMeasured": ("GVL_HMI.stHmiStatus.stProcess.rFlowActual", pyads.PLCTYPE_REAL),   # calculated flow
    "PLC_nSteamFlowStpt": ("GVL_HMI.stHmiSetpoints.rSetFlow", pyads.PLCTYPE_REAL),   # flow setpoint
    "PLC_bSesOn": ("GVL_HMI.stHmiCommand.bSesOn", pyads.PLCTYPE_BOOL),   # system on indicator
    "PLC_bSesOff": ("GVL_HMI.stHmiCommand.bSesOff", pyads.PLCTYPE_BOOL),  # system off indicator
    "PLC_bDeliveryOn": ("GVL_HMI.stHmiCommand.bSteamDeliveryOn", pyads.PLCTYPE_BOOL),  # delivery ON command indicator
    "PLC_bDeliveryOff": ("GVL_HMI.stHmiCommand.bSteamDeliveryOff", pyads.PLCTYPE_BOOL),  # delivery OFF command indicator
    # Delivery feedback: TRUE while delivery is permitted in SteamFlowing (SV-3 open).
    # FB_Hmi publishes it for the EtherNet/IP side; ST_HmiStatus has no copy yet.
    "PLC_bDeliveryActive": ("GVL_REMOTE_EIP.bDeliveryOn", pyads.PLCTYPE_BOOL),

    #maint screen
    "PLC_bEnterMaint": ("GVL_HMI.stHmiCommand.bEnterMaint", pyads.PLCTYPE_BOOL),
    "PLC_bExitMaint": ("GVL_HMI.stHmiCommand.bExitMaint", pyads.PLCTYPE_BOOL),
    "PLC_bMaintSV1": ("GVL_HMI.stHmiCommand.aValveCmd[1]", pyads.PLCTYPE_BOOL),
    "PLC_bMaintSV2": ("GVL_HMI.stHmiCommand.aValveCmd[2]", pyads.PLCTYPE_BOOL),
    "PLC_bMaintSV3": ("GVL_HMI.stHmiCommand.aValveCmd[3]", pyads.PLCTYPE_BOOL),
    "PLC_bMaintSV4": ("GVL_HMI.stHmiCommand.aValveCmd[4]", pyads.PLCTYPE_BOOL),
    "PLC_bMaintDrainMode": ("GVL_HMI.stHmiCommand.bDrainMode", pyads.PLCTYPE_BOOL),
    # actual valve outputs (after drain mode and interlocks), shown on the valve buttons.
    # ST_HmiStatus.arValveState was meant for this but nothing fills it in yet.
    "PLC_bValveSV1": ("GVL_IO.boSV1_DrainValve", pyads.PLCTYPE_BOOL),
    "PLC_bValveSV2": ("GVL_IO.boSV2_SpaValve", pyads.PLCTYPE_BOOL),
    "PLC_bValveSV3": ("GVL_IO.boSV3_DeliveryValve", pyads.PLCTYPE_BOOL),
    "PLC_bValveSV4": ("GVL_IO.boSV4_WaterInletValve", pyads.PLCTYPE_BOOL),
    "PLC_bMaintInitPurge": ("GVL_HMI.stHmiSetpoints.bSetPurgeOnStartup", pyads.PLCTYPE_BOOL),
    "PLC_rPT1": ("GVL_HMI.stHmiStatus.stProcess.rPt1Upstream", pyads.PLCTYPE_REAL),
    "PLC_rPT2": ("GVL_HMI.stHmiStatus.stProcess.rPt2Downstream", pyads.PLCTYPE_REAL),
    "PLC_bLS1": ("GVL_IO.biLS1_WaterMidLevel", pyads.PLCTYPE_BOOL),
    "PLC_bLS3": ("GVL_IO.biLS3_WaterLowLevel", pyads.PLCTYPE_BOOL),
    "PLC_rTC1": ("GVL_HMI.stHmiStatus.stProcess.rTc1Spa", pyads.PLCTYPE_REAL),
    "PLC_rTC2": ("GVL_HMI.stHmiStatus.stProcess.rTc2FlowMeter", pyads.PLCTYPE_REAL),
    "PLC_rTC3": ("GVL_HMI.stHmiStatus.stProcess.rTc3External", pyads.PLCTYPE_REAL),
    "PLC_rTC4": ("GVL_HMI.stHmiStatus.stProcess.rTc4Delivery", pyads.PLCTYPE_REAL),

    # system screen
    "PLC_dtNow":         ("GVL_HMI.stHmiStatus.dtNow", pyads.PLCTYPE_DT),
    "PLC_dtSetTime":     ("GVL_HMI.stHmiCommand.dtSetTime", pyads.PLCTYPE_DT),
    "PLC_bSetTime":      ("GVL_HMI.stHmiCommand.bSetTime", pyads.PLCTYPE_BOOL),
    "PLC_nSetTimeState": ("GVL_HMI.stHmiStatus.nSetTimeState", pyads.PLCTYPE_INT),   # 0 idle, 1 busy, 2 done, 3 error
    "PLC_bSetSize25L":   ("GVL_HMI.stHmiSetpoints.bSetSize25L", pyads.PLCTYPE_BOOL),
    "PLC_bSetSize50L":   ("GVL_HMI.stHmiSetpoints.bSetSize50L", pyads.PLCTYPE_BOOL),
    "PLC_nControlMode":  ("GVL_HMI.stHmiSetpoints.bSetRemoteMode", pyads.PLCTYPE_BYTE),  # 0 Local, 1 EtherNet/IP, 2 DB15
    # system screen - EIP (Ethernet/IP) network settings
    "PLC_nEipIpSet":      ("GVL_HMI.stHmiSetpoints.nIp", pyads.PLCTYPE_UDINT),
    "PLC_nEipMaskSet":    ("GVL_HMI.stHmiSetpoints.nMask", pyads.PLCTYPE_UDINT),
    "PLC_nEipGwSet":      ("GVL_HMI.stHmiSetpoints.nGateway", pyads.PLCTYPE_UDINT),
    "PLC_bEipApply":      ("GVL_HMI.stHmiCommand.bEipApply", pyads.PLCTYPE_BOOL),
    "PLC_nEipIpActive":   ("GVL_HMI.stHmiStatus.nIpActive", pyads.PLCTYPE_UDINT),
    "PLC_nEipMaskActive": ("GVL_HMI.stHmiStatus.nMaskActive", pyads.PLCTYPE_UDINT),
    "PLC_nEipGwActive":   ("GVL_HMI.stHmiStatus.nGatewayActive", pyads.PLCTYPE_UDINT),
    "PLC_nEipState":      ("GVL_HMI.stHmiStatus.nEipState", pyads.PLCTYPE_INT),

    #"pt2":         ("MAIN.PT2",         pyads.PLCTYPE_INT),   # downstream pressure
    #"flow_rate":   ("MAIN.FlowRate",    pyads.PLCTYPE_INT),
    #"tc1":         ("MAIN.TC1",         pyads.PLCTYPE_INT),
    #"stage":       ("MAIN.Stage",       pyads.PLCTYPE_INT),
    #"alarm_active":("MAIN.AlarmActive", pyads.PLCTYPE_BOOL),
}

# Tags only some PLC programs have. A missing symbol would fail the whole
# sum-read (and show "PLC Disconnected"), so these are checked one by one on
# connect, and every OPTIONAL_RECHECK_S while missing. Missing ones read as None.
OPTIONAL_TAG_MAP = {
    # InitMain -> SteamFlowing conditions (run page "Startup checks"). Published in
    # ST_ProcessValues by FB_ProcessCalcs (TwinCAT 9234367); optional so a unit on
    # an older PLC program still connects.
    "PLC_bInitSpaFlushed": ("GVL_HMI.stHmiStatus.stProcess.bSpaFlushed", pyads.PLCTYPE_BOOL),
    "PLC_bInitTempInBand": ("GVL_HMI.stHmiStatus.stProcess.bTempInBand", pyads.PLCTYPE_BOOL),
    "PLC_bInitFlowInBand": ("GVL_HMI.stHmiStatus.stProcess.bFlowInBand", pyads.PLCTYPE_BOOL),
    # PT1-filtered steam flow (FB_ProcessCalcs, TwinCAT a33a7b8), shown on the run page
    "PLC_rFlowFiltered": ("GVL_HMI.stHmiStatus.stProcess.rFlowFiltered", pyads.PLCTYPE_REAL),
    # SPA flush progress: pressure crossings so far (FB_SpaFlush.nCrossings, TwinCAT 06ff602)
    "PLC_nSpaCrossings": ("GVL_HMI.stHmiStatus.stProcess.nSpaCorssings", pyads.PLCTYPE_UINT),
    # DB15 remote I/O (GVL_REMOTE_DB15), shown on the run page while DB15 mode is selected
    "PLC_bDb15RemoteEnable":   ("GVL_REMOTE_DB15.bRemoteEnable",   pyads.PLCTYPE_BOOL),
    "PLC_bDb15SesEnable":      ("GVL_REMOTE_DB15.bSesEnable",      pyads.PLCTYPE_BOOL),
    "PLC_bDb15DeliveryEnable": ("GVL_REMOTE_DB15.bDeliveryEnable", pyads.PLCTYPE_BOOL),
    "PLC_bDb15FaultReset":     ("GVL_REMOTE_DB15.bCmdFaultReset",  pyads.PLCTYPE_BOOL),
    "PLC_bDb15AutofillEnable": ("GVL_REMOTE_DB15.bAutofillEnable", pyads.PLCTYPE_BOOL),
    "PLC_nDb15SetFlow":        ("GVL_REMOTE_DB15.nSetFlow",        pyads.PLCTYPE_INT),
    "PLC_bDb15RemoteActive":   ("GVL_REMOTE_DB15.bRemoteActive",   pyads.PLCTYPE_BOOL),
    "PLC_bDb15SystemOk":       ("GVL_REMOTE_DB15.bSystemOk",       pyads.PLCTYPE_BOOL),
    "PLC_bDb15SteamFlowing":   ("GVL_REMOTE_DB15.bSteamFlowing",   pyads.PLCTYPE_BOOL),
    "PLC_bDb15AtSetpoint":     ("GVL_REMOTE_DB15.bAtSetpoint",     pyads.PLCTYPE_BOOL),
    "PLC_nDb15FlowMeasured":   ("GVL_REMOTE_DB15.nFlowMeasured",   pyads.PLCTYPE_INT),
    # External line heater (H4) allowed: Maint page "Ext heater" mode.
    # Feedback is FB_StateMachine's enable; the two commands are pulses the PLC clears (FB_Hmi).
    "PLC_bExtHeaterEnabled": ("MAIN.fbStateMachine.bExtHeaterEnable", pyads.PLCTYPE_BOOL),
    "PLC_bExtHeaterOn":      ("GVL_HMI.stHmiCommand.bExtHeaterOn",    pyads.PLCTYPE_BOOL),
    "PLC_bExtHeaterOff":     ("GVL_HMI.stHmiCommand.bExtHeaterOff",   pyads.PLCTYPE_BOOL),
}
OPTIONAL_RECHECK_S = 30

# add active alarm array to be displayed on alarm table
for i in range(1, 6):
    TAG_MAP[f"PLC_sFault{i}"]     = (f"GVL_HMI.stHmiStatus.aActiveFaults[1,{i}]", pyads.PLCTYPE_STRING)
    TAG_MAP[f"PLC_sFaultTime{i}"] = (f"GVL_HMI.stHmiStatus.aActiveFaults[2,{i}]", pyads.PLCTYPE_STRING)

# ===========================================================================
# ADS WORKER  —  runs on the BACKGROUND thread
# ===========================================================================
# Everything in this class executes off the main thread. That's the whole
# point: an ADS read over Ethernet takes anywhere from 1ms to (on a timeout)
# several seconds. If that happened on the main thread, your UI would freeze
# solid every time the CX7000 was slow to answer.
#
# It inherits QObject rather than QThread. This is the "worker object" pattern
# and it's the one Qt actually recommends — you create the object, then push
# it onto a thread with moveToThread(). Subclassing QThread and overriding
# run() is the older pattern and makes it very easy to accidentally run code
# on the wrong thread.
# ===========================================================================
class AdsWorker(QObject):

    # -----------------------------------------------------------------------
    # SIGNALS
    # -----------------------------------------------------------------------
    # Signals are how this thread talks to the UI thread safely. You must
    # NEVER call something like label.setText() from a background thread —
    # Qt widgets are not thread-safe and it will crash or corrupt the display
    # in ways that are miserable to debug.
    #
    # When a signal crosses a thread boundary, Qt automatically queues the
    # payload and delivers it on the receiving thread's event loop. So the
    # slot on the other end runs on the main thread, where touching widgets
    # is legal. This is the single most important idea in the whole file.
    # -----------------------------------------------------------------------
    data_updated = Signal(dict)       # emitted every poll with all tag values
    connection_changed = Signal(bool) # True on connect, False on drop
    error_occurred = Signal(str)      # human-readable message for logs/UI

    def __init__(self, ams_net_id: str | None, ip_address: str,
                 ams_port: int = pyads.PORT_TC3PLC1, poll_ms: int = 250):
        super().__init__()

        # Just storing config. Note what is NOT here: we do not create the
        # pyads connection yet. __init__ runs on the MAIN thread (because
        # that's where you construct the object), and the connection has to
        # be created on the thread that will use it. See start() below.
        #
        # ams_net_id=None means "ask the PLC": every CX has its own Net ID,
        # so one SD card image can then run on any machine.
        self._ams_net_id = ams_net_id
        self._ip_address = ip_address
        self._ams_port = ams_port
        self._poll_ms = poll_ms
        self._hb = 0        # HMI -> PLC heartbeat counter

        self._plc = None    # pyads.Connection, created by _connect()
        self._timer = None  # QTimer, created in start()
        self._next_discovery = 0.0   # time.monotonic() of the next Net ID query
        self._optional_ok = {}       # OPTIONAL_TAG_MAP key -> True if the PLC has it
        self._next_optional_check = 0.0

    # -----------------------------------------------------------------------
    # START  —  the first thing that runs ON the background thread
    # -----------------------------------------------------------------------
    # @Slot() marks this as callable across a thread boundary. AdsClient wires
    # thread.started -> this method, so Qt calls it once the new thread's
    # event loop is up and running.
    #
    # Both the Connection and the QTimer are created here rather than in
    # __init__ specifically so they belong to this thread:
    #   - pyads.Connection holds a socket + handle cache that isn't safe to
    #     share across threads.
    #   - A QTimer fires on the thread it was created on. Create it in
    #     __init__ and it would tick on the main thread, which would mean
    #     _poll() blocks your UI — exactly what we're trying to avoid.
    # -----------------------------------------------------------------------
    @Slot()
    def start(self):
        self._connect()

        # QTimer instead of a `while True: sleep()` loop. A sleep loop would
        # block this thread's event loop, meaning write_tag() calls queued
        # from the UI would never get delivered. The timer yields between
        # ticks so queued slots can run.
        self._timer = QTimer()
        self._timer.setInterval(self._poll_ms)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    # -----------------------------------------------------------------------
    # CONNECT  —  open the ADS port, report success or failure
    # -----------------------------------------------------------------------
    # Deliberately does not raise. An exception escaping a slot on a worker
    # thread doesn't propagate anywhere useful — it just prints a traceback
    # and the thread carries on. So instead we swallow it, tell the UI via
    # signal, and let _poll() retry on its next tick. A disconnected PLC
    # should degrade the HMI, not kill it.
    # -----------------------------------------------------------------------
    def _connect(self):
        # The Connection object needs the PLC's Net ID. If it wasn't given,
        # find it first; until that works, stay disconnected and retry later.
        if self._plc is None:
            net_id = self._ams_net_id or self._discover_net_id()
            if net_id is None:
                self.connection_changed.emit(False)
                return
            self._plc = pyads.Connection(net_id, self._ams_port, self._ip_address)

        try:
            self._plc.open()
            self.connection_changed.emit(True)
            self._optional_ok = {}            # re-check optional tags on every (re)connect
            self._next_optional_check = 0.0
        except pyads.ADSError as e:
            self.connection_changed.emit(False)
            self.error_occurred.emit(f"ADS connect failed: {e}")

    # -----------------------------------------------------------------------
    # DISCOVER  —  ask the PLC at ip_address for its AMS Net ID
    # -----------------------------------------------------------------------
    # Beckhoff controllers answer a small UDP query on port 48899 (the same
    # service TwinCAT's "Broadcast Search" and route setup use). The query
    # blocks for up to ~5 s if nothing answers, which is fine here: this is
    # the worker thread, so the UI keeps running. Returns None on failure.
    # -----------------------------------------------------------------------
    def _discover_net_id(self):
        now = time.monotonic()
        if now < self._next_discovery:
            return None
        self._next_discovery = now + NET_ID_RETRY_S
        try:
            net_id = pyads.ads.adsGetNetIdForPLC(self._ip_address)
        except (OSError, RuntimeError, ValueError) as e:   # timeout, unreachable, odd reply
            self.error_occurred.emit(f"Couldn't get the PLC's AMS Net ID from {self._ip_address}: {e}")
            return None
        self.error_occurred.emit(f"PLC at {self._ip_address} has AMS Net ID {net_id}")
        return net_id

    # -----------------------------------------------------------------------
    # POLL  —  fires every poll_ms, this is the heartbeat of the module
    # -----------------------------------------------------------------------
    @Slot()
    def _check_optional_tags(self):
        """Find out which OPTIONAL_TAG_MAP symbols the running PLC has."""
        missing = [k for k in OPTIONAL_TAG_MAP if not self._optional_ok.get(k)]
        if not missing or time.monotonic() < self._next_optional_check:
            return
        self._next_optional_check = time.monotonic() + OPTIONAL_RECHECK_S
        for key in missing:
            sym, plc_type = OPTIONAL_TAG_MAP[key]
            try:
                self._plc.read_by_name(sym, plc_type)
                if key in self._optional_ok:          # was missing before: say it's back
                    self.error_occurred.emit(f"PLC now has {sym}")
                self._optional_ok[key] = True
            except pyads.ADSError:
                if key not in self._optional_ok:      # report once per connection
                    self.error_occurred.emit(f"PLC has no {sym}; showing it as unknown")
                self._optional_ok[key] = False

    def _poll(self):
        # Guard clause: if we're not connected, spend this tick trying to
        # reconnect instead of reading. This gives you automatic recovery
        # for free — pull the Ethernet cable, plug it back in, and the HMI
        # reconnects on its own within one poll interval.
        if not self._plc or not self._plc.is_open:
            self._connect()
            return

        try:
            # --- The sum-read ---------------------------------------------
            # read_list_by_name bundles every tag into ONE ADS request and
            # gets ONE response. The alternative — looping and calling
            # read_by_name per tag — costs a full network round-trip each.
            # At 6 tags and 250ms that's 24 round-trips/sec vs 4. On a
            # CX7000 (small ARM controller, modest ADS server) that
            # difference is the gap between "fine" and "sluggish".
            self._check_optional_tags()
            optional = {key: OPTIONAL_TAG_MAP[key] for key, ok in self._optional_ok.items() if ok}
            symbol_names = [sym for sym, _ in TAG_MAP.values()] + [sym for sym, _ in optional.values()]
            raw = self._plc.read_list_by_name(symbol_names)

            # raw comes back keyed by PLC symbol name ("MAIN.PT1"). Flip it
            # to your friendly keys ("pt1") so nothing downstream of here
            # ever needs to know what the PLC calls things.
            values = {key: raw[sym] for key, (sym, _) in TAG_MAP.items()}
            for key, (sym, _) in OPTIONAL_TAG_MAP.items():
                values[key] = raw[sym] if key in optional else None

            # One signal carrying the whole snapshot, rather than one signal
            # per tag. This means the UI updates atomically — you never
            # render a frame showing a new PT1 next to a stale PT2.
            self.data_updated.emit(values)

            # HMI -> PLC heartbeat. FB_Hmi watches this value; if it stops
            # changing for T_HMI_HEARTBEAT_TIMEOUT (5 s), the PLC declares comm loss.
            self._hb = (self._hb + 1) & 0xFFFFFFFF          # wrap like a UDINT
            self._plc.write_by_name("GVL_HMI.stHmiCommand.nHmiHeartbeat",
                                    self._hb, pyads.PLCTYPE_UDINT)

        except pyads.ADSError as e:
            # A read failure almost always means the link died. Mark it down,
            # close the handle, and let the guard clause above drive the
            # reconnect on the next tick.
            self.connection_changed.emit(False)
            self.error_occurred.emit(f"ADS read failed: {e}")
            try:
                self._plc.close()
            except pyads.ADSError:
                # close() on an already-dead socket can itself throw.
                # Nothing useful to do about it, so swallow it.
                pass
            # If the Net ID was looked up rather than configured, look it up
            # again on reconnect, in case the controller was swapped.
            if not self._ams_net_id:
                self._plc = None

    # -----------------------------------------------------------------------
    # WRITE  —  the one inbound path, UI thread -> PLC
    # -----------------------------------------------------------------------
    # This slot is invoked from the main thread via AdsClient._write_requested.
    # Because it's a queued signal connection, the actual write EXECUTES on
    # this background thread, sequenced in the same event loop as _poll().
    # That's what keeps the connection single-threaded and safe — a read and
    # a write can never overlap.
    #
    # The `object` in Signal(str, object) is a deliberate choice: it lets the
    # value be an int, bool, or float without needing separate signals per type.
    # -----------------------------------------------------------------------
    @Slot(str, object)
    def write_tag(self, key: str, value):
        # Fail loudly on a typo'd key rather than silently doing nothing.
        if key in TAG_MAP:
            symbol, plc_type = TAG_MAP[key]
        elif key in OPTIONAL_TAG_MAP:
            if not self._optional_ok.get(key):
                self.error_occurred.emit(f"PLC program has no {OPTIONAL_TAG_MAP[key][0]}; write skipped")
                return
            symbol, plc_type = OPTIONAL_TAG_MAP[key]
        else:
            self.error_occurred.emit(f"Unknown tag: {key}")
            return

        try:
            self._plc.write_by_name(symbol, value, plc_type)
        except pyads.ADSError as e:
            self.error_occurred.emit(f"ADS write to {symbol} failed: {e}")

    # -----------------------------------------------------------------------
    # STOP  —  orderly teardown
    # -----------------------------------------------------------------------
    # Stop the timer FIRST, then close the socket. Reverse that order and a
    # tick already queued in the event loop could fire against a closed
    # connection.
    # -----------------------------------------------------------------------
    @Slot()
    def stop(self):
        if self._timer:
            self._timer.stop()
        if self._plc and self._plc.is_open:
            self._plc.close()
        self.connection_changed.emit(False)


# ===========================================================================
# ADS CLIENT  —  the main-thread facade
# ===========================================================================
# This class exists purely so that screen_setup.py never has to think about
# threads. From the outside it looks like a plain object with three signals
# and a couple of methods. All the moveToThread plumbing is hidden in here.
#
# The pattern is worth internalising: the worker knows about ADS but nothing
# about your UI; the UI knows about this facade but nothing about threads.
# It's the same loose-coupling idea as the navigate_to signal on your screens.
# ===========================================================================
class AdsClient(QObject):

    # These mirror the worker's signals one-for-one. Re-emitting rather than
    # exposing self._worker directly means you could swap pyads for Modbus
    # tomorrow and screen_setup.py wouldn't change a line.
    data_updated = Signal(dict)
    connection_changed = Signal(bool)
    error_occurred = Signal(str)

    # Leading underscore = internal. This is the pipe that carries write
    # requests from the main thread into the worker thread.
    _write_requested = Signal(str, object)

    def __init__(self, ams_net_id: str | None, ip_address: str, poll_ms: int = 250):
        super().__init__()

        # --- The three lines that do the actual threading ------------------
        self._thread = QThread()                          # an empty thread + event loop
        self._worker = AdsWorker(ams_net_id, ip_address, poll_ms=poll_ms)
        self._worker.moveToThread(self._thread)           # worker now "lives" there
        # -------------------------------------------------------------------
        # After moveToThread, any slot on _worker invoked via a signal will
        # run on _thread instead of here. Note that calling a worker method
        # DIRECTLY (self._worker.write_tag(...)) would bypass this entirely
        # and run on the main thread — which is exactly the bug this whole
        # structure exists to prevent. Always go through a signal.

        # Forward worker signals out to whoever is listening.
        self._worker.data_updated.connect(self.data_updated)
        self._worker.connection_changed.connect(self.connection_changed)
        self._worker.error_occurred.connect(self.error_occurred)

        # Main thread -> worker thread. Qt sees the objects are on different
        # threads and picks a queued connection automatically.
        self._write_requested.connect(self._worker.write_tag)

        # Fires once the thread's event loop is running, kicking off start().
        self._thread.started.connect(self._worker.start)

    def start(self):
        """Spin up the thread. Nothing talks to the PLC until this is called."""
        self._thread.start()

    def write(self, key: str, value):
        """Queue a write. Returns immediately — does NOT wait for the PLC."""
        self._write_requested.emit(key, value)

    def shutdown(self):
        """
        Call from closeEvent. Without this you get 'QThread: Destroyed while
        thread is still running' on exit, and sometimes a hard crash.

        quit() asks the event loop to exit; wait() blocks until it actually
        has. The 2000ms cap means a wedged socket delays your shutdown by two
        seconds instead of hanging the app forever.
        """
        self._worker.stop()
        self._thread.quit()
        self._thread.wait(2000)