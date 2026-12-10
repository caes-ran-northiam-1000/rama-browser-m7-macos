"""Web profiles, injected scripts and runtime-applied settings."""
import os
import json

from .startup_trace import trace

trace("import.profiles.qtcore.begin")
from PySide6.QtCore import QLibraryInfo
trace("import.profiles.qtcore.end")


def _is_dictionary_directory(path):
    if not path or not os.path.isdir(path):
        return False
    try:
        return any(name.endswith(".bdic") for name in os.listdir(path))
    except OSError:
        return False


def find_webengine_dictionaries():
    """Find packaged Chromium dictionaries before QtWebEngine is initialized."""
    override = os.environ.get("QTWEBENGINE_DICTIONARIES_PATH", "")
    if _is_dictionary_directory(override):
        return os.path.abspath(override)
    data_path = QLibraryInfo.path(QLibraryInfo.LibraryPath.DataPath)
    libraries_path = QLibraryInfo.path(QLibraryInfo.LibraryPath.LibrariesPath)
    candidates = (
        os.path.join(data_path, "qtwebengine_dictionaries"),
        os.path.join(data_path, "resources", "qtwebengine_dictionaries"),
        os.path.join(os.path.dirname(data_path), "Resources",
                     "qtwebengine_dictionaries"),
        os.path.join(libraries_path, "QtWebEngineCore.framework", "Resources",
                     "qtwebengine_dictionaries"),
        os.path.join(data_path, "lib", "QtWebEngineCore.framework",
                     "Resources", "qtwebengine_dictionaries"),
        os.path.join(os.path.dirname(__file__), "qtwebengine_dictionaries"),
    )
    for path in candidates:
        if _is_dictionary_directory(path):
            return os.path.abspath(path)
    if override:
        os.environ.pop("QTWEBENGINE_DICTIONARIES_PATH", None)
    return ""


WEBENGINE_DICTIONARIES = find_webengine_dictionaries()
if WEBENGINE_DICTIONARIES:
    os.environ["QTWEBENGINE_DICTIONARIES_PATH"] = WEBENGINE_DICTIONARIES


def configure_spellchecking(profile):
    """Enable WebEngine spellchecking only when usable dictionaries are installed."""
    enabled = bool(WEBENGINE_DICTIONARIES)
    if enabled:
        profile.setSpellCheckEnabled(True)
    return enabled

trace("import.profiles.webengine.begin")
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineScript, QWebEngineSettings
trace("import.profiles.webengine.end")
trace("import.profiles.qtgui.begin")
from PySide6.QtGui import QColor
trace("import.profiles.qtgui.end")
from PySide6.QtWidgets import QApplication

from . import state
from .blocker import Blocker
from .config import CACHE_DIR, DATA_DIR, FONT_SCRIPT_NAME, PW_SCRIPT_NAME
from .repository import Repository
from .fonts import build_font_js
from .notify import install_web_presenter
from .security import PASSWORD_JS, webchannel_source
from .util import pref_bool, pref_int, pref_json, pref_str

SW = QWebEngineScript.ScriptWorldId
DIRTY_SCRIPT_NAME = "rama-unsaved-change-tracker"
DIRTY_TRACKER_SCRIPT = """
(() => {
  if (window.__ramaDirtyTrackerInstalled) return;
  window.__ramaDirtyTrackerInstalled = true;
  window.__ramaDirtyContent = false;
  const initial = new WeakMap();
  const dirty = new Set();
  const value = el => {
    if (el.isContentEditable) return el.innerHTML;
    if (el.type === 'checkbox' || el.type === 'radio') return el.checked;
    if (el.tagName === 'SELECT')
      return [...el.options].map(option => option.selected);
    return el.value;
  };
  const original = el => {
    if (el.isContentEditable) return initial.get(el);
    if (el.type === 'checkbox' || el.type === 'radio') return el.defaultChecked;
    if (el.tagName === 'SELECT')
      return [...el.options].map(option => option.defaultSelected);
    return el.defaultValue;
  };
  const editable = el => el instanceof HTMLElement &&
    (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
  document.addEventListener('beforeinput', event => {
    const el = event.target;
    if (editable(el) && el.isContentEditable && !initial.has(el))
      initial.set(el, value(el));
  }, true);
  const update = event => {
    const el = event.target;
    if (!editable(el)) return;
    const before = original(el);
    if (before === undefined) return;
    const after = value(el);
    const changed = JSON.stringify(after) !== JSON.stringify(before);
    if (changed) dirty.add(el);
    else dirty.delete(el);
    window.__ramaDirtyContent = dirty.size > 0;
  };
  document.addEventListener('input', update, true);
  document.addEventListener('change', update, true);
})();
"""


