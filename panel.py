#!/usr/bin/python3
import sys,json
from pathlib import Path
from PyQt6.QtCore import QProcess
from PyQt6.QtWidgets import QApplication,QWidget,QVBoxLayout,QLabel,QPushButton,QComboBox,QSpinBox,QColorDialog
class Panel(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RGL Pebble Nova Linux")
        self.resize(420,360)
        layout=QVBoxLayout(self)
        self.status=QLabel("Connect your Pebble Nova and refresh.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.controls=[]
        for label,action in [("Refresh / discover","state"),("RGB on","on"),("RGB off","off")]:
            b=QPushButton(label); layout.addWidget(b); b.clicked.connect(lambda _,a=action:self.run(a)); self.controls.append(b)
        self.presets=QComboBox()
        for i,name in enumerate(["Chasers","Aurora","Level meter","Pulsing","Wave","Color cycle"],1): self.presets.addItem(name,i)
        layout.addWidget(self.presets)
        self.effect=QPushButton("Apply effect"); layout.addWidget(self.effect); self.effect.clicked.connect(lambda:self.run("preset",self.presets.currentData()))
        self.brightness=QSpinBox(); self.brightness.setRange(32,224); layout.addWidget(self.brightness)
        self.level=QPushButton("Apply brightness"); layout.addWidget(self.level); self.level.clicked.connect(lambda:self.run("brightness",self.brightness.value()))
        self.color=QPushButton("Choose color"); layout.addWidget(self.color); self.color.clicked.connect(self.pick)
        self.process=QProcess(self); self.process.finished.connect(self.done); self.process.errorOccurred.connect(self.failed)
        self.enable({})
    def enable(self,data):
        for b in self.controls: b.setEnabled(True)
        self.effect.setEnabled(bool(data.get("on")))
        self.level.setEnabled(bool(data.get("capabilities",{}).get("brightness")))
        self.color.setEnabled(bool(data.get("capabilities",{}).get("color")))
    def pick(self):
        c=QColorDialog.getColor(parent=self)
        if c.isValid(): self.run("color",c.name()[1:])
    def run(self,action,value=None):
        if self.process.state()!=QProcess.ProcessState.NotRunning:return
        for b in self.controls+[self.effect,self.level,self.color]: b.setEnabled(False)
        self.status.setText("Communicating with device…")
        self.process.start("/usr/bin/python3",[str(Path(__file__).with_name("rgl_pebble_rgb.py")),action]+([] if value is None else [str(value)]))
    def failed(self,error):
        self.status.setText("Process error: "+str(error)); self.enable({})
    def done(self,*args):
        try:
            r=json.loads(bytes(self.process.readAllStandardOutput()))
            if not r["ok"]: raise ValueError(r["error"])
            d=r["data"]; self.status.setText("Verified RGB: "+("ON" if d["on"] else "OFF")+" | brightness "+str(d["brightness_raw"]))
            if 1<=d["preset"]<=6:self.presets.setCurrentIndex(d["preset"]-1)
            self.brightness.setValue(d["brightness_raw"]); self.enable(d)
        except Exception as e:self.status.setText(str(e)); self.enable({})
if __name__=="__main__":
    app=QApplication(sys.argv); w=Panel(); w.show()
    if "--smoke-test" in sys.argv: sys.exit(0)
    sys.exit(app.exec())
