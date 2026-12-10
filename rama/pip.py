"""Picture-in-Picture: the tab's page is moved into a small always-on-top
window and its largest video is stretched to fill it, so playback never
restarts. 'Back to tab' puts everything back."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QSizeGrip, QVBoxLayout, QWidget)

ENTER_JS = r"""
(function(){
 if(window.__ramaPip) return 'ok';
 var vs=[].slice.call(document.querySelectorAll('video')).filter(function(v){return v.videoWidth>0;});
 if(!vs.length) return 'none';
 vs.sort(function(a,b){return b.videoWidth*b.videoHeight-a.videoWidth*a.videoHeight;});
 var v=vs.filter(function(x){return !x.paused;})[0]||vs[0];
 var playing=!v.paused, t=v.currentTime;
 var st=document.createElement('style'); st.id='__rama_pip_css';
 st.textContent='html,body{overflow:hidden!important;background:#000!important}'+
  'body>*:not(video.__rama_pip_v){visibility:hidden!important}'+
  'video.__rama_pip_v{position:fixed!important;inset:0!important;width:100vw!important;height:100vh!important;'+
  'max-width:none!important;max-height:none!important;z-index:2147483647!important;background:#000!important;'+
  'object-fit:contain!important;visibility:visible!important;transform:none!important;margin:0!important}';
 document.documentElement.appendChild(st);
 window.__ramaPip={v:v,parent:v.parentNode,next:v.nextSibling,controls:v.controls,
   cls:v.className,style:v.getAttribute('style')};
 v.className=(v.className?v.className+' ':'')+'__rama_pip_v';
 document.body.appendChild(v);                      // escape transformed / clipped ancestors
 v.controls=true;
 if(playing){var p=v.play(); if(p&&p.catch)p.catch(function(){});}
 return 'ok';
})();
"""

EXIT_JS = r"""
(function(){
 var s=window.__ramaPip; if(!s) return;
 var v=s.v, playing=!v.paused;
 var st=document.getElementById('__rama_pip_css'); if(st) st.remove();
 v.className=s.cls; v.controls=s.controls;
 if(s.style===null) v.removeAttribute('style'); else v.setAttribute('style',s.style);
 try{ if(s.parent) s.parent.insertBefore(v,s.next); }catch(e){}
 if(playing){var p=v.play(); if(p&&p.catch)p.catch(function(){});}
 window.__ramaPip=null;
})();
"""

PLAY_TOGGLE_JS = r"""
(function(){
 var v=window.__ramaPip&&window.__ramaPip.v;
 if(!v)return 'unavailable';
 if(v.paused){var p=v.play();if(p&&p.catch)p.catch(function(){});return 'playing';}
 v.pause();return 'paused';
})();
"""


class PipWindow(QWidget):
    def __init__(self, win, view):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.win, self.view = win, view
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)
        self.setAutoFillBackground(True)
        self.setStyleSheet("background:#101012;border-radius:14px;")
        self.setMinimumSize(280, 190)
        self.resize(420, 262)
        self._drag = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QFrame()
        frame.setObjectName("pipFrame")
        frame.setStyleSheet("QFrame#pipFrame{background:#101012;border:1px solid #555;"
                            "border-radius:14px;} QLabel{color:#ddd;background:#101012;}")
        outer.addWidget(frame)
        v = QVBoxLayout(frame)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(4)
        bar = QHBoxLayout()
        self.title = QLabel(view.title_text[:44] or "Picture in Picture")
        bar.addWidget(self.title, 1)
        self.play_button = QPushButton("Pause")
        self.play_button.setObjectName("mini")
        self.play_button.setToolTip("Pause or resume the video")
        self.play_button.clicked.connect(self.toggle_playback)
        bar.addWidget(self.play_button)
        back = QPushButton("Back to tab")
        back.setObjectName("mini")
        back.clicked.connect(lambda: win.exit_pip(view))
        bar.addWidget(back)
        close = QPushButton("×")
        close.setObjectName("mini")
        close.setToolTip("Return video to its tab and close PiP")
        close.clicked.connect(self.close)
        bar.addWidget(close)
        v.addLayout(bar)
        v.addWidget(view, 1)
        grip = QHBoxLayout()
        grip.addStretch(1)
        grip.addWidget(QSizeGrip(self))
        v.addLayout(grip)
        scr = win.screen().availableGeometry()
        self.move(scr.right() - self.width() - 24, scr.bottom() - self.height() - 24)
        view.titleChanged.connect(self.update_title)

    def take_view(self):
        self.view.setParent(None)

    def update_title(self, title):
        self.title.setText((title or "Picture in Picture")[:44])

    def toggle_playback(self):
        self.view.page().runJavaScript(
            PLAY_TOGGLE_JS,
            lambda state: self.play_button.setText(
                "Play" if state == "paused" else "Pause"))

    # drag the window by its (non-video) edges / title bar
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and e.position().y() < 40:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def closeEvent(self, e):
        if self.view.pip is self:
            self.win.exit_pip(self.view, closing=True)
        super().closeEvent(e)