def _num(v):
    return int(getattr(v, "value", v))


APP_WORLD = _num(SW.ApplicationWorld)
MAIN_WORLD = _num(SW.MainWorld)
PRIVACY_SCRIPT_NAME = "rama-site-privacy"
SCROLLBAR_SCRIPT_NAME = "rama-universal-scrollbar"


PALETTE = ["#0a84ff", "#bf5af2", "#30d158", "#ff9f0a", "#ff453a", "#64d2ff", "#ff375f"]


def profile_data_path(profile_id):
    if (not isinstance(profile_id, str) or not profile_id
            or profile_id in (".", "..") or os.path.basename(profile_id) != profile_id):
        raise ValueError("Invalid browser profile id.")
    return os.path.join(DATA_DIR, "profiles", profile_id)


def profile_cache_path(profile_id):
    if (not isinstance(profile_id, str) or not profile_id
            or profile_id in (".", "..") or os.path.basename(profile_id) != profile_id):
        raise ValueError("Invalid browser profile id.")
    return os.path.join(CACHE_DIR, "profiles", profile_id)


def _copy_cache_contents_missing(source, destination, exclude=()):
    if not os.path.isdir(source):
        return
    os.makedirs(destination, exist_ok=True)
    for name in os.listdir(source):
        if name in exclude:
            continue
        src = os.path.join(source, name)
        if os.path.islink(src):
            continue
        dst = os.path.join(destination, name)
        if os.path.isdir(src):
            Repository.copy_tree_missing(src, dst)
        elif not os.path.exists(dst):
            import shutil
            shutil.copy2(src, dst)


def _migrate_profile_storage(profile_ids):
    if not profile_ids:
        return
    main_id = profile_ids[0]
    Repository.copy_tree_missing(
        os.path.join(DATA_DIR, "profile"), profile_data_path(main_id))
    for index, profile_id in enumerate(profile_ids):
        cache_source = CACHE_DIR if index == 0 else os.path.join(CACHE_DIR, profile_id)
        _copy_cache_contents_missing(
            cache_source, profile_cache_path(profile_id),
            exclude=("profiles",) if index == 0 else ())


class ProfileBook:
    """Browser profiles (name + colour). Each has its own cookies/logins/cache."""

    def __init__(self):
        from .stores import JsonStore
        self.store = JsonStore("profiles.json", [])
        self.first_run = not isinstance(self.store.data, list) or not self.store.data
        for old_id, new_profile_id in self.store.id_mapping.items():
            if old_id in (".", "..") or os.path.basename(old_id) != old_id:
                continue
            Repository.copy_tree_missing(
                os.path.join(DATA_DIR, "profiles", old_id),
                profile_data_path(new_profile_id))
            _copy_cache_contents_missing(
                os.path.join(CACHE_DIR, old_id),
                profile_cache_path(new_profile_id))
        if self.first_run:
            from .util import new_id
            self.store.data = [{"id": new_id(), "name": "Me", "color": PALETTE[0]}]
            self.store.save(notify=False)
        _migrate_profile_storage([p["id"] for p in self.store.data])

    def items(self):
        return self.store.data

    def get(self, pid):
        if pid == "default":
            return self.store.data[0]
        return next((p for p in self.store.data if p["id"] == pid), self.store.data[0])

    def add(self, name, color):
        from .util import new_id
        p = {"id": new_id(), "name": name.strip() or "Profile", "color": color}
        self.store.data.append(p)
        self.store.save()
        return p

    def update(self, pid, name=None, color=None):
        p = self.get(pid)
        if name:
            p["name"] = name.strip()
        if color:
            p["color"] = color
        self.store.save()

    def delete(self, pid):
        if (not self.store.data or self.store.data[0]["id"] == pid
                or len(self.store.data) < 2):
            return False
        self.store.data[:] = [p for p in self.store.data if p["id"] != pid]
        self.store.save()
        import shutil
        shutil.rmtree(profile_data_path(pid), ignore_errors=True)
        shutil.rmtree(profile_cache_path(pid), ignore_errors=True)
        return True


