"""Tab ordering helpers shared by the browser and open-tabs UI."""


def apply_tab_order(tabbar, views, tab_index, tab_ids):
    """Reorder by tab ID while retaining pinned tabs as a leading section."""
    requested = [tab_id for tab_id in tab_ids if tab_id in views]
    requested.extend(
        tab_id for tab_id in (tabbar.tabData(i) for i in range(tabbar.count()))
        if tab_id not in requested
    )
    desired = ([tab_id for tab_id in requested if views[tab_id].pinned]
               + [tab_id for tab_id in requested if not views[tab_id].pinned])
    for target, tab_id in enumerate(desired):
        current = tab_index(views[tab_id])
        if current >= 0 and current != target:
            tabbar.moveTab(current, target)
