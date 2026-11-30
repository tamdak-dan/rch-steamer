import os
import sys

# The UI loads its .ui and .qss files with paths like "ui/resources/...",
# which are relative to the project folder. Switch to that folder first so
# the app works no matter where it's launched from (e.g. a boot service).
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from ui.screen_setup import MainWindow

# Set by deploy/kiosk-launch.sh on the Raspberry Pi. When it's not set
# (e.g. running on your desktop), the app opens as a normal window.
KIOSK = os.environ.get("RCH_KIOSK") == "1"
SCREEN_W, SCREEN_H = 800, 480


def check_fits_screen(window):
    need = window.minimumSizeHint()
    if need.width() > SCREEN_W or need.height() > SCREEN_H:
        print(f"WARNING: the HMI needs at least {need.width()}x{need.height()} px "
              f"but the screen is {SCREEN_W}x{SCREEN_H}; the edges will be cut off "
              f"on the Pi. Reduce minimum sizes, margins or spacing.", file=sys.stderr)


def main():
    # 0. On Linux, pyads needs to know this machine's own AMS Net ID before it
    #    opens a connection. The Pi's launcher sets it (Pi IP + ".1.1").
    local_net_id = os.environ.get("RCH_LOCAL_AMS_NETID")
    if local_net_id and sys.platform.startswith("linux"):
        import pyads
        pyads.set_local_address(local_net_id)

    # 1. Initialize the Qt Application framework
    app = QApplication(sys.argv)

    # 2. Create the main window instance (which builds the tabs internally)
    window = MainWindow()


    # 3. Render the window. On the Pi: full screen, no mouse pointer.
    if KIOSK:
        app.setOverrideCursor(Qt.BlankCursor)
        # Never grow past the screen. If a page ever needs more room than
        # 800x480 (e.g. a panel appears with wider text), its contents get
        # squeezed instead of the whole window sliding off the edge.
        window.setMaximumSize(SCREEN_W, SCREEN_H)
        window.showFullScreen()
    else:
        window.show()

    # Every screen must fit the 800x480 display. If the layout's minimum size
    # is bigger, Qt can grow the window past the screen edge (the bottom gets
    # cut off). On a PC the window just grows, so warn where it's visible.
    # Checked just after showing: style sheet sizes only apply once shown.
    QTimer.singleShot(0, lambda: check_fits_screen(window))

    # 4. Start the clean event loop execution
    sys.exit(app.exec())


# The __main__ safety check ensuring this script was run directly
if __name__ == "__main__":
    main()