def book():
    if state.PROFILE_BOOK is None:
        state.PROFILE_BOOK = ProfileBook()
    return state.PROFILE_BOOK


def get_profile(pid):
    """The QWebEngineProfile for a browser profile id (created on first use)."""
    profile = book().get(pid)
    profile_id = profile["id"]
    if state.PROFILE is not None and profile_id == state.PROFILE_ID:
        return state.PROFILE
    prof = state.WEB_PROFILES.get(profile_id)
    if prof is None:
        app = QApplication.instance()
        path = profile_data_path(profile_id)
        cache = profile_cache_path(profile_id)
        os.makedirs(path, exist_ok=True)
        os.makedirs(cache, exist_ok=True)
        trace("webengine.profile.construct.begin", profile_id=profile_id)
        prof = QWebEngineProfile("rama-" + profile_id, app)
        trace("webengine.profile.construct.end", profile_id=profile_id)
        prof.setPersistentStoragePath(path)
        prof.setCachePath(cache)
        prof.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
        prof.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        prof.setUrlRequestInterceptor(state.BLOCKER)
        prof.downloadRequested.connect(state.DL_HANDLER)
        install_web_presenter(prof)
        state.WEB_PROFILES[profile_id] = prof
        install_scripts()
        apply_runtime_settings()
    return prof


_cookie_filter = None
_main_cookie_filter = None
_cookie_site_overrides = {}
_block_third_party_cookies = True


def cookie_allowed(is_third_party, first_party_host="", block_third_party=True,
                  site_overrides=None):
    """Return whether a cookie passes the configured first/third-party policy."""
    if not is_third_party:
        return True
    host = str(first_party_host or "").lower().strip(".")
    while host:
        options = (site_overrides or {}).get(host, {})
        if isinstance(options, dict) and "block_third_party_cookies" in options:
            return not bool(options["block_third_party_cookies"])
        _, _, host = host.partition(".")
    return not block_third_party


def _cookie_filter_request(request, private=False):
    if private and bool(request.thirdParty):
        return False
    first_party_url = request.firstPartyUrl
    return cookie_allowed(
        bool(request.thirdParty), first_party_url.host(),
        _block_third_party_cookies,
        _cookie_site_overrides)


def profiles():
    return [p for p in [state.PROFILE, state.PRIVATE_PROFILE,
                        *state.WEB_PROFILES.values()] if p]


def make_profiles(download_handler):
    app = QApplication.instance()
    main_profile = book().items()[0]
    main_profile_id = main_profile["id"]
    data_path = profile_data_path(main_profile_id)
    cache_path = profile_cache_path(main_profile_id)
    os.makedirs(data_path, exist_ok=True)
    os.makedirs(cache_path, exist_ok=True)

    trace("webengine.profile.construct.begin", profile_id=main_profile_id)
    main = QWebEngineProfile("rama-" + main_profile_id, app)
    trace("webengine.profile.construct.end", profile_id=main_profile_id)
    main.setPersistentStoragePath(data_path)
    main.setCachePath(cache_path)
    main.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    main.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
    trace("webengine.private_profile.construct.begin")
    private = QWebEngineProfile(app)          # no name = off the record
    trace("webengine.private_profile.construct.end")

    # Incognito: nothing persisted, and third-party cookies are always refused.
    private.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    global _cookie_filter
    _cookie_filter = lambda req: _cookie_filter_request(req, private=True)
    private.cookieStore().setCookieFilter(_cookie_filter)

    state.BLOCKER = Blocker()
    for p in (main, private):
        p.setUrlRequestInterceptor(state.BLOCKER)
        p.downloadRequested.connect(download_handler)
        install_web_presenter(p)
    state.DL_HANDLER = download_handler
    state.PROFILE, state.PRIVATE_PROFILE = main, private
    state.PROFILE_ID = main_profile_id
    install_scripts()
    apply_runtime_settings()


