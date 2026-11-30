from PySide6.QtWidgets import QAbstractItemView, QFrame, QGridLayout, QLabel, QHBoxLayout, QHeaderView, QSizePolicy, QStyledItemDelegate, QTableWidgetItem, QVBoxLayout, QWidget, QAbstractScrollArea, QStyleOptionViewItem, QStyle
from PySide6.QtCore import Qt, Signal, QFile, Slot
from PySide6.QtUiTools import QUiLoader 
from ui.pages.touch_dialogs import TouchKeypad
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtCore import QRectF, Qt
from datetime import datetime
import math
import time

# Function to format fault timestamps
def format_fault_time(ts: str) -> str:
    """'DT#2026-10-12-14:39:00' or '2026-10-06-13:12:55.762' -> '2026-10-12 14:39:00'"""
    if not ts:
        return ""                                   # empty fault slot
    ts = ts.removeprefix("DT#")
    for fmt in ("%Y-%m-%d-%H:%M:%S", "%Y-%m-%d-%H:%M:%S.%f"):
        try:
            return datetime.strptime(ts, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return ts                                       # unexpected format: show it as-is rather than crash

# Delegate for painting alarm tags in the fault table
class AlarmTagDelegate(QStyledItemDelegate):
    TAG_W = 5          # bar width
    TAG_INSET = 4      # gap from table edge and from top/bottom of the row
    TEXT_GAP = 10      # gap between bar and text
    TAG_COLOR = QColor("#c62828")
    PLACEHOLDER_COLOR = QColor("#777777")
    PLACEHOLDER = "placeholder"     # Qt.UserRole marker for the "No active faults" row

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text

        # 1. draw the cell background/border with no text
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        if not text:
            return

        # "No active faults": centered grey text, no tag
        if index.data(Qt.UserRole) == self.PLACEHOLDER:
            painter.save()
            painter.setPen(self.PLACEHOLDER_COLOR)
            painter.setFont(opt.font)
            painter.drawText(option.rect, Qt.AlignCenter, text)
            painter.restore()
            return

        r = option.rect
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)

        # 2. rounded tag
        tag = QRectF(r.left() + self.TAG_INSET, r.top() + self.TAG_INSET,
                     self.TAG_W, r.height() - 2 * self.TAG_INSET)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.TAG_COLOR)
        painter.drawRoundedRect(tag, self.TAG_W / 2, self.TAG_W / 2)

        # 3. text, offset past the tag, with "..." if it doesn't fit
        text_rect = r.adjusted(self.TAG_INSET + self.TAG_W + self.TEXT_GAP, 0, -4, 0)
        painter.setPen(opt.palette.color(QPalette.Text))
        painter.setFont(opt.font)
        elided = opt.fontMetrics.elidedText(text, Qt.ElideRight, text_rect.width())
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)

        painter.restore()

