"""Release check: the Windows app starts, and the tray Profile menu switches the slots."""
import os, sys, tempfile
os.environ["APPDATA"] = tempfile.mkdtemp()
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "windows"))
import clickerskey as ck

app = ck.QApplication(["smoke"])
app.setQuitOnLastWindowClosed(False)
ck.App.start_watcher = lambda self: None        # no global mouse hook on a build machine
ck.save_profile("Smoke test profile", [{"label": "Cut", "type": "keys", "keys": "Control_L+x", "cmd": ""}])
server = ck.QLocalServer()
server.listen("ck-smoke-%d" % os.getpid())
a = ck.App(True, server)


def pick(name):
    [x for x in a.profile_menu.actions() if x.text() == name][0].trigger()
    for _ in range(5):
        app.processEvents()
    assert [x.text() for x in a.profile_menu.actions() if x.isChecked()] == [name]


assert [x.text() for x in a.menu.actions()][1] == "Profile"
pick("Smoke test profile")
assert [x["label"] for x in a.cfg["actions"]] == ["Cut"]
pick("Default")
print("smoke test passed", flush=True)
os._exit(0)