def install_scripts():
    pw_src = webchannel_source()
    for p in profiles():
        col = p.scripts()
        for name in (PW_SCRIPT_NAME, SCROLLBAR_SCRIPT_NAME):
            for s in col.find(name):
                col.remove(s)
        for s in col.find(DIRTY_SCRIPT_NAME):
            col.remove(s)
        dirty_script = QWebEngineScript()
        dirty_script.setName(DIRTY_SCRIPT_NAME)
        dirty_script.setSourceCode(DIRTY_TRACKER_SCRIPT)
        dirty_script.setInjectionPoint(
            QWebEngineScript.InjectionPoint.DocumentCreation)
        dirty_script.setWorldId(MAIN_WORLD)
        dirty_script.setRunsOnSubFrames(False)
        col.insert(dirty_script)
        scrollbar_script = QWebEngineScript()
        scrollbar_script.setName(SCROLLBAR_SCRIPT_NAME)
        scrollbar_script.setSourceCode(scrollbar_theme_script())
        scrollbar_script.setInjectionPoint(
            QWebEngineScript.InjectionPoint.DocumentCreation)
        scrollbar_script.setWorldId(MAIN_WORLD)
        scrollbar_script.setRunsOnSubFrames(True)
        col.insert(scrollbar_script)
        if pw_src:
            s = QWebEngineScript()
            s.setName(PW_SCRIPT_NAME)
            s.setSourceCode(pw_src + "\n" + PASSWORD_JS)
            s.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
            s.setWorldId(APP_WORLD)
            s.setRunsOnSubFrames(False)
            col.insert(s)
    apply_fonts(live=False)


