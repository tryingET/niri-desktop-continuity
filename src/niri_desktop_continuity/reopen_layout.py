"""Exact (idle-desktop) placement. Never treat a handled focus request as focus evidence."""


def layout_of(window: dict) -> tuple[int | None, int]:
    position = (window.get("layout") or {}).get("pos_in_scrolling_layout")
    return (position[0], position[1]) if position else (None, 1)


def column(live, wid, members, *, focused=False):
    target = next((w for w in live if w["id"] == wid), None)
    if target is None or target.get("is_floating") or (focused and not target.get("is_focused")):
        raise ValueError("layout target disappeared, floated, or lost focus; arrangement stopped")
    pos, _ = layout_of(target)
    tiled = [w for w in live if not w.get("is_floating")]
    if (
        any(layout_of(w)[0] is None for w in tiled)
        or {w["id"] for w in tiled if layout_of(w)[0] == pos} != members
    ):
        raise ValueError("unconfirmed column members; arrangement stopped")
    return pos, target


def decoration(window):
    layout = window.get("layout") or {}
    tile, win = (layout.get("tile_size") or [None])[0], (layout.get("window_size") or [None])[0]
    return (
        tile - win if all(isinstance(v, (int, float)) for v in (tile, win)) and tile >= win else 0
    )


def confirm_workspace_moves(desktop, placed):
    """An acknowledged move can be a no-op. Observe all destinations without acting again."""
    locations = {w["id"]: w.get("workspace_id") for w in desktop.windows()}
    indices = {w["id"]: w["idx"] for w in desktop.workspaces()}
    missed = 0
    for idx, records in placed.items():
        for record in records:
            if indices.get(locations.get(record["restored_window_id"])) == idx:
                record["status"] = "placed"
            else:
                missed += 1  # still placement-unconfirmed
    return missed


def arrange_workspace(desktop, idx, placed, effects):
    """No retry or repair if topology changes. Separate Niri requests are not atomic."""
    owned = {e["restored_window_id"] for e in placed}
    initial = desktop.windows()
    mapped = {w.get("workspace_id") for w in initial if w["id"] in owned}
    ids = {w["id"] for w in desktop.workspaces() if w["idx"] == idx}
    if len(mapped) != 1 or not mapped <= ids:
        raise ValueError("workspace identity unclear; arrangement stopped")

    workspace_id = mapped.pop()

    def read():
        return [w for w in desktop.windows() if w.get("workspace_id") == workspace_id]

    def focus(wid):
        desktop.action("focus-window", "--id", str(wid))
        return read()

    def move(wid, index):
        # A missing ID may receive a successful IPC reply without changing focus.
        live = focus(wid)
        pos, _ = column(live, wid, {wid}, focused=True)
        if pos != index:
            desktop.action("move-column-to-index", str(index))
            effects.append({"window_id": wid, "action": "move-column-to-index", "index": index})

    offset = len(
        {
            layout_of(w)[0]
            for w in initial
            if w.get("workspace_id") == workspace_id
            and w["id"] not in owned
            and not w.get("is_floating")
        }
    )
    columns = {}
    for entry in placed:
        if not entry.get("floating") and entry.get("column") is not None:
            columns.setdefault(entry["column"], []).append(entry)
    for rank, key in enumerate(sorted(columns), 1):
        tiles = sorted(columns[key], key=lambda e: e["tile"])
        target, seed = offset + rank, tiles[0]["restored_window_id"]
        move(seed, target)
        members = {seed}
        for extra in tiles[1:]:
            wid = extra["restored_window_id"]
            move(wid, target + 1)
            live = focus(seed)
            left, _ = column(live, seed, members, focused=True)
            right, _ = column(live, wid, {wid})
            if right != left + 1:
                raise ValueError("intended tile is not the right neighbor; arrangement stopped")
            desktop.action("consume-window-into-column")
            effects.append({"window_id": wid, "action": "consume-into-column"})
            members.add(wid)
        width = tiles[0].get("width")
        if isinstance(width, (int, float)) and width > 0:
            _, win = column(read(), seed, members, focused=True)
            request = int(round(width - decoration(win)))
            if request > 0:
                desktop.action("set-column-width", str(request))
                effects.append({"window_id": seed, "action": "set-column-width", "width": request})
    for entry in placed:
        if entry.get("floating") and entry.get("restored_window_id") is not None:
            wid = str(entry["restored_window_id"])
            desktop.action("move-window-to-floating", "--id", wid)
            position = entry.get("floating_position")
            if isinstance(position, list) and len(position) == 2:
                x, y = (str(int(round(value))) for value in position)
                desktop.action("move-floating-window", "--id", wid, "-x", x, "-y", y)
            effects.append({"window_id": entry["restored_window_id"], "action": "float"})
    return workspace_id


def rename_workspace(desktop, idx, wid, name, effects):
    spaces = desktop.workspaces()
    matches = [w for w in spaces if w["idx"] == idx]
    target = next((w for w in matches if w["id"] == wid), None)
    if target is not None and target.get("name") == name:
        return
    active = next((w for w in spaces if w.get("is_focused")), {})
    if target is None or (
        len(matches) != 1
        and not (active.get("output") and active["output"] == target.get("output"))
    ):
        raise ValueError(
            "workspace index changed or is ambiguous on the active output; rename stopped"
        )
    desktop.action("set-workspace-name", "--workspace", str(idx), name)
    effects.append({"action": "set-workspace-name", "index": idx})
