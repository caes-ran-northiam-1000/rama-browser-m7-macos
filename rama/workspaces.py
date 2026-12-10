"""Saved named browser-window setups."""
from . import state
from .repository import utc_now
from .util import new_id


def items(profile_name=None):
    """Return active workspace records, optionally limited to a profile."""
    store = state.WORKSPACES
    if store is None:
        return []
    records = [record for record in store.data
               if isinstance(record, dict) and not record.get("is_deleted")]
    if profile_name is not None:
        records = [record for record in records
                   if str(record.get("profile_name", "")).casefold()
                   == str(profile_name).casefold()]
    return sorted(
        records, key=lambda record: str(record.get("name", "")).casefold())


def _snapshot(window):
    snapshot = window.snapshot()
    profile = window.current_profile_info()
    tabs = [{
        key: value for key, value in tab.items()
        if key not in ("updated_at", "is_deleted")
    } for tab in snapshot["tabs"]]
    return {
        "profile_id": window.profile_id,
        "profile_name": profile["name"],
        "tabs": tabs,
        "active": snapshot["active"],
        "groups": snapshot["groups"],
    }


def _save():
    if state.WORKSPACES is not None:
        state.WORKSPACES.save(notify=False)


def create(window, name):
    """Save the current window as a new workspace and make it active."""
    name = str(name or "").strip()
    if window.private:
        raise ValueError("Incognito windows cannot be saved as workspaces.")
    if not name:
        raise ValueError("Enter a workspace name.")
    profile_name = window.current_profile_info()["name"]
    if any(str(record.get("name", "")).casefold() == name.casefold()
           for record in items(profile_name)):
        raise ValueError("A workspace with that name already exists for this profile.")
    update_active(window)
    now = utc_now()
    record = {
        "id": new_id(),
        "created_at": now,
        "updated_at": now,
        "is_deleted": False,
        "name": name,
        **_snapshot(window),
    }
    state.WORKSPACES.data.append(record)
    window.workspace_id = record["id"]
    _save()
    state.WORKSPACES.flush()
    return find(record["id"])


def update_active(window):
    """Keep the saved snapshot in step with normal session autosaves."""
    workspace_id = getattr(window, "workspace_id", None)
    if not workspace_id or state.WORKSPACES is None:
        return
    record = next((entry for entry in state.WORKSPACES.data
                   if entry.get("id") == workspace_id
                   and not entry.get("is_deleted")), None)
    if record is None:
        window.workspace_id = None
        return
    snapshot = _snapshot(window)
    if all(record.get(key) == value for key, value in snapshot.items()):
        return
    record.update(snapshot)
    record["updated_at"] = utc_now()
    _save()


def rename(workspace_id, name):
    name = str(name or "").strip()
    if not name:
        raise ValueError("Enter a workspace name.")
    record = find(workspace_id)
    if record is None:
        raise ValueError("That workspace no longer exists.")
    if any(other["id"] != workspace_id
           and str(other.get("name", "")).casefold() == name.casefold()
           and str(other.get("profile_name", "")).casefold()
           == str(record.get("profile_name", "")).casefold()
           for other in items()):
        raise ValueError("A workspace with that name already exists for this profile.")
    record["name"] = name
    record["updated_at"] = utc_now()
    _save()


def delete(workspace_id):
    record = find(workspace_id)
    if record is None:
        return False
    state.WORKSPACES.data.remove(record)
    _save()
    return True


def profile_renamed(profile_id, name):
    """Keep portable profile-name references current after a profile rename."""
    first_profile_id = (
        state.PROFILE_BOOK.items()[0]["id"]
        if state.PROFILE_BOOK is not None and state.PROFILE_BOOK.items()
        else None)
    stored_ids = {profile_id}
    if profile_id == first_profile_id:
        stored_ids.add("default")
    changed = False
    for record in items():
        if record.get("profile_id") in stored_ids \
                and record.get("profile_name") != name:
            record["profile_name"] = name
            record["updated_at"] = utc_now()
            changed = True
    if changed:
        _save()


def find(workspace_id):
    if state.WORKSPACES is None:
        return None
    return next((record for record in state.WORKSPACES.data
                 if record.get("id") == workspace_id
                 and not record.get("is_deleted")), None)