def scrollbar_theme_script():
    """Hide website scrollbars and report scroll metrics to Rama's window overlay."""
    css = """
      *, *::before, *::after {
        scrollbar-width: none !important;
        -ms-overflow-style: none !important;
      }
      *::-webkit-scrollbar, *::-webkit-scrollbar-button,
      *::-webkit-scrollbar-track, *::-webkit-scrollbar-thumb {
        display: none !important;
        width: 0 !important;
        height: 0 !important;
      }
    """
    return """(function(){
      const css=%s, key='rama-universal-scrollbar-style';
      function install(){
        const root=document.documentElement;
        if(!root) return false;
        let style=document.getElementById(key);
        if(!style){style=document.createElement('style');style.id=key;}
        style.textContent=css;
        if(!style.isConnected) (document.head||root).appendChild(style);
        let frame=0, targetSequence=0, pendingEvent=null;
        const targetIds=new WeakMap();
        const lastPositions=new WeakMap();
        window.__ramaScrollTargets=new Map();
        const findScroller=event=>{
          let el=event && event.target instanceof Element ? event.target : null;
          while(el && el!==root){
            const style=getComputedStyle(el);
            const scrollable=/auto|scroll|overlay/.test(style.overflowY) &&
              el.scrollHeight>el.clientHeight+1;
            if(scrollable) return el;
            el=el.parentElement;
          }
          return document.scrollingElement;
        };
        const report=event=>{
          if(event) pendingEvent=event;
          if(frame) return;
          frame=requestAnimationFrame(()=>{
            frame=0;
            const currentEvent=pendingEvent;
            pendingEvent=null;
            const el=findScroller(currentEvent);
            if(!el) return;
            let target='document';
            if(el!==document.scrollingElement){
              target=targetIds.get(el);
              if(!target){
                target=String(++targetSequence);
                targetIds.set(el,target);
                window.__ramaScrollTargets.set(target,el);
              }
            }
            const content=el.scrollHeight, client=el.clientHeight;
            const bounds=el===document.scrollingElement ?
              {x:0,y:0,width:innerWidth,height:innerHeight} :
              (()=> {
                const r=el.getBoundingClientRect();
                return {
                  x:Math.max(0,r.left), y:Math.max(0,r.top),
                  width:Math.max(0,Math.min(innerWidth,r.right)-Math.max(0,r.left)),
                  height:Math.max(0,Math.min(innerHeight,r.bottom)-Math.max(0,r.top))
                };
              })();
            const max=Math.max(0,content-client);
            const delta=currentEvent && currentEvent.type==='wheel' ?
              currentEvent.deltaY : 0;
            const previous=lastPositions.get(el);
            let edge=delta<0 && el.scrollTop<=1 ? -1 :
              delta>0 && el.scrollTop>=max-1 && max>0 ? 1 : 0;
            if(!edge && previous!==undefined){
              if(el.scrollTop<=1 && el.scrollTop<previous) edge=-1;
              if(max>0 && el.scrollTop>=max-1 && el.scrollTop>previous) edge=1;
            }
            lastPositions.set(el,el.scrollTop);
            console.log('RAMA_SCROLL:'+JSON.stringify({
              position:el.scrollTop, maximum:max, client, content, target,
              rect:bounds, viewportWidth:innerWidth, viewportHeight:innerHeight,
              edge,
              active:!!currentEvent &&
                (currentEvent.type==='scroll'||currentEvent.type==='wheel')
            }));
          });
        };
        if(window===window.top && !root.dataset.ramaScrollbarEvents){
          root.dataset.ramaScrollbarEvents='1';
          document.addEventListener('scroll',report,{capture:true,passive:true});
          document.addEventListener('wheel',report,{capture:true,passive:true});
          window.addEventListener('resize',report,{passive:true});
          new ResizeObserver(()=>report()).observe(root);
          report();
        }
        return true;
      }
      if(!install()){
        const observer=new MutationObserver(()=>{if(install()) observer.disconnect();});
        observer.observe(document,{childList:true,subtree:true});
      }
    })();""" % json.dumps(css)


def apply_scrollbar_theme():
    """Refresh the injected scrollbar color in saved scripts and open pages."""
    js = scrollbar_theme_script()
    for profile in profiles():
        scripts = profile.scripts()
        for script in scripts.find(SCROLLBAR_SCRIPT_NAME):
            scripts.remove(script)
        script = QWebEngineScript()
        script.setName(SCROLLBAR_SCRIPT_NAME)
        script.setSourceCode(js)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(MAIN_WORLD)
        script.setRunsOnSubFrames(False)
        scripts.insert(script)
    for window in list(state.WINDOWS):
        for view in list(window.views.values()):
            if not view.pending:
                view.page().runJavaScript(js)


def apply_fonts(live=True):
    """(Re)install the font override script; optionally update open pages."""
    js = build_font_js(state.FONT_STATE)
    for p in profiles():
        col = p.scripts()
        for s in col.find(FONT_SCRIPT_NAME):
            col.remove(s)
        s = QWebEngineScript()
        s.setName(FONT_SCRIPT_NAME)
        s.setSourceCode(js)
        s.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        s.setWorldId(MAIN_WORLD)
        s.setRunsOnSubFrames(True)
        col.insert(s)
    if live:
        for w in list(state.WINDOWS):
            for v in list(w.views.values()):
                if not v.pending:
                    v.page().runJavaScript(js)