class RunScreen(QWidget):
    # EXAMPLE BUTTON HMI_bRun = Signal(bool)          # carries the checked state
    flow_setpoint_changed = Signal(float)   # SLM, emitted when the operator commits a value
    ses_toggled = Signal(bool)   # True = SES On requested, False = SES Off requested
    delivery_toggled = Signal(bool)   # True = Delivery On requested, False = Delivery Off requested
    reset_clicked = Signal()   # emitted when the reset button is clicked
    SETPOINT_SETTLE_S = 2.0   # after sending a setpoint, wait this long for the PLC to show it
    DELIVERY_UNLOCKED_STATES = {"SteamFlowing"}   # states where the Delivery button can be used
    # GVL_HMI.stHmiSetpoints.bSetRemoteMode (BYTE): who has the Run page controls
    MODE_LOCAL = 0
    MODE_DB15 = 2
    REMOTE_BANNER = {1: "REMOTE: EIP", 2: "REMOTE: DB15"}

    SES_UNLOCKED_STATES = {"SteamFlowing", "SesOff", "CheckIfHot", "FillWater", "PurgeVessel",
                           "SetDiffPressure", "InitMain"}   # states where the SES button can be used
    SES_ON_STATES = SES_UNLOCKED_STATES - {"SesOff"}   # same list minus SesOff: "is the system on?"

    def __init__(self):
        super().__init__()
        self._setup_ui()

    def _setup_ui(self):
        # 1. Open the .ui file safely
        #ui_file_path = "ui/resources/RunPage_widget.ui"                ui_file_path = "ui/resources/RunPage_widget.ui"
        ui_file_path = "ui/resources/RunPage_widget.ui"
        ui_file = QFile(ui_file_path)

        # 2. Instantiate the loader and load the layout
        loader = QUiLoader()
        #ui_widget = loader.load(ui_file, self)
        self.ui = loader.load(ui_file, self)
        ui_file.close()

        # Wrap ui_widget in a layout on self instead of stripping its layout
        container_layout = QVBoxLayout(self)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.addWidget(self.ui)



        # "Set flow" opens a number pad; the setpoint is capped to the model's rated flow
        self.ui.btn_SetFlow.clicked.connect(self._on_set_flow_clicked)
        self._model_slm = 25           # 102B-25 until the PLC reports the size
        self._pending_sp = None        # setpoint just sent, not yet read back from the PLC
        self._pending_until = 0.0

        # InitMain startup checklist: display only, the PLC decides
        self._init_checks = (
            (self.ui.chk_InitSpaFlush, "PLC_bInitSpaFlushed"),
            (self.ui.chk_InitSpaTemp,  "PLC_bInitTempInBand"),
            (self.ui.chk_InitFlow,     "PLC_bInitFlowInBand"),
        )
        for chk, _key in self._init_checks:
            chk.setTristate(True)                                # "partly checked" = PLC doesn't publish it
            chk.setAttribute(Qt.WA_TransparentForMouseEvents)    # taps go through; operators can't tick it

        self._flush_width_fixed = False

        self._build_db15_panel()

        # setup fault table
        ROW_H = 30
        t = self.ui.tableWidget
        t.setColumnCount(2)
        t.setRowCount(5)
        t.setFixedHeight(ROW_H * t.rowCount() + 2 * t.frameWidth())
        t.horizontalHeader().setVisible(False)
        t.verticalHeader().setVisible(False)
        t.setShowGrid(False)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setItemDelegateForColumn(0, AlarmTagDelegate(t))   
        self._last_faults = None

        # buttons request a change; what they show comes from the PLC in update_values
        self._ses_on = False
        self._delivery_on = False
        self.ui.PLC_bCmdSes.clicked.connect(self._on_ses_clicked)
        self.ui.PLC_bCmdDelivery.clicked.connect(self._on_delivery_clicked)

        # set up reset signal
        self.ui.PLC_bCmdReset.clicked.connect(self.reset_clicked.emit)

    @Slot(dict)
    def update_values(self, values: dict):
        # Two decimals, like the setpoint. The PLC sends a 32-bit REAL, so str()
        # would show e.g. 0.1 as "0.10000000149011612" and widen the whole
        # window past the 800px screen.
        # filtered flow (rFlowFiltered); raw rFlowActual on a PLC program without it
        flow = values.get("PLC_rFlowFiltered")
        if flow is None:
            flow = values["PLC_nSteamFlowMeasured"]
        self.ui.PLC_nSteamFlowMeasured.setText(f"{flow:.2f}")

        faults = tuple((values[f"PLC_sFault{i}"], values[f"PLC_sFaultTime{i}"]) for i in range(1, 6))
        if faults != self._last_faults:          # only redraw when the list actually changes
            self._last_faults = faults
            t = self.ui.tableWidget
            t.clearContents()
            t.clearSpans()
            active = [(name, ts) for name, ts in faults if name]
            if not active:
                # one row spanning both columns, drawn grey and untagged by AlarmTagDelegate
                item = QTableWidgetItem("No active faults")
                item.setData(Qt.UserRole, AlarmTagDelegate.PLACEHOLDER)
                t.setSpan(0, 0, 1, 2)
                t.setItem(0, 0, item)
            for row, (name, ts) in enumerate(active):
                t.setItem(row, 0, QTableWidgetItem(name))
                time_item = QTableWidgetItem(format_fault_time(ts))
                time_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)   # right justify
                t.setItem(row, 1, time_item)

        # -50 only when its size bit alone is set; otherwise (incl. "Model not
        # set") use the -25 range, the safer of the two.
        is_50 = values.get("PLC_bSetSize50L") and not values.get("PLC_bSetSize25L")
        self._model_slm = 50 if is_50 else 25
        self._show_setpoint(values["PLC_nSteamFlowStpt"])

        state = values["PLC_sMachineState"]
        self._show_init_checks(state, values)
        # Remote (EtherNet/IP or DB15, set on the System page): the tool owns these, so lock them here.
        # A missing tag reads as Local so the page still works before the PLC has the variable.
        mode = values.get("PLC_nControlMode", self.MODE_LOCAL)
        local = mode == self.MODE_LOCAL
        self.ui.PLC_bCmdSes.setEnabled(local and state in self.SES_UNLOCKED_STATES)
        self.ui.PLC_bCmdDelivery.setEnabled(local and state in self.DELIVERY_UNLOCKED_STATES)
        self.ui.PLC_bCmdReset.setEnabled(local)
        self.ui.btn_SetFlow.setEnabled(local)     # stays visible, locked like the others
        self.ui.lbl_RemoteBanner.setVisible(not local)
        self._show_db15(mode == self.MODE_DB15, values)
        self.ui.lbl_RemoteBanner.setText(self.REMOTE_BANNER.get(mode, "REMOTE CONTROL"))

        # buttons follow the PLC: a fault or reset turns them off on its own
        self._ses_on = state in self.SES_ON_STATES
        # Delivery is its own request in the PLC (off each time steam starts
        # flowing), so follow the PLC's delivery feedback, not the state.
        self._delivery_on = bool(values["PLC_bDeliveryActive"])
        self._show_toggle(self.ui.PLC_bCmdSes, self._ses_on, "System Enabled", "System Disabled")
        self._show_toggle(self.ui.PLC_bCmdDelivery, self._delivery_on, "Delivery Enabled", "Delivery Disabled")


    # ---- DB15 signal panel ---------------------------------------------------
    # GVL_REMOTE_DB15, display only. Shown between the flow readout and Set flow
    # while DB15 mode is selected. The two analog INTs are shown in volts.
    DB15_INPUTS = (
        ("PLC_bDb15RemoteEnable",   "Remote"),
        ("PLC_bDb15SesEnable",      "System"),
        ("PLC_bDb15DeliveryEnable", "Delivery"),
        ("PLC_bDb15FaultReset",     "Reset"),
        ("PLC_bDb15AutofillEnable", "Autofill"),
    )
    DB15_OUTPUTS = (
        ("PLC_bDb15RemoteActive",   "Active"),
        ("PLC_bDb15SystemOk",       "System OK"),
        ("PLC_bDb15SteamFlowing",   "Flowing"),
        ("PLC_bDb15AtSetpoint",     "At setpt"),
    )
    DB15_VALUES = (                   # analog, one full-width row each, shown 0-5 V
        ("PLC_nDb15SetFlow",        "Set flow in"),
        ("PLC_nDb15FlowMeasured",   "Flow out"),
    )
    DB15_ON, DB15_OFF = "#3ddc68", "#5a5a5a"
    # DB15 analog: the PLC scales both with 16383 counts = full scale (MAIN, FB_Hmi) = 5 V
    DB15_FULL_COUNTS = 16383
    DB15_FULL_VOLTS = 5.0

    def _build_db15_panel(self):
        frame = QFrame()
        frame.setObjectName("frm_Db15Status")
        frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)
        title = QLabel("DB15 signals")
        title.setObjectName("lbl_Db15Title")
        lay.addWidget(title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        self._db15_labels = {}
        for col, (head, rows) in enumerate((("In", self.DB15_INPUTS), ("Out", self.DB15_OUTPUTS))):
            h = QLabel(head)
            h.setObjectName("lbl_Db15Head")
            grid.addWidget(h, 0, col)
            for r, (key, name) in enumerate(rows, start=1):
                lbl = QLabel()
                lbl.setObjectName("lbl_Db15Sig")
                lbl.setTextFormat(Qt.RichText)
                grid.addWidget(lbl, r, col)
                self._db15_labels[key] = (lbl, name)
        row = len(self.DB15_INPUTS) + 1
        for key, name in self.DB15_VALUES:
            lbl = QLabel(name)
            lbl.setObjectName("lbl_Db15Sig")
            val = QLabel()
            val.setObjectName("lbl_Db15Value")
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(lbl, row, 0)
            grid.addWidget(val, row, 1)
            self._db15_labels[key] = (val, None)
            row += 1
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        frame.setVisible(False)
        # between the flow readout column and the Set flow column; takes the spare width
        self.ui.horizontalLayout_2.insertWidget(1, frame, 1)
        self._db15_frame = frame
        self._db15_last = None

    def _show_db15(self, show: bool, values: dict):
        self._db15_frame.setVisible(show)
        if not show:
            return
        snap = tuple(values.get(k) for k in self._db15_labels)
        if snap == self._db15_last:                  # only redraw on a change
            return
        self._db15_last = snap
        for key, (lbl, name) in self._db15_labels.items():
            v = values.get(key)
            if name is None:
                lbl.setText("—" if v is None else f"{v / self.DB15_FULL_COUNTS * self.DB15_FULL_VOLTS:.1f} V")
            else:
                if v is None:                        # PLC program doesn't have this tag
                    lbl.setText(f'<span style="color:{self.DB15_OFF}">○</span> {name}')
                else:
                    lbl.setText(f'<span style="color:{self.DB15_ON if v else self.DB15_OFF}">●</span> {name}')

    @Slot()
    def _on_set_flow_clicked(self):
        top = self._model_slm
        typed = TouchKeypad.get_value(self, f"Flow setpoint (0 - {top} SLM)", "decimal",
                                      self.ui.PLC_nSteamFlowStpt.text(), fill=True)
        if typed is None:
            return                            # cancelled
        try:
            sp = float(typed)
        except ValueError:
            return
        sp = min(max(sp, 0.0), float(top))    # cap to the selected model: 25 or 50 SLM
        self._send_setpoint(sp)

    def _send_setpoint(self, sp: float):
        self._pending_sp = sp
        self._pending_until = time.monotonic() + self.SETPOINT_SETTLE_S
        self.ui.PLC_nSteamFlowStpt.setText(f"{sp:.1f}")
        self.flow_setpoint_changed.emit(sp)

    INIT_CHECK_STATE = "InitMain"   # the box only shows in this state
    SPA_FLUSH_CYCLES = 20           # FB_SpaFlush.nFlushCycles: crossings needed to finish the flush

    def _show_init_checks(self, state: str, values: dict):
        """SPA Flush / SPA Temp / Flow: the three conditions InitMain waits for
        before it moves to SteamFlowing."""
        show = state == self.INIT_CHECK_STATE
        self.ui.frm_InitChecklist.setVisible(show)
        if not show:
            return
        for chk, key in self._init_checks:
            value = values.get(key)
            if value is None:
                chk.setCheckState(Qt.PartiallyChecked)
                chk.setToolTip("The PLC program doesn't publish this yet.")
            else:
                chk.setCheckState(Qt.Checked if value else Qt.Unchecked)
                chk.setToolTip("")

        # flush progress, e.g. "Flush 7/20" (just "Flush" if the PLC doesn't publish the count)
        chk = self.ui.chk_InitSpaFlush
        if not self._flush_width_fixed:       # room for the widest text, so the box doesn't resize as it counts
            chk.setText(f"Flush {self.SPA_FLUSH_CYCLES}/{self.SPA_FLUSH_CYCLES}")
            chk.ensurePolished()
            chk.setMinimumWidth(chk.sizeHint().width())
            self._flush_width_fixed = True
        count = values.get("PLC_nSpaCrossings")
        chk.setText(
            "Flush" if count is None else f"Flush {min(count, self.SPA_FLUSH_CYCLES)}/{self.SPA_FLUSH_CYCLES}")

    def _show_setpoint(self, sp):
        """Show the PLC's flow setpoint (GVL_HMI.stHmiSetpoints.rSetFlow) on the
        number, so a setpoint set elsewhere (EtherNet/IP, DB15, or before a
        restart) appears here too."""
        if sp is None or math.isnan(sp):
            return
        if self._pending_sp is not None:
            if abs(sp - self._pending_sp) < 0.01 or time.monotonic() > self._pending_until:
                self._pending_sp = None       # PLC has it (or gave up waiting): follow the PLC again
            else:
                return                        # write still on its way: keep showing what was sent
        self.ui.PLC_nSteamFlowStpt.setText(f"{sp:.1f}")   # the number always shows the PLC's value

    def _on_ses_clicked(self):
        self.ui.PLC_bCmdSes.setChecked(self._ses_on)        # undo the tap's own flip; PLC decides
        self.ses_toggled.emit(not self._ses_on)

    def _on_delivery_clicked(self):
        self.ui.PLC_bCmdDelivery.setChecked(self._delivery_on)
        self.delivery_toggled.emit(not self._delivery_on)

    @staticmethod
    def _show_toggle(btn, on: bool, on_text: str, off_text: str):
        btn.setChecked(on)
        btn.setText(on_text if on else off_text)