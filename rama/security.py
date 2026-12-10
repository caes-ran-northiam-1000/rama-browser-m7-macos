"""Saved logins (OS keychain), the biometric gate and the autofill bridge."""
import json
import os
import time

from PySide6.QtCore import QEventLoop, QFile, QIODevice, QObject, Slot
from PySide6.QtWidgets import QApplication, QMessageBox

from . import state
from .config import MAC
from .credential_store import (delete_password, ensure_write_allowed,
                               set_password)
from .local_credentials import LocalCredentialVault
from .startup_trace import timed_stage, trace
from .util import pref_bool


class PasswordStore:
    """Keep passwords in the OS keychain or a Rama-owned encrypted fallback."""
    SERVICE = "Rama Browser"
    KEYCHAIN_INDEX = "pw_index"
    LOCAL_INDEX = "pw_index_local"

    def __init__(self, keychain_available=None):
        trace("password_store.construct.begin")
        self.kr = None
        try:
            with timed_stage("password_store.keyring_import"):
                import keyring
            self.kr = keyring
        except Exception:
            pass
        # keyring selects the native credential store on macOS, Windows, and
        # supported Linux desktops. A fail/null backend is not usable storage.
        try:
            with timed_stage("password_store.backend_lookup"):
                backend = self.kr.get_keyring() if self.kr else None
            backend_available = bool(backend and backend.priority > 0)
        except Exception:
            backend_available = False
        trace("password_store.backend_lookup.result",
              available=backend_available)
        self.keychain_available = (
            backend_available and keychain_available is not False)
        self.using_local_vault = not self.keychain_available
        self.local_vault = LocalCredentialVault()
        self.local_available = False
        self.local_error = None
        local_index = self._read_rows(self.LOCAL_INDEX)
        local_file_exists = os.path.isfile(self.local_vault.path)
        if local_index and not local_file_exists:
            self.local_error = (
                "The local password-vault file is missing; its saved-login "
                "index was preserved.")
        elif self.using_local_vault or local_file_exists:
            with timed_stage("password_store.local_vault_load"):
                self._initialize_local_vault()
            trace("password_store.local_vault_load.result",
                  available=self.local_available)
        if (self.using_local_vault and self.local_available
                and state.S is not None):
            self._write_rows(
                self._read_rows(self.LOCAL_INDEX), self.LOCAL_INDEX)
        self.available = self.keychain_available or self.local_available
        trace("password_store.construct.end", available=self.available)

    def _initialize_local_vault(self):
        try:
            self.local_vault.load(create=True)
            self.local_available = True
        except (OSError, ValueError, RuntimeError) as exc:
            self.local_error = str(exc)
            self.local_available = False

    @staticmethod
    def _read_rows(index_key):
        try:
            rows = json.loads(state.S.value(index_key, "[]", type=str))
        except Exception:
            return []
        if not isinstance(rows, list):
            return []
        normalized = []
        for row in rows:
            if (not isinstance(row, dict)
                    or not isinstance(row.get("origin"), str)
                    or not row["origin"]
                    or not isinstance(row.get("user"), str)
                    or not row["user"]):
                continue
            item = dict(row)
            if not isinstance(item.get("profile_id"), str) or not item["profile_id"]:
                item["profile_id"] = "default"
            normalized.append(item)
        return normalized

    @staticmethod
    def _write_rows(rows, index_key):
        state.S.setValue(index_key, json.dumps(rows))
        state.S.sync()

    @staticmethod
    def _identity(row):
        return row["origin"], row["user"], row.get("profile_id", "default")

    def rows(self, profile_id=None):
        merged = {}
        local_rows = (self._read_rows(self.LOCAL_INDEX)
                      if self.local_available else [])
        deleted = {
            self._identity(row) for row in local_rows if row.get("deleted")
        }
        sources = []
        if self.keychain_available:
            sources.append(("keychain", self._read_rows(self.KEYCHAIN_INDEX)))
        if self.local_available:
            sources.append(("local", local_rows))
        for storage, records in sources:
            for record in records:
                item = dict(record)
                identity = self._identity(item)
                if item.get("deleted") or (
                        storage == "keychain" and identity in deleted):
                    continue
                item["_storage"] = storage
                previous = merged.get(identity)
                item_used = item.get("used")
                previous_used = previous.get("used") if previous else None
                item_used = item_used if isinstance(item_used, (int, float)) else 0
                previous_used = (
                    previous_used
                    if isinstance(previous_used, (int, float)) else 0)
                if previous is None or item_used >= previous_used:
                    merged[identity] = item
        normalized = list(merged.values())
        if profile_id is None:
            return normalized
        return [row for row in normalized if row["profile_id"] == profile_id]

    @staticmethod
    def _account(origin, user, profile_id="default"):
        if profile_id in (None, "", "default"):
            return f"{origin}|{user}"
        return f"{profile_id}|{origin}|{user}"

    def _put(self, account, password):
        try:
            if not self.kr:
                return False
            set_password(
                self.kr, self.SERVICE, account, password,
                operation="password_store.save")
            return self.kr.get_password(self.SERVICE, account) == password
        except Exception:
            return False

    def _get(self, account):
        try:
            return self.kr.get_password(self.SERVICE, account) if self.kr else None
        except Exception:
            return None

    def _delete(self, account):
        try:
            if self.kr:
                delete_password(
                    self.kr, self.SERVICE, account,
                    operation="password_store.remove")
        except Exception:
            pass

    def find(self, origin, profile_id=None):
        rows = [r for r in self.rows(profile_id) if r["origin"] == origin]
        return sorted(rows, key=lambda r: r.get("used", 0), reverse=True)

    def get(self, origin, user, profile_id="default"):
        account = self._account(origin, user, profile_id)
        identity = (origin, user, profile_id or "default")
        if (self.local_available and any(
                row.get("deleted") and self._identity(row) == identity
                for row in self._read_rows(self.LOCAL_INDEX))):
            return None
        row = next((item for item in self.rows()
                    if self._identity(item) == identity), None)
        if row and row.get("_storage") == "local":
            return self.local_vault.get(account) if self.local_available else None
        return self._get(account) if self.keychain_available else None

    def save(self, origin, user, password, profile_id="default"):
        profile_id = profile_id or "default"
        if not isinstance(password, str) or not password:
            return False
        account = self._account(origin, user, profile_id)
        storage = "keychain" if self.keychain_available else "local"
        if storage == "keychain":
            if not self._put(account, password):
                return False
        else:
            if not self.local_available:
                return False
            try:
                self.local_vault.put(account, {
                    "origin": origin, "user": user,
                    "profile_id": profile_id, "password": password,
                })
            except (OSError, ValueError, RuntimeError):
                return False

        index_key = (self.KEYCHAIN_INDEX if storage == "keychain"
                     else self.LOCAL_INDEX)
        rows = [r for r in self._read_rows(index_key)
                if self._identity(r) != (origin, user, profile_id)]
        rows.append({
            "origin": origin, "user": user, "profile_id": profile_id,
            "used": time.time(),
        })
        self._write_rows(rows, index_key)
        if storage == "keychain" and self.local_available:
            local_rows = [
                row for row in self._read_rows(self.LOCAL_INDEX)
                if self._identity(row) != (origin, user, profile_id)
            ]
            self._write_rows(local_rows, self.LOCAL_INDEX)
        return True

    def touch(self, origin, user, profile_id="default"):
        profile_id = profile_id or "default"
        row = next((item for item in self.rows()
                    if self._identity(item) == (
                        origin, user, profile_id or "default")), None)
        if row is None:
            return
        index_key = (self.LOCAL_INDEX if row.get("_storage") == "local"
                     else self.KEYCHAIN_INDEX)
        rows = self._read_rows(index_key)
        for r in rows:
            if self._identity(r) == (origin, user, profile_id):
                r["used"] = time.time()
        self._write_rows(rows, index_key)

    def remove(self, origin, user, profile_id="default"):
        profile_id = profile_id or "default"
        identity = (origin, user, profile_id)
        row = next((item for item in self.rows()
                    if self._identity(item) == identity), None)
        if row is None:
            return
        account = self._account(origin, user, profile_id)
        if self.keychain_available:
            self._delete(account)
            if self.local_available:
                self.local_vault.remove(account)
            for index_key in (self.KEYCHAIN_INDEX, self.LOCAL_INDEX):
                self._write_rows(
                    [item for item in self._read_rows(index_key)
                     if self._identity(item) != identity],
                    index_key)
        elif row.get("_storage") == "local":
            self.local_vault.remove(account)
            local_rows = [
                item for item in self._read_rows(self.LOCAL_INDEX)
                if self._identity(item) != identity
            ]
            if any(
                    self._identity(item) == identity
                    for item in self._read_rows(self.KEYCHAIN_INDEX)):
                local_rows.append({
                    "origin": origin, "user": user,
                    "profile_id": profile_id, "deleted": True,
                })
            self._write_rows(local_rows, self.LOCAL_INDEX)
        else:
            self._delete(self._account(origin, user, profile_id))
            self._write_rows(
                [item for item in self._read_rows(self.KEYCHAIN_INDEX)
                 if self._identity(item) != identity],
                self.KEYCHAIN_INDEX)

    def clear(self):
        keychain_rows = self._read_rows(self.KEYCHAIN_INDEX)
        if self.using_local_vault and keychain_rows:
            raise RuntimeError(
                "The old Keychain is unavailable. No saved logins were "
                "cleared; restore Keychain access before clearing all logins.")
        if self.keychain_available and MAC:
            try:
                import Security
            except ImportError as exc:
                raise RuntimeError(
                    "The macOS Keychain service could not be accessed.") from exc
            query = {
                Security.kSecClass: Security.kSecClassGenericPassword,
                Security.kSecAttrService: self.SERVICE,
            }
            ensure_write_allowed(
                "delete_service", "password_store.clear_all", Security)
            status = Security.SecItemDelete(query, None)
            if status not in (Security.errSecSuccess,
                              Security.errSecItemNotFound):
                raise RuntimeError(
                    f"Could not remove Rama's saved logins from Keychain "
                    f"(status {status}).")
        elif self.keychain_available:
            if keychain_rows and not self.kr:
                raise RuntimeError(
                    "Rama's saved logins could not be accessed for removal.")
            if self.kr:
                for row in keychain_rows:
                    try:
                        delete_password(
                            self.kr, self.SERVICE,
                            self._account(row["origin"], row["user"],
                                          row.get("profile_id", "default")),
                            operation="password_store.clear_all")
                    except self.kr.errors.PasswordDeleteError:
                        pass
        if self.local_available or os.path.isfile(self.local_vault.path):
            self.local_vault.clear()
        self._write_rows([], self.KEYCHAIN_INDEX)
        self._write_rows([], self.LOCAL_INDEX)
        if self.using_local_vault:
            self._initialize_local_vault()
            self.available = self.local_available


