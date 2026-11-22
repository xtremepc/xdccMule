"""The real entry point must quit cleanly: rc 0 and no Qt teardown warnings/crash."""
import os
import subprocess
import sys
import textwrap

SCRIPT = textwrap.dedent("""
    import sys
    from pathlib import Path
    from PySide6.QtCore import QTimer
    import xdccmule.__main__ as entry
    from xdccmule.ui import main_window

    import xdccmule.core.news as news

    async def no_news(url, client=None, timeout=10.0):      # never the real site
        return news.News()
    news.fetch_news = no_news

    base = Path(sys.argv[1])
    # keep the user's real AppData/Downloads untouched
    entry._location = lambda kind: base / str(kind.value)
    show = main_window.MainWindow.show

    def show_then_close(self):
        show(self)
        QTimer.singleShot(1000, self.close)
    main_window.MainWindow.show = show_then_close
    entry.main()
    print("MAIN-RETURNED")
""")


def test_app_quits_cleanly(tmp_path):
    # the original exit crash was ~30% non-deterministic: one run is probabilistic coverage
    home = tmp_path / "home"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", HOME=str(home),
               XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local/share"),
               XDG_CACHE_HOME=str(home / ".cache"))
    proc = subprocess.run([sys.executable, "-c", SCRIPT, str(tmp_path / "app")], env=env,
                          capture_output=True, text=True, timeout=60)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "MAIN-RETURNED" in out
    assert "shared QObject" not in out
    assert list((tmp_path / "app").rglob("queue.json")), out