def apply_runtime_settings():
    A = QWebEngineSettings.WebAttribute
    force_dark = pref_bool("force_dark", False)
    smooth = pref_bool("smooth_scroll", True)
    for p in profiles():
        s = p.settings()
        for name, value in (
                ("JavascriptEnabled", True), ("LocalStorageEnabled", True),
                ("FullScreenSupportEnabled", True), ("PluginsEnabled", True),
                ("PdfViewerEnabled", True), ("ScreenCaptureEnabled", True),
                ("DnsPrefetchEnabled", True), ("BackForwardCacheEnabled", True),
                ("ScrollAnimatorEnabled", smooth),
                ("ForceDarkMode", force_dark)):
            attr = getattr(A, name, None)
            if attr is not None:
                s.setAttribute(attr, value)
        configure_spellchecking(p)
    cache_bytes = max(32, pref_int("cache_mb", 300)) * 1024 * 1024
    for profile in profiles():
        try:
            profile.setHttpCacheMaximumSize(cache_bytes)
        except Exception:
            pass
    if state.BLOCKER:
        site_privacy = pref_json("site_privacy", {})
        if not isinstance(site_privacy, dict):
            site_privacy = {}
        state.BLOCKER.configure(
            pref_bool("block_trackers", True), pref_bool("dnt", True),
            pref_bool("https_only", False), pref_str("block_custom", ""),
            site_privacy)
    global _cookie_site_overrides, _block_third_party_cookies
    _block_third_party_cookies = pref_bool("block_third_party_cookies", True)
    _cookie_site_overrides = {
        host.lower().strip("."): options
        for host, options in (pref_json("site_privacy", {}) or {}).items()
        if isinstance(host, str) and isinstance(options, dict)
    }
    global _main_cookie_filter
    _main_cookie_filter = lambda req: _cookie_filter_request(req, private=False)
    for profile in (state.PROFILE, *state.WEB_PROFILES.values()):
        if profile is not None:
            profile.cookieStore().setCookieFilter(_main_cookie_filter)
    apply_site_privacy_script()


def fingerprint_script():
    """Return a low-breakage entropy-reduction script for opted-in sites."""
    import json
    overrides = pref_json("site_privacy", {})
    if not isinstance(overrides, dict):
        overrides = {}
    enabled = pref_bool("fingerprint_protection", False)
    sites = {h.lower().strip("."): bool(opts["fingerprint"])
             for h, opts in overrides.items()
             if isinstance(h, str) and isinstance(opts, dict) and "fingerprint" in opts}
    if not enabled and not any(sites.values()):
        return ""
    return """(function(){
      const sites=%s, globalOn=%s, host=location.hostname.toLowerCase();
      let protection=globalOn, specificity=-1;
      for(const [domain,enabled] of Object.entries(sites)) {
        if((host===domain || host.endsWith('.'+domain)) && domain.length>specificity) {
          protection=enabled; specificity=domain.length;
        }
      }
      if(!protection) return;
      const fixed={hardwareConcurrency:4, deviceMemory:8, maxTouchPoints:0};
      for(const [key,value] of Object.entries(fixed)) {
        try { Object.defineProperty(Navigator.prototype,key,{get:()=>value,configurable:true}); } catch(_){}
      }
      try { Object.defineProperty(Navigator.prototype,'languages',{get:()=>['en-US','en'],configurable:true}); } catch(_){}
      try { Object.defineProperty(Navigator.prototype,'language',{get:()=> 'en-US',configurable:true}); } catch(_){}
      const maskWebGL=proto=>{
        if(!proto || !proto.getParameter) return;
        const original=proto.getParameter;
        Object.defineProperty(proto,'getParameter',{configurable:true,
          value:function(parameter){
            if(parameter===37445) return 'Generic GPU Vendor';
            if(parameter===37446) return 'Generic WebGL Renderer';
            return original.call(this,parameter);
          }});
      };
      try { maskWebGL(WebGLRenderingContext.prototype); } catch(_){}
      try { maskWebGL(WebGL2RenderingContext.prototype); } catch(_){}
    })();""" % (json.dumps(sites), "true" if enabled else "false")


def apply_site_privacy_script():
    """Install current per-site fingerprint settings in every web profile."""
    source = fingerprint_script()
    for profile in profiles():
        scripts = profile.scripts()
        for script in scripts.find(PRIVACY_SCRIPT_NAME):
            scripts.remove(script)
        if source:
            script = QWebEngineScript()
            script.setName(PRIVACY_SCRIPT_NAME)
            script.setSourceCode(source)
            script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            script.setWorldId(MAIN_WORLD)
            script.setRunsOnSubFrames(False)
            scripts.insert(script)