class Auth:
    """Gate for autofilling or revealing passwords.
    macOS: native LocalAuthentication when available. If it is unavailable,
    require an explicit confirmation instead of collecting the Mac login
    password in Rama. Other platforms: a confirmation prompt."""
    last_ok = 0.0
    busy = False

    @classmethod
    def required(cls):
        return pref_bool("require_auth", True)

    @classmethod
    def check(cls, reason, parent=None, force=False):
        if not force:
            if not cls.required():
                return True
            grace = state.S.value("auth_grace", 60, type=int)
            if time.time() - cls.last_ok < grace:
                return True
        if cls.busy:
            return False
        cls.busy = True
        try:
            ok = cls._touch_id(reason) if MAC else None
            if ok is None:
                ok = cls._fallback(reason, parent)
        finally:
            cls.busy = False
        if ok:
            cls.last_ok = time.time()
        return bool(ok)

    @staticmethod
    def _touch_id(reason):
        try:
            import threading
            from LocalAuthentication import (
                LAContext, LAPolicyDeviceOwnerAuthentication)
            ctx = LAContext.alloc().init()
            can, _err = ctx.canEvaluatePolicy_error_(
                LAPolicyDeviceOwnerAuthentication, None)
            if not can:
                return None
            result, done = {}, threading.Event()

            def reply(success, error):
                result["ok"] = bool(success)
                done.set()
            ctx.evaluatePolicy_localizedReason_reply_(
                LAPolicyDeviceOwnerAuthentication, reason, reply)
            while not done.wait(0.05):
                QApplication.processEvents(
                    QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
            return result.get("ok", False)
        except Exception:
            return None

    @staticmethod
    def _fallback(reason, parent):
        return QMessageBox.question(
            parent, "Confirm", f"Rama wants to {reason}. Continue?"
        ) == QMessageBox.StandardButton.Yes


# Runs in an isolated JS world: pages cannot see or call the bridge.
PASSWORD_JS = r"""
(function(){
 if(window.__ramaPW)return; window.__ramaPW=true;
 if(typeof QWebChannel==='undefined'||!window.qt)return;
 new QWebChannel(qt.webChannelTransport,function(ch){
  var bridge=ch.objects.bridge, filled=new WeakSet(), pending=null, confirmTimer=0;
  function visible(e){return e.offsetParent!==null||e.getClientRects().length>0;}
  function pwFields(form){
    return Array.prototype.slice.call((form||document).querySelectorAll('input[type=password]'))
      .filter(function(e){return visible(e)&&!e.disabled&&e.autocomplete!=='new-password';});
  }
  function userField(pw){
    var scope=pw.form||document, best=null;
    var fields=Array.prototype.slice.call(scope.querySelectorAll('input'))
      .filter(function(i){return /^(text|email|tel)$/i.test(i.type)&&visible(i)&&!i.disabled;});
    best=fields.find(function(i){return i.autocomplete==='username';});
    if(best)return best;
    return fields.filter(function(i){return i.compareDocumentPosition(pw)&4;}).pop()||null;
  }
  function setVal(el,v){
    var d=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');
    d.set.call(el,v);
    ['input','change'].forEach(function(t){el.dispatchEvent(new Event(t,{bubbles:true}));});
  }
  function capture(form){
    var pws=pwFields(form).filter(function(p){return p.value;});
    var pw=pws.find(function(p){return p.autocomplete==='current-password';})||pws[0];
    if(!pw||pws.length>1&&pw.autocomplete!=='current-password')return;
    var u=userField(pw);
    pending={origin:location.origin,user:u?u.value:'',password:pw.value,
      form:pw.form||form,url:location.href,started:Date.now()};
    bridge.submitted(pending.origin,pending.user,pending.password);
    clearTimeout(confirmTimer);
    confirmTimer=setTimeout(checkSuccess,1200);
  }
  function checkSuccess(){
    if(!pending)return;
    if(Date.now()-pending.started>120000){pending=null;return;}
    var form=pending.form;
    var stillOnLoginForm=form&&form.isConnected&&pwFields(form).length>0;
    if(stillOnLoginForm&&Date.now()-pending.started>15000){
      bridge.submissionResult(pending.origin,true);
      pending=null;
      return;
    }
    if(!stillOnLoginForm&&pwFields().length===0){
      bridge.submissionResult(pending.origin,false);
      pending=null;
      return;
    }
    confirmTimer=setTimeout(checkSuccess,1000);
  }
  document.addEventListener('submit',function(e){capture(e.target);},true);
  document.addEventListener('keydown',function(e){
    if(e.key==='Enter'&&e.target&&e.target.type==='password')
      capture(e.target.form||document);
  },true);
  document.addEventListener('click',function(e){
    var t=e.target.closest&&e.target.closest('button,input[type=submit],[role=button]');
    if(!t)return;
    var label=(t.innerText||t.value||'');
    if(t.type==='submit'||/(log|sign)\s?in|submit|continue|next/i.test(label))
      capture(t.form||document);
  },true);
  bridge.pageReady(location.origin,pwFields().length>0);
  new MutationObserver(function(){
    if(pending){clearTimeout(confirmTimer);confirmTimer=setTimeout(checkSuccess,500);}
  }).observe(document.documentElement,{childList:true,subtree:true,attributes:true,
    attributeFilter:['type','disabled','hidden','style','class']});
  function fill(){
    pwFields().forEach(function(pw){
      if(filled.has(pw)||pw.value)return;
      filled.add(pw);
      bridge.credentials(location.origin,function(r){
        if(!r)return;
        var c=JSON.parse(r), u=userField(pw);
        if(u&&!u.value&&c.user)setVal(u,c.user);
        setVal(pw,c.password);
        if(c.auto&&pw.form){setTimeout(function(){
          try{pw.form.requestSubmit?pw.form.requestSubmit():pw.form.submit();}catch(e){}
        },400);}
      });
    });
  }
  window.__ramaFill=function(force){ if(force)filled=new WeakSet(); fill(); };
  fill();
  new MutationObserver(function(){
    clearTimeout(window.__ramaT);window.__ramaT=setTimeout(fill,300);
  }).observe(document.documentElement,{childList:true,subtree:true});
 });
})();
"""


def webchannel_source():
    """qwebchannel.js ships inside Qt as a resource; returns '' if missing."""
    f = QFile(":/qtwebchannel/qwebchannel.js")
    if f.open(QIODevice.OpenModeFlag.ReadOnly):
        try:
            return bytes(f.readAll()).decode("utf-8", "ignore")
        finally:
            f.close()
    try:    # fallback: loose copy inside the PySide6 package
        import PySide6
        base = os.path.dirname(PySide6.__file__)
        for root, _, files in os.walk(base):
            if "qwebchannel.js" in files:
                with open(os.path.join(root, "qwebchannel.js"), encoding="utf-8") as fh:
                    return fh.read()
    except Exception:
        pass
    return ""


class Bridge(QObject):
    """Exposed to the isolated world only."""

    def __init__(self, window, view, parent=None):
        super().__init__(parent or window)
        self.win = window
        self.view = view

    @Slot(str, str, str)
    def submitted(self, origin, user, password):
        self.win.queue_password_candidate(
            self.view, origin, user, password)

    @Slot(str, bool)
    def submissionResult(self, origin, has_password_form):
        self.win.confirm_password_candidate(
            self.view, origin, has_password_form)

    @Slot(str, bool)
    def pageReady(self, origin, has_password_form):
        self.win.confirm_password_candidate(
            self.view, origin, has_password_form)

    @Slot(str, result=str)
    def credentials(self, origin):
        return self.win.lookup_credentials(origin)
