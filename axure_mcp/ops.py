"""High-level read/write operations on a live Axure RP 11 document.

Everything here was reverse-engineered out of AxureRP11.dll (see the notes in README.md). The
relevant internal API, all reached by reflection:

    client.qImj()                 the package (page) currently bound to the document window
    client.xImJ()                 its diagram
    client.TImN(packageId, ...)   open a package in the window - what clicking the sitemap does
    client.nIXw()                 the sitemap model
    diagram.DiagramObjects        XJ48.mJ4n, an IList<kJm2.KJm7>
    widget.YJ0S(rect, bool)       set geometry
    widget.Text / widget.Name     content
    doc.aNEQ() / doc.LNEY()       document settings / the .rp container store
    doc.Save()                    rewrite the file

Persisting an edit needs the live package to be re-serialized into the container first (see
Axure.commit); Document.Save() alone writes an unchanged document.
"""
from __future__ import annotations

import base64
import hashlib
import math
import os
import shutil
import time
import uuid

from .client import Bridge, BridgeError
from .windows_profiles import BASELINE

EMPTY_GUID = {"$guid": "00000000-0000-0000-0000-000000000000"}

#: friendly widget name -> internal class in AxureRP11.dll
WIDGET_TYPES = {
    "button": "Axure.DocumentModel.Objects.Button",
    "checkbox": "Axure.DocumentModel.Objects.Checkbox",
    "radiobutton": "Axure.DocumentModel.Objects.RadioButton",
    "textbox": "Axure.DocumentModel.Objects.TextBox",
    "textarea": "Axure.DocumentModel.Objects.TextArea",
    "droplist": "Axure.DocumentModel.Objects.ComboBox",
    "listbox": "Axure.DocumentModel.Objects.ListBox",
    "dynamicpanel": "Axure.DocumentModel.Objects.DynamicPanel",
    "image": "Axure.DocumentModel.Objects.ImageBox",
    "inlineframe": "Axure.DocumentModel.Objects.InlineFrame",
    "table": "Axure.DocumentModel.Objects.Table",
    "repeater": "Axure.DocumentModel.Objects.Repeater",
    "connector": "Axure.DocumentModel.Objects.Connector",
    "group": "Axure.DocumentModel.Objects.Layer",
    "hotspot": "Axure.DocumentModel.Objects.ImageMapRegion",
    "snapshot": "Axure.DocumentModel.Objects.Screenshot",
    "shape": "Axure.DocumentModel.Objects.VectorShape",
}


class AxureError(RuntimeError):
    pass


class Axure:
    def __init__(self, port: int | None = None, document_id: str = "active", timeout: float = 180.0,
                 *, bridge: Bridge | None = None, windows_profile=None):
        self.b = bridge if bridge is not None else Bridge(port, timeout=timeout).connect()
        self.document_id = document_id
        self._svc: int | None = None
        self._client: int | None = None
        self.win_symbols = (windows_profile or BASELINE).symbols

    # ---------- documents ----------

    def documents(self) -> list[dict]:
        docs = self.b.docs()
        return [d for d in (docs or []) if isinstance(d, dict) and "error" not in d]

    def _doc(self) -> dict:
        docs = [doc for doc in self.documents() if not doc.get('isClosed')]
        if not docs:
            raise AxureError("Axure is running but no document is open")
        if len(docs) != 1:
            raise AxureError('Cannot identify a unique Windows document; no document was selected')
        if docs[0].get('handle') is None or docs[0].get('docHandle') is None:
            raise AxureError('The Windows document is not loaded; no model handles are available')
        return docs[0]

    def invalidate_document_cache(self) -> None:
        """Discard window/service handles before another MCP tool call."""
        self._client = None
        self._svc = None

    @property
    def client(self) -> int:
        if self._client is None:
            self._client = self._doc()["handle"]
        return self._client

    @property
    def document(self) -> int:
        return self._doc()["docHandle"]

    @property
    def service(self) -> int:
        if self._svc is None:
            self._svc = self.b.ctor(self.win_symbols['service_type'],
                                    [{"$h": self.client}])["$h"]
        return self._svc

    def file_name(self) -> str:
        return self._doc().get("fileName") or ""

    def open_file(self, path: str) -> str:
        """Load an .rp into the open document (HNR1.LNRH.Load). Returns the new file path."""
        self.b.invoke_on(self.document, "Load", [str(path), None, False, "ReadWrite"])
        self.invalidate_document_cache()
        return self.file_name()

    # ---------- pages ----------

    def pages(self) -> list[dict]:
        sitemap = self.b.invoke_on(self.service, "GetSitemap", [self.document_id])
        tree = self.b.dump(sitemap["$h"], depth=8, limit=200)
        out: list[dict] = []

        def walk(nodes, in_page=False):
            for node in nodes or []:
                if not isinstance(node, dict):
                    continue
                kind = node.get("Type")
                if kind == "page":
                    out.append({"id": node.get("Id"), "name": node.get("Name"), "type": kind})
                    continue
                walk((node.get("Children") or {}).get("items"))

        walk((tree or {}).get("Pages", {}).get("items"))
        return out

    def open_page(self, page_id: str) -> int:
        """Open a page in the document window; returns the LIVE package handle."""
        # Activating an already open tab can steal keyboard focus. Verify the
        # live package ID instead of caching a handle across document changes.
        current = self.active_package()
        if current is not None:
            try:
                active_id = self.b.get_on(current, 'PackageId')
            except BridgeError:
                active_id = None
            if active_id and str(active_id).casefold() == str(page_id).casefold():
                return current
        self.b.invoke_on(self.client, self.win_symbols['page_open'], [page_id, EMPTY_GUID, False])
        package = self.b.invoke_on(self.client, self.win_symbols['active_package'])
        if not isinstance(package, dict) or "$h" not in package:
            raise AxureError(f"page {page_id} could not be opened in the document window")
        return package["$h"]

    # ---------- sitemap writing ----------

    def sitemap(self) -> int:
        """The writable sitemap tree (nJhk.XJhE.Sitemap -> cNrY.eNrZ)."""
        model = self.b.invoke_on(self.client, self.win_symbols['sitemap_model'])
        return self.b.get_on(model["$h"], "Sitemap")["$h"]

    def page_tree(self, deep: bool = True) -> list[dict]:
        """Nested page tree read straight from the sitemap model.

        The read-only service DTO hands Children back as opaque handles, which is useless for
        assertions, so the tree is rebuilt here: payloads are Guid (page), kJsl (folder) or mJsm
        (component) - the same classification SitemapMapper does.
        """
        sitemap = self.sitemap()
        root = self.b.get_on(sitemap, "Tree")["$h"]
        return self._tree_children(sitemap, root, 0 if deep else -99)

    def _tree_children(self, sitemap: int, node: int, depth: int) -> list[dict]:
        out = []
        try:
            children = self.b.get_on(node, "Children")
        except BridgeError:
            return out
        for item in self.b.iter(children["$h"], limit=500) or []:
            handle = item.get("$h") if isinstance(item, dict) else None
            if not handle:
                continue
            try:
                name = self.b.invoke_on(sitemap, "IIw8", [{"$h": handle}])
                payload = self.b.invoke_on(sitemap, "xNFB", [{"$h": handle}])
            except BridgeError:
                continue
            if isinstance(payload, str):
                kind, ident = "page", payload
            elif isinstance(payload, dict) and "$h" in payload:
                type_name = payload.get("type") or ""
                if type_name.endswith("kJsl"):
                    kind = "folder"
                    ident = self.b.get_on(payload["$h"], "FolderId")
                else:
                    kind = "component"
                    ident = self.b.get_on(payload["$h"], "PackageId")
            else:
                kind, ident = "unknown", None
            # same key casing as the MCP DTO (Id/Name/Type/Children) so callers stay compatible
            entry = {"Id": ident, "Name": name, "Type": kind}
            if kind == "folder" and depth < 6:
                entry["Children"] = self._tree_children(sitemap, handle, depth + 1)
            out.append(entry)
        return out

    def _find_node(self, page_id: str) -> int:
        node = self.b.invoke_on(self.sitemap(), "iNFj", [{"$guid": page_id}])
        if not isinstance(node, dict) or "$h" not in node:
            raise AxureError(f"no sitemap node with id {page_id}")
        return node["$h"]

    def create_page(self, name: str, parent_id: str | None = None, index: int = 0) -> dict:
        """Create a page. Payload of a page node is a Guid = the page's package id."""
        sitemap = self.sitemap()
        parent = self._find_node(parent_id) if parent_id else self.b.get_on(sitemap, "Tree")["$h"]
        new_id = str(uuid.uuid4())
        node = self.b.invoke_on(sitemap, "TNFt", [None, {"$h": parent}, int(index), {"$guid": new_id}])
        self.b.invoke_on(sitemap, "XIwn", [{"$h": node["$h"]}, name])
        return {"id": new_id, "name": name, "type": "page"}

    def create_folder(self, name: str, parent_id: str | None = None, index: int = 0) -> dict:
        """Create a folder. Payload of a folder node is a WJsy.kJsl bound to a package of the
        document (it only uses it to reach the document), so we anchor it on the open page."""
        sitemap = self.sitemap()
        parent = self._find_node(parent_id) if parent_id else self.b.get_on(sitemap, "Tree")["$h"]
        anchor = self.active_package()
        if anchor is None:
            pages = self.pages()
            if not pages:
                raise AxureError("cannot create a folder in a document without pages")
            anchor = self.open_page(pages[0]["id"])
        folder = self.b.ctor("WJsy.kJsl", [{"$h": anchor}, name])
        folder_id = self.b.get_on(folder["$h"], "FolderId")
        node = self.b.invoke_on(sitemap, "TNFt", [None, {"$h": parent}, int(index), {"$h": folder["$h"]}])
        self.b.invoke_on(sitemap, "XIwn", [{"$h": node["$h"]}, name])
        return {"id": folder_id, "name": name, "type": "folder"}

    def rename_page(self, page_id: str, name: str) -> None:
        self.b.invoke_on(self.sitemap(), "XIwn", [{"$h": self._find_node(page_id)}, name])

    def delete_page(self, page_id: str) -> None:
        """Remove a page/folder node from the tree (node.qJlx() detaches it from its parent).

        Guarded on purpose: a wrong handle here detaches more than intended (a whole page run has
        disappeared that way). The node's payload is verified to match the requested id, and the last
        remaining page is never removed.
        """
        # count via the sitemap model, not the read-only service: a service call right after a
        # move_page has been observed to kill the process
        try:
            root = self.b.get_on(self.sitemap(), "Tree")["$h"]
            children = self.b.get_on(root, "Children")["$h"]
            if int(self.b.get_on(children, "Count")) <= 1:
                raise AxureError("refusing to delete the last page in the document")
        except BridgeError:
            pass
        node = self._find_node(page_id)
        try:
            payload = self.b.invoke_on(self.sitemap(), "xNFB", [{"$h": node}])
            looks_like_page = isinstance(payload, str)
            looks_like_folder = (isinstance(payload, dict)
                                 and (payload.get("type") or "").endswith("kJsl"))
            if not (looks_like_page or looks_like_folder):
                raise AxureError("that node is not a page or folder")
            if looks_like_page and payload != page_id:
                raise AxureError("node payload does not match the requested page id")
        except BridgeError:
            pass
        self.b.invoke_on(node, "qJlx")

    def move_page(self, page_id: str, parent_id: str | None = None, index: int = 0) -> None:
        """Move a node. The tree does not reparent on insert, so detach first (node.qJlx).

        Re-opening the page afterwards matters: writing to a page that was just moved used to hang
        the whole app (the window still pointed at the pre-move package). Opening it again refreshes
        the cache so subsequent edits go to the right place.
        """
        sitemap = self.sitemap()
        parent = self._find_node(parent_id) if parent_id else self.b.get_on(sitemap, "Tree")["$h"]
        node = self._find_node(page_id)
        self.b.invoke_on(node, "qJlx")
        self.b.invoke_on(sitemap, "MNF5", [{"$h": node}, {"$h": parent}, int(index)])
        try:
            self.open_page(page_id)
        except BridgeError:
            pass

    def active_package(self) -> int | None:
        package = self.b.invoke_on(self.client, self.win_symbols['active_package'])
        return package["$h"] if isinstance(package, dict) else None

    def diagram(self, package: int) -> int:
        return self.b.get_on(package, "Diagram")["$h"]

    def objects(self, package: int) -> int:
        return self.b.get_on(self.diagram(package), "DiagramObjects")["$h"]

    def widget_count(self, package: int) -> int:
        return self.b.get_on(self.objects(package), "Count")

    def active_diagram_id(self) -> str | None:
        try:
            value = self.b.get_on(self.client, "ActiveDiagramId")
        except BridgeError:
            return None
        return value

    # ---------- widgets ----------

    def add_widget(self, package: int, kind: str, name: str = "", text: str | None = None,
                   x: float = 0, y: float = 0, width: float = 120, height: float = 40,
                   extra: dict | None = None, shape: str = "Rectangle") -> int:
        kind_key = kind.lower()
        if kind_key == 'textlink':
            raise AxureError('Inline links require a rich-text owner and cannot be created as standalone widgets; no changes made')
        type_name = WIDGET_TYPES.get(kind_key)
        if type_name is None:
            raise AxureError(f"unknown widget kind {kind!r}; known: {sorted(WIDGET_TYPES)}")

        # Panel captions are not writable. Reject before constructing or inserting anything.
        if kind_key == 'dynamicpanel':
            if text:
                raise AxureError('Dynamic panels have no text. Add text to a state instead.')
            text = None

        if kind_key == "shape":
            # VectorShape(btdo, Axure.Platform.Shape, name, VectorLegacyType, bool)
            widget = self.b.ctor(type_name, [{"$h": package}, shape,
                                             name or "shape", "None", False])
        else:
            widget = self.b.ctor(type_name, [{"$h": package}])

        handle = widget["$h"]
        if kind_key == 'connector':
            # A newly constructed connector has no segments. Its geometry accessors index
            # the first/last segment, so initialise a real path before setting its bounds.
            self.b.set_on(handle, 'ConnType', 'Line')
            start = self.b.ctor(self.win_symbols['point_type'], [0.0, 0.0])
            end = self.b.ctor(self.win_symbols['point_type'], [float(width), float(height)])
            segment = self.b.ctor(self.win_symbols['connector_segment_type'],
                                  [{'$h': package}, {'$h': start['$h']}, {'$h': end['$h']}])
            self.b.set_on(handle, 'Segments', {'$arr': [{'$h': segment['$h']}]})
            self.b.set_on(handle, 'Initialized', True)
            # Segment endpoints and the connector's endpoint cache are separate fields.
            # Leaving the latter at its default creates NaN bounds on resize/render.
            self.b.set_on(handle, 'StartPoint', {'$h': start['$h']})
            self.b.set_on(handle, 'EndPoint', {'$h': end['$h']})
        self.set_rect(handle, x, y, width, height)
        if name:
            self.b.set_on(handle, "Name", name)
        if text is not None:
            self.b.set_on(handle, "Text", str(text))
        elif kind_key == "shape":
            # a VectorShape renders its name as its caption, which looks like a bug on a background card
            self.b.set_on(handle, "Text", "")
        for key, value in (extra or {}).items():
            self.b.set_on(handle, key, value)
        return self._insert_widget(package, handle, x, y)

    def _insert_widget(self, package: int, widget: int, x: float, y: float) -> int:
        """Insert a widget through the editor's own pipeline so the edit lands on the undo stack.

        Two things matter here:
        * a plain DiagramObjects.Add() shows up on the canvas but is invisible to Ctrl+Z, while
          editor.xFUI() + helper.zjzI() is exactly what dragging a widget from the toolbox does;
        * zjzI() *copies* the widget into the live diagram at (point + the widget's own rect), so
          the copy - not the original - is what the document now holds. Passing (0, 0) keeps the
          widget's own rect authoritative, and the returned handle is the live copy.
        """
        diagram = self.diagram(package)
        objects = self.objects(package)
        before = self._id_set(objects)
        try:
            owner = self.b.invoke_on(diagram, "btnD")
            temp = self.b.ctor("hJat.OJa9", [{"$h": owner["$h"]}])["$h"]
            scratch = self.b.get_on(temp, "DiagramObjects")["$h"]
            self.b.invoke_on(scratch, "cJ4T", [{"$arr": [{"$h": widget}]}])
            editor = self.b.get_on(self.client, "Editor")["$h"]
            payload = self.b.invoke_on(editor, "xFUI",
                                       [{"$h": temp}, {"$h": scratch}, False, None, True, False])
            helper = self.b.get_on(editor, "LFyv")["$h"]
            origin = self.b.ctor("m5wr.f5wV", [0.0, 0.0])
            self.b.invoke_on(helper, "zjzI",
                             [{"$h": payload["$h"]}, False, {"$h": origin["$h"]}, False, False])
        except (BridgeError, AxureError) as exc:
            # A timed-out insert may have already modified the document.
            # Never fall back to Add when the collection changed.
            if set(self._id_set(objects)) != set(before):
                raise AxureError('Insertion failed after a collection change; inspect the page') from exc
            self.b.invoke_on(objects, "Add", [{"$h": widget}])

        after = self._id_set(objects)
        fresh = set(after) - set(before)
        if len(fresh) != 1 or not set(before).issubset(after):
            raise AxureError('Cannot identify a unique inserted widget')
        return after[fresh.pop()]

    def _id_set(self, objects: int) -> dict:
        """Map stable IDs to current handles without accepting a truncated read."""
        entries = self.b.iter(objects, limit=4001) or []
        if len(entries) > 4000 or int(self.b.get_on(objects, 'Count')) != len(entries):
            raise AxureError('Incomplete or oversized widget collection during insertion')
        result = {}
        for item in entries:
            handle = item.get('$h') if isinstance(item, dict) else None
            if not handle:
                raise AxureError('Invalid widget during insertion')
            key = self.b.identity(handle)['id']
            if not key or key in result:
                raise AxureError('Invalid or duplicate identity during insertion')
            result[key] = handle
        return result

    def set_rect(self, widget: int, x: float, y: float, width: float, height: float) -> None:
        rect = self.b.ctor("h5uH.j5u5", [float(x), float(y), float(width), float(height)])
        self.b.invoke_on(widget, "YJ0S", [{"$h": rect["$h"]}, True])
        if self.b.identity(widget).get('type') == WIDGET_TYPES['connector']:
            start = self.b.ctor(self.win_symbols['point_type'], [float(x), float(y)])
            end = self.b.ctor(self.win_symbols['point_type'], [float(x + width), float(y + height)])
            self.b.set_on(widget, 'StartPoint', {'$h': start['$h']})
            self.b.set_on(widget, 'EndPoint', {'$h': end['$h']})

    def widget_info(self, widget: int) -> dict:
        info: dict = {}
        for prop in ("Name", "TypeName", "FriendlyTypeName", "Text",
                     "X", "Y", "Width", "Height", "Visible", "IsLocked"):
            try:
                info[prop] = self.b.get_on(widget, prop)
            except BridgeError:
                pass
        info["handle"] = widget
        try:
            initial_visible = self.b.get_on(self._style_handle(widget), "Visible")
        except BridgeError:
            pass
        else:
            if isinstance(initial_visible, bool):
                info["InitialVisible"] = initial_visible
        return info

    def widgets(self, package: int, deep: bool = False) -> list[dict]:
        """Widgets on the page. deep=True also walks into groups/layers.

        Deep walking stays opt-in: touching the DiagramObjects of every child object (table cells,
        panel states) is expensive and, for some containers, can destabilise the app. Axure keeps
        group members in the page's global collection AND in the layer's membership list, so the
        deep walk deduplicates by identity and tags members with their parent group.
        """
        out = []
        seen = set()

        def walk(objects: int, group: str | None) -> None:
            for item in self.b.iter(objects, limit=2000) or []:
                handle = item.get("$h") if isinstance(item, dict) else None
                if not handle:
                    continue
                try:
                    ident = self.b.identity(handle)["id"]
                except BridgeError:
                    ident = None
                if ident is not None and ident in seen:
                    continue
                if ident is not None:
                    seen.add(ident)
                info = self.widget_info(handle)
                if group:
                    info["group"] = group
                out.append(info)
                if deep:
                    try:
                        inner = self.b.get_on(handle, "DiagramObjects")
                    except BridgeError:
                        continue
                    if isinstance(inner, dict) and "$h" in inner:
                        walk(inner["$h"], info.get("Name") or group)

        walk(self.objects(package), None)
        return out

    def _collect_handles(self, objects: int, deep: bool = False, depth: int = 0) -> list[int]:
        handles = []
        for item in self.b.iter(objects, limit=2000) or []:
            handle = item.get("$h") if isinstance(item, dict) else None
            if not handle:
                continue
            handles.append(handle)
            if deep and depth < 4:
                try:
                    inner = self.b.get_on(handle, "DiagramObjects")
                except BridgeError:
                    continue
                if isinstance(inner, dict) and "$h" in inner:
                    handles.extend(self._collect_handles(inner["$h"], deep, depth + 1))
        return handles

    def find_widget(self, package: int, name: str) -> int | None:
        """Look a widget up by name; if it is not on the top level, descend into groups."""
        objects = self.objects(package)
        for item in self.b.iter(objects, limit=2000) or []:
            handle = item.get("$h") if isinstance(item, dict) else None
            if not handle:
                continue
            try:
                if self.b.get_on(handle, "Name") == name:
                    return handle
            except BridgeError:
                continue
        for handle in self._collect_handles(objects, deep=True):
            try:
                if self.b.get_on(handle, "Name") == name:
                    return handle
            except BridgeError:
                continue
        return None

    # ---------- styling ----------

    @staticmethod
    def _colour(bridge: Bridge, hex_or_rgb) -> int:
        """m5k3 from '#RRGGBB' / '#AARRGGBB' / (r, g, b[, a])."""
        if isinstance(hex_or_rgb, (tuple, list)):
            parts = list(hex_or_rgb) + [255] * (4 - len(hex_or_rgb))
            r, g, bl, a = (int(v) for v in parts[:4])
        else:
            text = str(hex_or_rgb).strip().lstrip("#")
            if len(text) == 3:
                text = "".join(c * 2 for c in text)
            if len(text) == 6:
                r, g, bl = (int(text[i:i + 2], 16) for i in (0, 2, 4))
                a = 255
            elif len(text) == 8:
                a, r, g, bl = (int(text[i:i + 2], 16) for i in (0, 2, 4, 6))
            else:
                raise AxureError(f"bad colour {hex_or_rgb!r}; use #RRGGBB or #AARRGGBB")
        argb = ((a & 0xFF) << 24) | ((r & 0xFF) << 16) | ((g & 0xFF) << 8) | (bl & 0xFF)
        return bridge.invoke("B5kg.m5k3", "w5kx", [argb])["$h"]

    def _fill(self, hex_or_rgb) -> int:
        """A fresh IHVp.uHV0 fill. Never mutate a style's existing fill: style objects are shared
        between widgets, so in-place edits leak onto every widget using the same default style."""
        return self.b.ctor("IHVp.uHV0", [{"$h": self._colour(self.b, hex_or_rgb)}])["$h"]

    def _style_handle(self, widget: int) -> int:
        return self.b.invoke_on(widget, "vJOH")["$h"]

    def style(self, package: int, name: str = "", handle: int | None = None, **options) -> dict:
        """Set visual style properties on one widget.

        Supported option keys: fill, text_color, border_color, border_width, corner_radius,
        opacity, font, font_size, bold, italic, underline, strikethrough, align, valign,
        line_spacing, letter_spacing, padding (list of 1-4), border_visible, rotations.
        """
        widget = self.resolve_widget(package, name, handle)
        style = self._style_handle(widget)
        applied: dict = {}

        def put(prop, value):
            self.b.set_on(style, prop, value)
            applied[prop] = value

        for key, prop in (("fill", "Fill"), ("text_color", "ForeGroundFill"),
                          ("border_color", "BorderFill")):
            if options.get(key) is not None:
                self.b.set_on(style, prop, {"$h": self._fill(options[key])})
                applied[key] = options[key]

        scalars = {
            "border_width": "BorderWidth",
            "corner_radius": "CornerRadius",
            "opacity": "Opacity",
            "font_size": "FontSize",
            "line_spacing": "LineSpacing",
            "letter_spacing": "CharacterSpacing",
            "rotation": "Rotation",
        }
        for key, prop in scalars.items():
            if options.get(key) is not None:
                put(prop, float(options[key]))

        if options.get("font") is not None:
            put("FontName", str(options["font"]))

        for key, prop in (("bold", "Bold"), ("italic", "Italic")):
            if options.get(key) is not None:
                put(prop, "TRUE" if options[key] else "FALSE")

        for key, prop in (("underline", "Underline"), ("strikethrough", "Strikethrough")):
            if options.get(key) is not None:
                put(prop, bool(options[key]))

        align_map = {"left": "Near", "center": "Center", "centre": "Center",
                     "right": "Far", "justify": "Justify"}
        if options.get("align"):
            put("HorizontalAlignment", align_map[str(options["align"]).lower()])
        if options.get("valign"):
            valign_map = {"top": "Near", "middle": "Center", "center": "Center",
                          "centre": "Center", "bottom": "Far"}
            put("VerticalAlignment", valign_map[str(options["valign"]).lower()])

        padding = options.get("padding")
        if padding:
            values = list(padding) if isinstance(padding, (list, tuple)) else [padding] * 4
            values = (values + values[-1:] * 4)[:4]
            for prop, value in zip(("PaddingLeft", "PaddingTop", "PaddingRight", "PaddingBottom"), values):
                put(prop, float(value))

        if options.get("border_visible") is not None:
            put("BorderVisibility", "All" if options["border_visible"] else "None")

        if options.get("line_pattern"):
            put("LinePattern", str(options["line_pattern"]))

        return self._style_summary(style)

    def _style_summary(self, style: int) -> dict:
        summary = {}
        for prop in ("FontName", "FontSize", "Bold", "Italic", "Underline",
                     "Opacity", "CornerRadius", "BorderWidth", "HorizontalAlignment",
                     "VerticalAlignment", "LineSpacing", "CharacterSpacing", "Rotation",
                     "PaddingLeft", "PaddingTop", "PaddingRight", "PaddingBottom"):
            try:
                summary[prop] = self.b.get_on(style, prop)
            except BridgeError:
                pass
        for prop in ("Fill", "ForeGroundFill", "BorderFill"):
            try:
                fill = self.b.get_on(style, prop)
                if isinstance(fill, dict) and "$h" in fill:
                    dump = self.b.dump(fill["$h"], depth=2, limit=4) or {}
                    colour = dump.get("Color") or {}
                    if isinstance(colour, dict) and "$h" in colour:
                        r, g, bl, alpha = self._rgba(colour["$h"])
                        summary[prop] = "#{:02X}{:02X}{:02X}".format(r, g, bl)
                        summary[prop + 'ARGB'] = '#{:02X}{:02X}{:02X}{:02X}'.format(alpha, r, g, bl)
            except BridgeError:
                pass
        return summary

    def _rgb(self, colour_handle: int) -> tuple[int, int, int]:
        return self._rgba(colour_handle)[:3]

    def _rgba(self, colour_handle: int) -> tuple[int, int, int, int]:
        """m5k3 keeps the channels in four private byte fields; only A/R/B have properties."""
        values = {}
        for name in ("p5ex", "e5ee", "R5eM", "i5eC", "R", "B"):
            try:
                values[name] = int(self.b.get_on(colour_handle, name) or 0)
            except BridgeError:
                pass
        a = values.get("p5ex", values.get("A", 255))
        r = values.get("e5ee", values.get("R", 0))
        g = values.get("R5eM", 0)
        bl = values.get("i5eC", values.get("B", 0))
        return r, g, bl, a

    def widget_style(self, package: int, name: str = "", handle: int | None = None) -> dict:
        widget = self.resolve_widget(package, name, handle)
        return self._style_summary(self._style_handle(widget))

    # ---------- interactions ----------

    def _ix_map(self, widget: int) -> int:
        """KJm7.GIss() -> MJuB.gJuG, the widget's interaction map (itself a tree of nodes)."""
        return self.b.invoke_on(widget, "GIss")["$h"]

    def interactions(self, widget: int) -> list[dict]:
        ix = self._ix_map(widget)
        events = self.b.invoke_on(ix, 'SJuj')
        event_entries = (self.b.iter(events['$h'], limit=100)
                         if isinstance(events, dict) and '$h' in events else []) or []
        if not event_entries:
            return []
        names = {}
        package = None
        try:
            package = self.active_package()
            for handle in self._collect_handles(self.objects(package), deep=True):
                try:
                    names[self.b.invoke_on(handle, "Mtn3")] = self.b.get_on(handle, "Name")
                except BridgeError:
                    continue
        except BridgeError:
            pass
        out = []
        for item in event_entries:
            handle = item.get("$h") if isinstance(item, dict) else None
            if not handle:
                continue
            record = {"type": self.b.get_on(handle, "EventType"),
                      "cases": []}
            cases = self.b.invoke_on(ix, "YJuS", [{"$h": handle}])
            for case in (self.b.iter(cases["$h"], limit=100) if isinstance(cases, dict) else []):
                ch = case.get("$h") if isinstance(case, dict) else None
                if not ch:
                    continue
                entry = {"description": None, "actions": []}
                try:
                    entry["description"] = self.b.get_on(ch, "Description")
                except BridgeError:
                    pass
                acts = self.b.invoke_on(ix, "vJu1", [{"$h": ch}])
                for action in (self.b.iter(acts["$h"], limit=100) if isinstance(acts, dict) else []):
                    ah = action.get("$h") if isinstance(action, dict) else None
                    if not ah:
                        continue
                    info = {"type": None, "text": None}
                    for prop in ("TypeName", "EditorText", "ActionDescription"):
                        try:
                            info[prop] = self.b.get_on(ah, prop)
                        except BridgeError:
                            pass
                    targets = self._action_targets(ah, names)
                    if targets:
                        info["targets"] = targets
                    entry["actions"].append(info)
                record["cases"].append(entry)
            out.append(record)
        return out

    def _action_targets(self, action: int, names: dict) -> list[dict] | None:
        """Per-target readback for path-info actions (bNAk) and the scroll_to path."""
        out = []
        try:
            mapping = self.b.get_on(action, "bNAk")
            entries = (self.b.iter(mapping["$h"], limit=100)
                       if isinstance(mapping, dict) and "$h" in mapping else [])
            for kvp in entries or []:
                kh = kvp.get("$h") if isinstance(kvp, dict) else None
                if not kh:
                    continue
                entry = {}
                try:
                    key = self.b.get_on(kh, "Key")["$h"]
                    try:
                        marker = self.b.get_on(key, "xJfE")
                    except BridgeError:
                        marker = self.b.identity(key).get("str")
                    if names.get(marker):
                        entry["widget"] = names.get(marker)
                    else:
                        entry["widget"] = str(marker)
                except BridgeError:
                    pass
                try:
                    value = self.b.get_on(kh, "Value")["$h"]
                    for field in ("FadeActionType", "EnableAction", "SetStateType", "StateValueText",
                                  "BringToFront", "Expand", "OpacityText"):
                        try:
                            entry[field] = self.b.get_on(value, field)
                        except BridgeError:
                            pass
                    value_type = self.b.identity(value)['type']
                    if value_type == 'Axure.DocumentModel.Interaction.ApplyStyleInfo':
                        entry['style'] = self._style_summary(self.b.get_on(value, 'Style')['$h'])
                    elif value_type == 'Axure.DocumentModel.Interaction.SetImageStatesInfo':
                        entry['images'] = self._interaction_image_summary(value)
                except BridgeError:
                    pass
                if entry:
                    out.append(entry)
        except BridgeError:
            pass
        if not out:
            try:
                frames = self.b.get_on(action, 'FrameToTarget')['$h']
            except BridgeError:
                frames = None
            if frames is not None:
                for item in self.b.iter(frames, limit=101) or []:
                    path = self.b.get_on(item['$h'], 'Key')['$h']
                    try:
                        marker = self.b.get_on(path, 'xJfE')
                    except BridgeError:
                        marker = self.b.identity(path).get('str')
                    destination = self.b.get_on(item['$h'], 'Value')['$h']
                    out.append({'widget': names.get(marker) or str(marker), 'link': self._link_summary(destination)})
        if not out:
            try:
                target = self.b.get_on(action, 'Target')
                if isinstance(target, dict) and '$h' in target:
                    out.append({'link': self._link_summary(target['$h']),
                                'link_type': self.b.get_on(action, 'CurrentLinkType')})
            except BridgeError:
                pass
        if not out:
            try:
                path = self.b.get_on(action, "TargetWidgetPath")
                if isinstance(path, dict) and "$h" in path:
                    marker = self.b.get_on(path["$h"], "xJfE")
                    out.append({"widget": names.get(marker) or str(marker)})
            except BridgeError:
                pass
        return out or None

    def _link_summary(self, target: int) -> dict:
        kind = self.b.get_on(target, 'TargetType')
        out = {'type': kind}
        if kind == 'Page':
            out['page_id'] = self.b.get_on(target, 'TargetPagePackageId')
        elif kind == 'WebUrl':
            out['url'] = self.b.get_on(target, 'Hyperlink')
        return out

    def _interaction_image_summary(self, info: int) -> list[dict]:
        states = self.b.invoke_on(info, self.win_symbols['image_action_states'])['$h']
        count = int(self.b.get_on(states, 'Count'))
        if not 0 <= count <= 64:
            raise AxureError('Interaction image states exceed the checked copy limit')
        entries = self.b.iter(states, limit=count + 1) or []
        if len(entries) != count:
            raise AxureError('Interaction image state readback is incomplete')
        result = []
        for entry in entries:
            state = self.b.get_on(entry['$h'], 'Key')
            value = self.b.get_on(entry['$h'], 'Value')['$h']
            if self.b.get_on(value, 'IsStaticImage'):
                data = self._image_asset_bytes(self.b.get_on(value, 'StaticImage'))
                result.append({'state': state, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest() if data else None})
            else:
                result.append({'state': state, 'expression': self.b.get_on(value, 'ImageLiteralText')})
        return result

    def add_interaction(self, package: int, name: str = "", handle: int | None = None,
                        event: str = "OnClick", action: str = "navigate",
                        target_page_id: str | None = None, link_type: str = "Current",
                        wait_ms: int | None = None, target_widget: str | None = None,
                        fade: str | None = None, value: float | None = None,
                        mode: str | None = None, image_base64: str | None = None,
                        filename: str = 'image.png', style: dict | None = None) -> dict:
        """Attach a single action to an event (shorthand for add_actions)."""
        widget = self.resolve_widget(package, name, handle)
        return self.add_actions(package, handle=widget, event=event, actions=[{
            "action": action, "target_page_id": target_page_id, "link_type": link_type,
            "wait_ms": wait_ms, "target_widget": target_widget, "fade": fade,
            "value": value, "mode": mode, 'image_base64': image_base64,
            'filename': filename, 'style': style}])

    def add_actions(self, package: int, name: str = "", handle: int | None = None,
                    event: str = "OnClick", actions: list[dict] | None = None) -> dict:
        """Add several actions to ONE event in a single pass.

        Adding actions one call at a time can leave the interaction tree in a shape Axure
        refuses to reload (observed: InvalidCastException, an action ending up inside the page's
        widget collection). Doing the whole event at once keeps the tree consistent:
        one event, one case, N actions.
        """
        actions = list(actions or [])
        if not actions:
            raise AxureError("add_actions needs at least one action")
        widget = self.resolve_widget(package, name, handle)
        built = [self._build_action(package, spec.get('action', 'navigate'), spec.get('target_page_id'),
                 spec.get('link_type', 'Current'), spec.get('wait_ms'), spec.get('target_widget'),
                 spec.get('fade'), spec.get('value'), spec.get('mode'),
                 image_base64=spec.get('image_base64'), filename=spec.get('filename', 'image.png'),
                 style=spec.get('style')) for spec in actions]
        ix = self._ix_map(widget)
        root = self.b.get_on(ix, "Tree")["$h"]

        event_node = self.b.invoke_on(ix, "fJuI", [event])
        if not (isinstance(event_node, dict) and "$h" in event_node and event_node.get("$h")):
            ix_event = self.b.ctor("Axure.DocumentModel.Interaction.IxEvent",
                                   [{"$h": package}, event])
            node = self.b.invoke_on(ix, "TNFt", [None, {"$h": root}, 0, {"$h": ix_event["$h"]}])
            event_node = {"$h": node["$h"]}

        case = self.b.ctor("Axure.DocumentModel.Interaction.IxCase", [{"$h": package}])
        case_node = self.b.invoke_on(ix, "TNFt",
                                     [None, {"$h": event_node["$h"]}, 0, {"$h": case["$h"]}])

        inserted = 0
        for handle_action, deferred in built:
            self.b.invoke_on(ix, "TNFt", [None, {"$h": case_node["$h"]}, inserted,
                                           {"$h": handle_action}])
            if deferred:
                # value setters need the case context, so they run after the insertion
                self._apply_deferred(handle_action, deferred)
            inserted += 1
        return {"widget": self.widget_info(widget).get("Name"), "event": event,
                "actions": inserted, "interactions": self.interactions(widget)}

    # Target path identities must remain separate from their referenced widget identities.
    # their target paths (sJ8l.dJ8s) were built with the (package, guid) ctor, which makes the
    # WIDGET's Guid the path object's own identity - on reload the stored reference resolves to
    # the widget itself, the interaction map gains a widget payload, and Axure either drops the
    # action or fails the whole page load. Targets are now registered through pIyY on a path with
    # its own identity, and per-target values are set after the action is inserted into the case
    # (the setters need the case's DataSet context).

    def _safe_path(self, package: int, guid: str) -> int:
        """A widget-target path (dJ8s) that owns its identity; the widget Guid is only the marker."""
        return self.b.ctor("sJ8l.dJ8s", [{"$h": package}, None, None, {"$guid": guid}])["$h"]

    def _action_target(self, package: int, action: int, guid: str) -> int:
        """Register one target widget on a path-info action and return its path."""
        path = self._safe_path(package, guid)
        self.b.invoke_on(action, "pIyY", [{"$h": path}])
        return path

    def _empty_scope(self) -> int:
        """An empty local-variable scope: the configured value is a plain literal."""
        return self.b.ctor("VJs7.cJsP", [])["$h"]

    def _apply_deferred(self, action: int, deferred: dict) -> None:
        """Set per-target values AFTER the action is in the case tree."""
        kind = deferred["kind"]
        path = deferred["path"]
        value = deferred.get("value")
        if kind == "panel_state":
            scope = self._empty_scope()
            self.b.invoke_on(action, "TNzl", [{"$h": path}, deferred.get("state_text"),
                                              {"$h": scope}])
            mapping = self.b.get_on(action, 'bNAk')['$h']
            info = self.b.invoke_on(mapping, 'get_Item', [{'$h': path}])['$h']
            self.b.set_on(info, 'SetStateType', 'Value')
            return
        setter = {
            "set_opacity": "zNzj", "move": "TNQY", "rotate": "qNAz", "resize": "xSBg",
        }[kind]
        scope = self._empty_scope()
        self.b.invoke_on(action, setter, [{"$h": path}, str(value), {"$h": scope}])

    def _build_action(self, package: int, action: str, target_page_id=None, link_type="Current",
                      wait_ms=None, target_widget=None, fade=None, value=None, mode=None,
                      *, image_base64=None, filename='image.png', style=None):
        """Create one IxAction object. Returns (handle, deferred) - deferred value setters must
        run after the action has been inserted into its case (None when there is nothing to set)."""
        action_lower = action.lower()
        if action_lower == "native_back":
            if target_page_id or link_type != "Current":
                raise AxureError("native_back uses Current and takes no page id")
            target = self.b.ctor('Axure.DocumentModel.Interaction.IxTarget',
                                 [{'$h': package}])['$h']
            self.b.set_on(target, 'TargetType', 'BackUrl')
            window = self.b.ctor('Axure.DocumentModel.Interaction.IxLinkWindowAction',
                                 [{'$h': package}, 'Current'])['$h']
            self.b.set_on(window, 'Target', {'$h': target})
            return window, None
        if action_lower in ("navigate", "openlink", "link"):
            if not target_page_id:
                raise AxureError("navigate action needs target_page_id")
            target = self._page_link_target(package, target_page_id)
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxLinkWindowAction",
                                    [{"$h": package}, link_type])
            self.b.set_on(ix_action['$h'], 'Target', {'$h': target})
            return ix_action["$h"], None
        if action_lower in ("close", "closecurrent"):
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxCloseCurrentAction",
                                    [{"$h": package}])
            return ix_action["$h"], None
        if action_lower == "wait":
            duration = 500 if wait_ms is None else wait_ms
            if type(duration) is not int or duration < 0:
                raise AxureError('wait_ms must be a nonnegative integer')
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxWaitAction",
                                    [{"$h": package}])
            self.b.set_on(ix_action["$h"], "WaitTime", duration)
            return ix_action["$h"], None

        need_target = action_lower != "close"
        if need_target and not target_widget:
            raise AxureError(f"action {action_lower} needs target_widget")
        target_guid = None
        path = None
        if target_widget:
            target = self.resolve_widget(package, target_widget)
            target_guid = self.b.invoke_on(target, "Mtn3")

        if action_lower in ('set_opacity', 'move', 'rotate', 'resize'):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise AxureError(f'action {action_lower} needs a finite numeric value')
            if (action_lower == 'set_opacity' and not 0 <= value <= 1) or (action_lower == 'resize' and value < 0):
                raise AxureError(f'Value is outside the supported range for {action_lower}')
        durations = None
        if action_lower in ("set_panel_state", "show_hide", "set_opacity", "move", "rotate",
                            "resize"):
            durations = self.b.call("makedict", key="System.String", value="System.Double")["$h"]

        deferred = None
        if action_lower in ("set_panel_state", "set_state"):
            if self.b.identity(target)['type'] != WIDGET_TYPES['dynamicpanel']:
                raise AxureError('set_panel_state requires a dynamicpanel target')
            if not value:
                raise AxureError("set_panel_state needs value (the state name or 1-based index)")
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxSetPanelStateAction",
                                    [{"$h": package}, {"$h": durations}])
            path = self._action_target(package, ix_action["$h"], target_guid)
            deferred = {"kind": "panel_state", "path": path,
                        "state_text": self._resolve_panel_state(target, value)}
        elif action_lower == "show_hide":
            fade_mode = str(fade or "show").title()
            if fade_mode not in ("Show", "Hide", "Toggle"):
                raise AxureError(f"fade must be show/hide/toggle, got {fade!r}")
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxFadeWidgetAction",
                                    [{"$h": package}, fade_mode, {"$h": durations}])
            self._action_target(package, ix_action["$h"], target_guid)
        elif action_lower == "scroll_to":
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxScrollToWidgetAction",
                                    [{"$h": package}])
            self.b.set_on(ix_action["$h"], "TargetWidgetPath",
                          {"$h": self._safe_path(package, target_guid)})
        elif action_lower == "focus":
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxSetFocusOnWidgetAction",
                                    [{"$h": package}])
            self._action_target(package, ix_action["$h"], target_guid)
        elif action_lower == "set_image":
            try:
                image_data = base64.b64decode(image_base64, validate=True) if isinstance(image_base64, str) else b''
            except (ValueError, TypeError) as exc:
                raise AxureError('set_image interaction needs valid image_base64') from exc
            if not image_data:
                raise AxureError('set_image interaction needs nonempty image_base64')
            if self.b.identity(target)['type'] != WIDGET_TYPES['image']:
                raise AxureError('set_image interaction requires an image target')
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxSetImageAction",
                                    [{"$h": package}])
            path = self._action_target(package, ix_action['$h'], target_guid)
            self._interaction_image(package, ix_action['$h'], path, image_data, filename)
        elif action_lower == "apply_style":
            supported = {'fill', 'text_color', 'border_color', 'border_width', 'corner_radius', 'font_size', 'opacity'}
            if not isinstance(style, dict) or not style or set(style) - supported:
                raise AxureError('apply_style requires a nonempty style containing supported color or numeric properties')
            for key, item in style.items():
                if key in {'fill', 'text_color', 'border_color'}:
                    if not isinstance(item, str) or len(item.lstrip('#')) not in (3, 6, 8):
                        raise AxureError(f'Invalid interaction style color: {key}')
                    try: int(item.lstrip('#'), 16)
                    except ValueError as exc: raise AxureError(f'Invalid interaction style color: {key}') from exc
                elif type(item) not in (int, float) or not math.isfinite(item) or item < 0 or (key == 'opacity' and item > 1):
                    raise AxureError(f'Invalid interaction style value: {key}')
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxApplyStyleAction",
                                    [{"$h": package}])
            path = self._action_target(package, ix_action['$h'], target_guid)
            info = self._interaction_info(ix_action['$h'], path)
            style_handle = self.b.get_on(info, 'Style')['$h']
            for key, item in style.items():
                prop = {'fill':'Fill', 'text_color':'ForeGroundFill', 'border_color':'BorderFill',
                        'border_width':'BorderWidth', 'corner_radius':'CornerRadius',
                        'font_size':'FontSize', 'opacity':'Opacity'}[key]
                self.b.set_on(style_handle, prop, {'$h':self._fill(item)} if key in {'fill','text_color','border_color'} else float(item))
        elif action_lower == "enable_disable":
            enable_mode = str(mode or "Enable").title()
            if enable_mode not in ("Enable", "Disable", "Toggle"):
                raise AxureError(f"mode must be enable/disable/toggle, got {mode!r}")
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxEnableDisableWidgetsAction",
                                    [{"$h": package}, enable_mode])
            self._action_target(package, ix_action["$h"], target_guid)
        elif action_lower == "link_frame":
            if self.b.identity(target)['type'] != WIDGET_TYPES['inlineframe']:
                raise AxureError('link_frame requires an inlineframe target')
            if not target_page_id:
                raise AxureError('link_frame needs target_page_id')
            destination = self._page_link_target(package, target_page_id)
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxLinkFrameAction",
                                    [{"$h": package}, "Frame"])
            path = self._action_target(package, ix_action['$h'], target_guid)
            self.b.invoke_on(ix_action['$h'], self.win_symbols['frame_link_target'],
                             [{'$h': path}, {'$h': destination}])
        elif action_lower == "panel_order":
            if value is not None and (type(value) not in (bool, int) or value not in (0, 1)):
                raise AxureError('panel_order value must be 1 or 0')
            flag = bool(value) if value is not None else True
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxSetPanelOrderAction",
                                    [{"$h": package}, flag])
            self._action_target(package, ix_action["$h"], target_guid)
        elif action_lower == "expand_collapse":
            if self.b.identity(target)['type'] != 'Axure.DocumentModel.Objects.TreeNodeObject':
                raise AxureError('expand_collapse requires an existing native tree node')
            if value is not None and (type(value) not in (bool, int) or value not in (0, 1)):
                raise AxureError('expand_collapse value must be 1 or 0')
            flag = bool(value) if value is not None else True
            ix_action = self.b.ctor("Axure.DocumentModel.Interaction.IxExpandCollapseTreeAction",
                                    [{"$h": package}, flag])
            self._action_target(package, ix_action["$h"], target_guid)
        elif action_lower in ("set_opacity", "move", "rotate", "resize"):
            cls = {
                "set_opacity": "Axure.DocumentModel.Interaction.IxSetOpacityAction",
                "move": "Axure.DocumentModel.Interaction.IxMoveWidgetAction",
                "rotate": "Axure.DocumentModel.Interaction.IxRotateWidgetAction",
                "resize": "Axure.DocumentModel.Interaction.IxSetWidgetSizeAction",
            }[action_lower]
            ix_action = self.b.ctor(cls, [{"$h": package}, {"$h": durations}])
            path = self._action_target(package, ix_action["$h"], target_guid)
            if action_lower == "set_opacity" and isinstance(value, (int, float)) and 0 <= value <= 1:
                value = int(round(value * 100))  # Windows stores opacity as a percent string
            deferred = {"kind": action_lower, "path": path, "value": value}
        else:
            raise AxureError(
                f"unknown action {action!r}; supported: navigate, native_back, close, wait, scroll_to, focus, "
                "show_hide, set_panel_state, set_opacity, move, rotate, resize, set_image, "
                "apply_style, enable_disable, link_frame, panel_order, expand_collapse")

        return ix_action["$h"], deferred

    def _interaction_info(self, action: int, path: int) -> int:
        mapping = self.b.get_on(action, 'bNAk')['$h']
        return self.b.invoke_on(mapping, 'get_Item', [{'$h': path}])['$h']

    def _interaction_image(self, package: int, action: int, path: int, data: bytes, filename: str) -> None:
        states = self._interaction_info(action, path)
        state = self.b.invoke_on(states, self.win_symbols['image_action_state'], ['Normal'])
        if not isinstance(state, dict) or '$h' not in state:
            state = self.b.ctor('Axure.DocumentModel.Interaction.SetImageStateInfo', [{'$h': package}, 'Normal'])
            mapping = self.b.invoke_on(states, self.win_symbols['image_action_states'])['$h']
            self.b.invoke_on(mapping, 'set_Item', ['Normal', state])
        stream = self.b.ctor('System.IO.MemoryStream', [base64.b64encode(data).decode('ascii')])
        image = self.b.ctor(self.win_symbols['image_type'], [stream, filename, None, False])
        self.b.set_on(state['$h'], 'StaticImage', image)
        self.b.set_on(state['$h'], 'IsStaticImage', True)

    def _page_link_target(self, package: int, page_id: str) -> int:
        try:
            normalized = str(uuid.UUID(str(page_id)))
        except (ValueError, AttributeError) as exc:
            raise AxureError('target_page_id must be a page UUID') from exc
        if not any(str(page['id']).lower() == normalized for page in self.pages()):
            raise AxureError('The navigation target is not a page in the current document')
        target = self.b.ctor('Axure.DocumentModel.Interaction.IxTarget', [{'$h': package}])['$h']
        self.b.set_on(target, 'TargetType', 'Page')
        self.b.set_on(target, 'TargetPagePackageId', {'$guid': normalized})
        return target

    def _resolve_panel_state(self, panel: int, value) -> str:
        """Resolve a state name or 1-based index to the literal Axure stores (1-based index)."""
        try:
            listing = self.b.get_on(panel, "PanelStateNames")
            names = [n for n in (self.b.iter(listing["$h"], limit=200) or [])]
        except BridgeError:
            names = []
        if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
            index = int(value) - 1
            if not 0 <= index < max(len(names), 1):
                raise AxureError(f"panel has no state #{value}")
        else:
            try:
                index = names.index(str(value))
            except ValueError:
                raise AxureError(f"panel has no state {value!r}; states: {names}") from None
        return str(index + 1)

    def clear_interactions(self, widget: int) -> None:
        ix = self._ix_map(widget)
        events = self.b.invoke_on(ix, 'SJuj')
        for item in self.b.iter(events['$h'], limit=100) or []:
            event_type = self.b.get_on(item['$h'], 'EventType')
            node = self.b.invoke_on(ix, 'fJuI', [event_type])
            if not isinstance(node, dict) or '$h' not in node:
                raise AxureError('Cannot locate the interaction event node for removal')
            self.b.invoke_on(node['$h'], 'qJlx')

    # ---------- notes / annotations ----------

    def _annotation(self, package: int):
        return self.b.get_on(package, "Annotation")

    def _annotation_fields(self, annotation: int) -> list[dict]:
        """Field entries for a PAGE annotation.

        `ann.CJih()` can hand back the widget ("DiagramObject") field set once widget notes exist,
        which made page_notes() read the widget note text back. The page field set has to be asked
        for explicitly from the document model, mirroring how the widget one is obtained.
        """
        model = self.b.invoke_on(self.client, self.win_symbols['sitemap_model'])["$h"]
        holder = self.b.get_on(model, "PageFragmentAnnotationFieldSet")
        if isinstance(holder, dict) and "$h" in holder:
            field_set = self.b.invoke_on(holder["$h"], "K5HC")
            if isinstance(field_set, dict) and "$h" in field_set:
                return self._field_entries(field_set["$h"])
        field_set = self.b.invoke_on(annotation, "CJih")
        if not isinstance(field_set, dict) or "$h" not in field_set:
            return []
        return self._field_entries(field_set["$h"])

    def page_notes(self, package: int) -> dict:
        annotation = self._annotation(package)
        if not isinstance(annotation, dict) or "$h" not in annotation:
            return {}
        handle = annotation["$h"]
        out = {}
        for field in self._annotation_fields(handle):
            try:
                out[field["name"]] = self.b.invoke_on(handle, "bJi1", [field["name"]])
            except BridgeError:
                out[field["name"]] = None
        return out

    def set_page_note(self, package: int, text: str, field: str | None = None) -> dict:
        """Write a page note.

        The value is rich text (tSmX.rSma): pull the field's current value with gJiI(propertyId),
        put the string on its Text, then hand it back through XJi5(fieldName, rSma). That is what
        makes the note appear in the Notes panel and persist.
        """
        annotation = self._annotation(package)
        if not isinstance(annotation, dict) or "$h" not in annotation:
            raise AxureError("page has no annotation object")
        handle = annotation["$h"]
        fields = self._annotation_fields(handle)
        if not fields:
            raise AxureError("this document defines no annotation fields")
        target = None
        for entry in fields:
            if field is None or entry["name"] == field:
                target = entry
                break
        if target is None:
            raise AxureError(f"unknown note field {field!r}; available: "
                             f"{[f['name'] for f in fields]}")

        rich = self.b.invoke_on(handle, "gJiI", [{"$guid": target["id"]}])
        rich_handle = rich["$h"]
        # gJiI hands out Axure's shared static default for an unset field; clone so writing here
        # never leaks into other annotations (the same reason set_widget_note clones).
        fresh = self.b.invoke_on(rich_handle, "LSmd")["$h"]
        self.b.set_on(fresh, "Text", str(text))
        self.b.invoke_on(handle, "XJi5", [target["name"], {"$h": fresh}])
        return {"field": target["name"], "text": str(text),
                "empty": self.b.get_on(handle, "IsEmpty")}

    def set_widget_note(self, package: int, name: str = "", handle: int | None = None,
                        text: str = "", field: str | None = None) -> dict:
        """Attach a note to one widget.

        A widget note is a UJiJ living in the diagram's annotation collection (diagram.zIuI()),
        keyed by OwnerId. A fresh UJiJ needs three things before it can hold text:
        vJi6(guid) to bind the owner, JJik("DiagramObject") to set its kind, and the *widget* field
        set (model.DiagramObjectAnnotationFieldSet.K5HC()) for the property ids - using the page
        field set silently returns the page note instead.

        Two details make notes persist and keep them independent:
        - the single-argument constructor must be used. UJiJ(package, guid) gives the annotation the
          widget's Guid as its own object identity, so on reload the stored reference resolves to the
          widget itself - the annotation vanishes and the tree gains a widget payload node.
        - gJiI returns Axure's SHARED static default rich text for an unset field. Cloning it
          (LSmd) before writing is what keeps page and widget notes from overwriting each other and
          is required for the value to survive save/reload.
        """
        widget = self.resolve_widget(package, name, handle)
        guid = self.b.invoke_on(widget, "Mtn3")
        entries = self._widget_note_fields()
        if not entries:
            raise AxureError("this document defines no widget note fields")
        target = next((e for e in entries if field is None or e["name"] == field), None)
        if target is None:
            raise AxureError(f"unknown widget note field {field!r}; available: "
                             f"{[e['name'] for e in entries]}")

        annotation = self.b.ctor("tJiN.UJiJ", [{"$h": package}])["$h"]
        self.b.invoke_on(annotation, "vJi6", [{"$guid": guid}])
        self.b.invoke_on(annotation, "JJik", ["DiagramObject"])
        rich = self.b.invoke_on(annotation, "gJiI", [{"$guid": target["id"]}])["$h"]
        fresh = self.b.invoke_on(rich, "LSmd")["$h"]
        self.b.set_on(fresh, "Text", str(text))
        self.b.invoke_on(annotation, "XJi5", [target["name"], {"$h": fresh}])

        diagram = self.diagram(package)
        collection = self.b.invoke_on(diagram, "zIuI")["$h"]
        existing = self._widget_annotation(collection, guid)
        if existing:
            self.b.invoke_on(collection, "Remove", [{"$h": existing}])
        self.b.invoke_on(collection, "Add", [{"$h": annotation}])
        return {"widget": self.widget_info(widget).get("Name"), "field": target["name"],
                "note": str(text)}

    def _widget_note_fields(self) -> list[dict]:
        model = self.b.invoke_on(self.client, self.win_symbols['sitemap_model'])["$h"]
        holder = self.b.get_on(model, "DiagramObjectAnnotationFieldSet")
        if not isinstance(holder, dict) or "$h" not in holder:
            return []
        field_set = self.b.invoke_on(holder["$h"], "K5HC")
        return self._field_entries(field_set["$h"]) if isinstance(field_set, dict) else []

    def _field_entries(self, field_set: int) -> list[dict]:
        seq = self.b.invoke_on(field_set, "W51X")
        entries = []
        for item in (self.b.iter(seq["$h"], limit=100) if isinstance(seq, dict) else []) or []:
            handle = item.get("$h") if isinstance(item, dict) else None
            if handle:
                entries.append({"name": self.b.get_on(handle, "Name"),
                                "id": self.b.get_on(handle, "PropertyNameId")})
        return entries

    def _widget_annotation(self, collection: int, guid: str) -> int | None:
        seq = self.b.invoke_on(collection, "QJPN")
        for item in (self.b.iter(seq["$h"], limit=500) if isinstance(seq, dict) else []) or []:
            handle = item.get("$h") if isinstance(item, dict) else None
            if handle and self.b.get_on(handle, "OwnerId") == guid:
                return handle
        return None

    def _repair_annotation_tree(self, collection: int) -> int:
        """Drop tree nodes whose payload is not an annotation and return the collection handle.

        Historical writes with UJiJ(package, guid) leave a widget as a tree payload; the tree walk
        in QJPN then fails its UJiJ cast and every read (and later save) blows up. Removing those
        nodes makes the document readable again.
        """
        tree = self.b.get_on(collection, "Tree")
        if not isinstance(tree, dict) or "$h" not in tree:
            return collection
        children = self.b.get_on(tree["$h"], "Children")
        if not isinstance(children, dict) or "$h" not in children:
            return collection
        removed = 0
        for item in (self.b.iter(children["$h"], limit=500) or []):
            node = item.get("$h") if isinstance(item, dict) else None
            if not node:
                continue
            try:
                payload = self.b.invoke_on(collection, "xNFB", [{"$h": node}])
            except BridgeError:
                continue
            if isinstance(payload, dict) and payload.get("$h"):
                identity = self.b.identity(payload["$h"])
                if identity.get("type") == "tJiN.UJiJ":
                    continue
            try:
                self.b.invoke_on(collection, "UIl1", [{"$h": node}])
                removed += 1
            except BridgeError:
                pass
        if removed:
            self.flush_paint()
        return collection

    def widget_notes(self, package: int) -> list[dict]:
        diagram = self.diagram(package)
        collection = self.b.invoke_on(diagram, "zIuI")["$h"]
        seq = None
        try:
            seq = self.b.invoke_on(collection, "QJPN")["$h"]
            items = list(self.b.iter(seq, limit=500) or [])
        except BridgeError:
            # a non-annotation payload node breaks the UJiJ cast inside Axure; repair and retry
            collection = self._repair_annotation_tree(collection)
            seq = self.b.invoke_on(collection, "QJPN")["$h"]
            items = list(self.b.iter(seq, limit=500) or [])
        out = []
        names = {}
        for handle in self._collect_handles(self.objects(package), deep=True):
            try:
                names[self.b.invoke_on(handle, "Mtn3")] = self.b.get_on(handle, "Name")
            except BridgeError:
                continue
        for item in items:
            handle = item.get("$h") if isinstance(item, dict) else None
            if not handle:
                continue
            owner = self.b.get_on(handle, "OwnerId")
            entry = {"owner": owner, "widget": names.get(owner),
                     "kind": self.b.invoke_on(handle, "DJiE"), "fields": {}}
            for field in self._widget_note_fields():
                try:
                    entry["fields"][field["name"]] = self.b.invoke_on(handle, "bJi1",
                                                                      [field["name"]])
                except BridgeError:
                    pass
            out.append(entry)
        return out

    # ---------- rich text ----------

    def set_rich_text(self, package: int, name: str = "", handle: int | None = None,
                      text: str = "", paragraphs: list[str] | None = None) -> dict:
        """Write multi-paragraph text into the widget's RichTextPanel.

        Only TextRectObject-derived widgets (shapes, headings, paragraphs) carry a RichTextPanel;
        plain-text widgets (TextBox/TextArea) take a newline string through the normal Text property
        instead. Paragraph breaks are simply newlines inside tSmX.rSma.Text.
        """
        widget = self.resolve_widget(package, name, handle)
        body = text if paragraphs is None else "\n".join(paragraphs)
        if not body:
            raise AxureError("set_rich_text needs text or paragraphs")
        try:
            panel = self.b.get_on(widget, "RichTextPanel")
        except BridgeError:
            self.b.set_on(widget, "Text", body)
            return {"widget": self.widget_info(widget).get("Name"), "paragraphs": body.count("\n") + 1,
                    "mode": "plain-text"}
        # Text also invalidates the model's cached plain-text/render representation.
        # Mutating AttrString.Text alone left screenshots and get_page on the old caption.
        self.b.set_on(widget, 'Text', body)
        return {"widget": self.widget_info(widget).get("Name"), "paragraphs": body.count("\n") + 1,
                "mode": "rich-text"}

    def rich_text(self, widget: int) -> str:
        panel = self.b.get_on(widget, "RichTextPanel")
        rich = self.b.get_on(panel["$h"], "AttrString")
        return self.b.get_on(rich["$h"], "Text")

    # ---------- tables ----------

    def set_table(self, package: int, name: str = "", handle: int | None = None,
                  rows: int | None = None, columns: int | None = None,
                  data: list[list[str]] | None = None,
                  row_heights: list[float] | None = None,
                  column_widths: list[float] | None = None) -> dict:
        """Resize a table and fill its cells.

        The Windows adapter snapshots dimensions and text before resizing,
        then verifies the requested changes before the caller saves.
        """
        if data is not None and (not isinstance(data, list) or any(not isinstance(row, list)
                or any(not isinstance(value, str) for value in row) for row in data)):
            raise AxureError('table data must be a two-dimensional array of strings')
        if data:
            rows = len(data) if rows is None else rows
            columns = max(map(len, data)) if columns is None else columns
        for label, value in [('rows', rows), ('columns', columns)]:
            if value is not None and (type(value) is not int or value < 1):
                raise AxureError(f'{label} must be a positive integer')
        widget = self.resolve_widget(package, name, handle)
        if self.b.identity(widget)['type'] != WIDGET_TYPES['table']:
            raise AxureError('set_table requires a table widget')
        original_rows, original_columns = (int(self.b.get_on(widget, prop)) for prop in ('Rows', 'Columns'))
        rows = original_rows if rows is None else rows
        columns = original_columns if columns is None else columns
        if rows * columns > 10000:
            raise AxureError('table dimensions exceed the 10000-cell limit')
        if data and (len(data) > rows or any(len(row) > columns for row in data)):
            raise AxureError('table data exceeds the requested dimensions')
        for label, values, count in [('row_heights', row_heights, rows), ('column_widths', column_widths, columns)]:
            if values is not None and (len(values) != count or any(type(value) not in (int, float)
                    or not math.isfinite(value) or value <= 0 for value in values)):
                raise AxureError(f'{label} must contain {count} positive dimensions')
        from .windows_table import update
        return update(self, widget, rows, columns, data, row_heights, column_widths)

    def same_size(self, package: int, names: list[str], mode: str = "both",
                  reference: str = "first") -> list[dict]:
        """Make widgets the same width / height / both, using the first one as the reference."""
        widgets = [self.resolve_widget(package, n) for n in names]
        if len(widgets) < 2:
            raise AxureError("same_size needs at least two widgets")
        boxes = [self._box(w) for w in widgets]
        base = boxes[0]
        mode = mode.lower()
        out = []
        for widget, box in zip(widgets, boxes):
            width = base["w"] if mode in ("width", "both") else box["w"]
            height = base["h"] if mode in ("height", "both") else box["h"]
            self.set_rect(widget, box["x"], box["y"], width, height)
            out.append({"name": self.widget_info(widget).get("Name"), "width": width, "height": height})
        return out

    # ---------- dynamic panels ----------

    def panel_states(self, package: int, name: str = "", handle: int | None = None) -> dict:
        widget = self.resolve_widget(package, name, handle)
        names = []
        try:
            listing = self.b.get_on(widget, "PanelStateNames")
            names = list(self.b.iter(listing["$h"], limit=200) or [])
        except BridgeError:
            pass
        return {"widget": self.widget_info(widget).get("Name"),
                "count": self.b.get_on(widget, "NumberOfPanelStates"),
                "states": [n for n in names]}

    def add_panel_state(self, package: int, name: str = "", handle: int | None = None,
                        count: int = 1, state_name: str | None = None) -> dict:
        """Append states to a dynamic panel by duplicating an existing one.

        The panel offers no "add state" API - the only route that survives serialisation is the
        edit command `DynamicPanelStatesEdit.DuplicateState(state, index)` followed by Commit().
        (`panel.eNaz(...)` also bumps the count but produces a document that cannot be saved.)
        """
        widget = self.resolve_widget(package, name, handle)
        added = []
        for _ in range(max(1, int(count))):
            states = self.b.call("iter", handle=self.b.get_on(widget, "SubDiagrams")["$h"],
                                 limit=200) or []
            if not states:
                raise AxureError("this panel has no state to duplicate")
            source = states[0]["$h"]
            edit = self.b.call("invoke",
                               type="Axure.DocumentModel.Objects.DynamicPanelStatesEdit",
                               method="DuplicateState", args=[{"$h": source}, 0])
            self.b.invoke_on(edit["$h"], "Commit")
            added.append(True)

        if state_name:
            states = self.b.call("iter", handle=self.b.get_on(widget, "SubDiagrams")["$h"],
                                 limit=200) or []
            if states:
                target = states[-1]["$h"]
                rename = self.b.call("invoke",
                                     type="Axure.DocumentModel.Objects.DynamicPanelStatesEdit",
                                     method="oNaV", args=[{"$h": target}, str(state_name)])
                try:
                    self.b.invoke_on(rename["$h"], "Commit")
                except BridgeError:
                    pass
        return self.panel_states(package, handle=widget)

    # ---------- grouping ----------

    def group(self, package: int, names: list[str], name: str = "group") -> dict:
        """Use native grouping so members remain registered in the page collection."""
        from .windows_copy import inventory, LAYER
        if len(names) < 2 or len(set(names)) != len(names):
            raise AxureError("group needs at least two widgets")
        before = inventory(self, package)
        widgets = []
        identities = []
        for item in names:
            matches = [(key, record['handle']) for key, record in before.items()
                       if self.b.get_on(record['handle'], 'Name') == item]
            if len(matches) != 1:
                raise AxureError('Group source names must identify unique widgets')
            key, handle = matches[0]
            identities.append(key)
            widgets.append(handle)
        if len({before[key]['parent'] for key in identities}) != 1:
            raise AxureError('Group members must share the same parent')
        boxes = [self._box(w) for w in widgets]
        left = min(b["x"] for b in boxes)
        top = min(b["y"] for b in boxes)
        right = max(b["x"] + b["w"] for b in boxes)
        bottom = max(b["y"] + b["h"] for b in boxes)

        editor = self.b.get_on(self.client, 'Editor')['$h']
        selection = self.b.get_on(editor, 'Selection')['$h']
        self.b.invoke_on(selection, 'Clear')
        for widget in widgets:
            self.b.invoke_on(selection, 'Add', [{'$h': widget}])
        if not self.b.invoke_on(editor, 'Group'):
            raise AxureError('Axure refused to group the selected widgets')
        after = inventory(self, package)
        fresh = set(after) - set(before)
        if len(fresh) != 1 or after[next(iter(fresh))]['type'] != LAYER:
            raise AxureError('Native grouping did not produce one layer; inspect the test document')
        group_id = next(iter(fresh))
        if any(after[key]['parent'] != group_id for key in identities):
            raise AxureError('Native group membership did not match the requested widgets')
        self.b.set_on(after[group_id]['handle'], 'Name', name)
        return {"name": name, "members": names,
                "bounds": {"x": left, "y": top, "width": right - left, "height": bottom - top}}

    def group_add(self, package: int, name: str = "", handle: int | None = None,
                  names: list[str] | None = None) -> dict:
        """Move page-root widgets into a native layer without duplicating collection entries."""
        from .windows_copy import inventory, LAYER
        layer = self.resolve_widget(package, name, handle)
        layer_name = self.widget_info(layer).get("Name")
        before = inventory(self, package)
        target = self.b.identity(layer)['id']
        if target not in before or before[target]['type'] != LAYER:
            raise AxureError('The target must be a group on this page')
        requested = list(names or [])
        if len(set(requested)) != len(requested):
            raise AxureError('Group member names must be unique')
        widgets = []
        for item in requested:
            matches = [(key, record['handle']) for key, record in before.items()
                       if self.b.get_on(record['handle'], 'Name') == item]
            if len(matches) != 1:
                raise AxureError('Group source names must identify unique widgets')
            key, widget = matches[0]
            cursor = target
            while cursor is not None:
                if cursor == key:
                    raise AxureError('A group cannot contain itself or an ancestor')
                cursor = before[cursor]['parent']
            if before[key]['parent'] is not None:
                raise AxureError('Move the widget to the page root before adding it to another group')
            widgets.append((key, widget, item))
        added = []
        for key, widget, item in widgets:
            self.b.invoke_on(layer, "Add", [{"$h": widget}, 0])
            current = inventory(self, package)
            if set(current) != set(before) or current[key]['parent'] != target:
                raise AxureError('Group addition could not be verified; inspect the current document')
            added.append(item)
        return {"group": layer_name, "added": added}

    def group_remove(self, package: int, name: str = "", handle: int | None = None,
                     names: list[str] | None = None) -> dict:
        """Remove widgets from a group; they return to the page's global collection in place."""
        from .windows_copy import inventory, _context, _detach, LAYER
        layer = self.resolve_widget(package, name, handle)
        layer_name = self.widget_info(layer).get("Name")
        current = inventory(self, package)
        group_id = self.b.identity(layer)['id']
        if group_id not in current or current[group_id]['type'] != LAYER:
            raise AxureError('The target must be a group on this page')
        if current[group_id]['parent'] is not None:
            raise AxureError('Move the containing group to the page root before removing members')
        requested = list(names or [])
        if len(set(requested)) != len(requested):
            raise AxureError('Group member names must be unique')
        selected = []
        for item in requested:
            matches = [(key, record['handle']) for key, record in current.items()
                       if self.b.get_on(record['handle'], 'Name') == item and record['parent'] == group_id]
            if len(matches) != 1:
                raise AxureError('Each removed widget must be a direct member of the selected group')
            selected.append(matches[0])
        context = _context(self)
        removed = []
        for key, widget in selected:
            box = self._box(widget)
            current = _detach(self, package, key, current, context)
            self.set_rect(widget, box["x"], box["y"], box["w"], box["h"])
            removed.append(self.widget_info(widget).get("Name"))
        return {"group": layer_name, "removed": removed}

    def ungroup(self, package: int, name: str = "", handle: int | None = None) -> dict:
        """Dissolve a page-root group while retaining its existing member objects."""
        from .windows_copy import inventory, _context, _check_context, _detach, LAYER, signature
        layer = self.resolve_widget(package, name, handle)
        layer_name = self.widget_info(layer).get("Name")
        before = inventory(self, package)
        group_id = self.b.identity(layer)['id']
        if group_id not in before or before[group_id]['type'] != LAYER:
            raise AxureError('The target must be a group on this page')
        if before[group_id]['parent'] is not None:
            raise AxureError('Move the group to the page root before dissolving it')
        members = [key for key, record in before.items() if record['parent'] == group_id]
        snapshots = {key: (self._box(before[key]['handle']), signature(self, package, before[key]['handle']))
                     for key in members}
        context, current = _context(self), before
        editor = self.b.get_on(self.client, 'Editor')['$h']
        selection = self.b.get_on(editor, 'Selection')['$h']
        self.b.invoke_on(selection, 'Clear')
        restored = [self.b.get_on(before[key]['handle'], 'Name') for key in members]
        for key in members:
            current = _detach(self, package, key, current, context)
        _check_context(self, context)
        self.b.invoke_on(self.objects(package), 'Remove', [{'$h': layer}])
        after = inventory(self, package)
        if set(after) != set(before) - {group_id}:
            raise AxureError('Ungroup changed unexpected objects; inspect the document before saving')
        for key, record in after.items():
            expected_parent = None if key in members else before[key]['parent']
            if record['parent'] != expected_parent:
                raise AxureError('Ungroup changed unexpected membership; inspect the document before saving')
        for key, (box, content) in snapshots.items():
            if self._box(after[key]['handle']) != box or signature(self, package, after[key]['handle']) != content:
                raise AxureError('Ungroup changed member content or geometry; inspect before saving')
        return {"dissolved": layer_name, "members": restored}

    # ---------- masters ----------

    def _master_packages(self) -> list[dict]:
        """The document's masters (components) as {id, name, handle} straight from the sitemap model.

        Component nodes carry an mJsm package payload - the same classification page_tree uses
        (a dict payload that is not a folder is a component).
        """
        sm = self.b.get_on(self.b.invoke_on(self.client, self.win_symbols['sitemap_model'])["$h"], "Sitemap")["$h"]
        out = []

        def walk(node: int) -> None:
            try:
                children = self.b.get_on(node, "Children")
            except BridgeError:
                return
            for item in self.b.iter(children["$h"], limit=200) or []:
                handle = item.get("$h") if isinstance(item, dict) else None
                if not handle:
                    continue
                try:
                    payload = self.b.invoke_on(sm, "xNFB", [{"$h": handle}])
                except BridgeError:
                    continue
                if isinstance(payload, dict) and payload.get("$h"):
                    if not self.b.identity(payload["$h"]).get("type", "").endswith("kJsl"):
                        out.append({"id": self.b.get_on(payload["$h"], "PackageId"),
                                    "name": self.b.invoke_on(sm, "IIw8", [{"$h": handle}]),
                                    "handle": payload["$h"]})
                walk(handle)

        walk(self.b.get_on(sm, "Tree")["$h"])
        return out

    def masters(self) -> list[dict]:
        """List the document's masters (components) with their ids and names."""
        # Components have their own tree. The page sitemap can be empty
        # even when the Components panel contains reusable definitions.
        dto = self.b.invoke_on(self.service, "ListComponents", [self.document_id])
        root = self.b.get_on(dto['$h'], 'Components')
        result = []
        visited = set()

        def walk(collection, depth):
            if not collection:
                return
            if depth > 64:
                raise AxureError('Component folder hierarchy is too deep')
            handle = collection['$h']
            count = int(self.b.get_on(handle, 'Count'))
            if not 0 <= count <= 10000:
                raise AxureError('Invalid component collection size')
            entries = self.b.iter(handle, limit=count + 1) or []
            if len(entries) != count:
                raise AxureError('Component list readback is incomplete')
            for entry in entries:
                node = entry['$h']
                key = self.b.get_on(node, 'Id')
                if not key or key in visited:
                    raise AxureError('Missing or duplicate component tree identity')
                visited.add(key)
                kind = self.b.get_on(node, 'Type')
                if kind == 'component':
                    result.append({'id': key, 'name': self.b.get_on(node, 'Name')})
                elif kind != 'folder':
                    raise AxureError('Unexpected component tree node')
                walk(self.b.get_on(node, 'Children'), depth + 1)

        walk(root, 0)
        return result

    def place_master(self, package: int, master: str, name: str | None = None,
                     x: float = 40, y: float = 40, width: float | None = None,
                     height: float | None = None) -> dict:
        """Place a master instance (ReferenceDiagramObject) on the page via the editor pipeline.

        Implemented against the decompiled route but NOT yet verified end-to-end (there is no way
        to create a master programmatically yet) - not exposed as an MCP tool.
        """
        masters = self._master_packages()
        chosen = next((m for m in masters if m["id"] == master or m["name"] == master), None)
        if chosen is None:
            raise AxureError(f"no master {master!r}; available: {[m['name'] for m in masters]}")
        ref = self.b.ctor("Axure.DocumentModel.Objects.ReferenceDiagramObject",
                          [{"$h": package}, {"$h": chosen["handle"]}])["$h"]
        if width is None or height is None:
            try:
                size = self.b.get_on(chosen["handle"], "Size")
                width = width if width is not None else float(self.b.get_on(size["$h"], "X"))
                height = height if height is not None else float(self.b.get_on(size["$h"], "Y"))
            except (BridgeError, TypeError, KeyError):
                width = width if width is not None else 200.0
                height = height if height is not None else 150.0
        self.set_rect(ref, x, y, width, height)
        base = name or chosen["name"]
        candidate, suffix = base, 2
        while self.find_widget(package, candidate) is not None:
            candidate = f"{base}{suffix}"
            suffix += 1
        self.b.set_on(ref, "Name", candidate)
        live = self._insert_widget(package, ref, 0, 0)
        info = self.widget_info(live)
        info["master"] = chosen["name"]
        return info

    # ---------- page style ----------

    def page_style(self, package: int) -> dict:
        """Read the explicit page fill before consulting the derived canvas cache."""
        style = self.b.get_on(package, 'MyStyle')['$h']
        props = self.b.get_on(style, 'Props')['$h']
        count = int(self.b.get_on(props, 'Count'))
        if not 0 <= count <= 512:
            raise AxureError('Page style property count exceeds the readback limit')
        entries = self.b.iter(props, limit=count + 1) or []
        if len(entries) != count:
            raise AxureError('Page style property readback is incomplete')
        fill = None
        for entry in entries:
            if self.b.get_on(entry['$h'], 'Name') == 'FILL' and self.b.get_on(entry['$h'], 'Overridden'):
                fill = self.b.get_on(entry['$h'], 'Value')
                break
        if fill is None:
            fill = self.b.get_on(self.diagram(package), 'Fill')
        out: dict = {}
        if isinstance(fill, dict) and "$h" in fill:
            text = self.b.identity(fill["$h"]).get("str") or ""
            try:
                rgba = text.split(":", 1)[1].split("--")
                rgb = [int(part, 16) for part in rgba[0].split(",")]
                out["fill"] = "#{:02X}{:02X}{:02X}".format(*rgb[:3])
                if len(rgba) > 1:
                    out["opacity"] = int(rgba[1], 16) / 255.0
            except (IndexError, ValueError):
                pass
        return out

    def set_page_style(self, package: int, fill=None) -> dict:
        """Write page-level style properties. fill: '#RRGGBB' / '#AARRGGBB' background colour.

        The write goes through the page style bag (package.MyStyle, WtTU.YtTy) - the same property
        pipeline the Page Styles panel uses. Like every style write, pass a freshly built fill.
        """
        applied: dict = {}
        if fill is not None:
            kstyle = self.b.get_on(package, "MyStyle")["$h"]
            self.b.invoke_on(kstyle, "YtTy", ["FILL", {"$h": self._fill(fill)}, True])
            applied["fill"] = fill
        return applied

    # ---------- history ----------

    def _command(self, name: str) -> int:
        commands = self.b.invoke_on(self.client, "KIX4")
        return self.b.get_on(commands["$h"], name)["$h"]

    def undo(self) -> bool:
        self.b.invoke_on(self._command("Undo"), "RHhc")
        return True

    def redo(self) -> bool:
        self.b.invoke_on(self._command("Redo"), "RHhc")
        return True

    # ---------- content: list items, images ----------

    def set_list_items(self, package: int, name: str = "", handle: int | None = None,
                       items: list[str] | None = None, selected: int | None = None) -> dict:
        """Replace the options of a droplist / listbox.

        The model keeps them as List<otfF.Wtfr>. `Options` is a get/set pair (set_Options exists on
        ListObject), so the cleanest route is to build a fresh list and assign it - mutating the
        existing list in place also works but leaves stale state when the widget was never opened.
        """
        widget = self.resolve_widget(package, name, handle)
        items = list(items or [])
        list_type = ("System.Collections.Generic.List`1[[otfF.Wtfr, AxureRP11, "
                     "Version=11.0.0.4150, Culture=neutral, PublicKeyToken=null]]")
        fresh = self.b.ctor(list_type, [])["$h"]
        for index, label in enumerate(items):
            item = self.b.ctor("otfF.Wtfr", [{"$h": package}, str(label), index == selected])
            self.b.invoke_on(fresh, "Add", [{"$h": item["$h"]}])
        self.b.call("set", handle=widget, name="Options", value={"$h": fresh})

        stored = self.b.call("get", handle=widget, name="Options", ui=False)
        labels = []
        for entry in self.b.iter(stored["$h"], limit=500) or []:
            try:
                labels.append(self.b.invoke_on(entry["$h"], "ltft"))
            except BridgeError:
                labels.append(None)
        return {"widget": self.widget_info(widget).get("Name"), "items": labels,
                "selected": selected}

    def set_image(self, package: int, name: str = "", handle: int | None = None,
                  image_bytes: bytes | None = None, filename: str = "image.png") -> dict:
        """Replace an image in place, with exact readback and restoration on mismatch."""
        if not image_bytes:
            raise AxureError("set_image needs image bytes")
        widget = self.resolve_widget(package, name, handle)
        if self.b.identity(widget)['type'] != WIDGET_TYPES['image']:
            raise AxureError('set_image requires an image widget')
        from .windows_copy import _context, _check_context
        context = _context(self)
        previous = self.b.get_on(widget, 'Image')
        previous_bytes = self.image_bytes(widget)
        encoded = base64.b64encode(image_bytes).decode("ascii")
        stream = self.b.ctor("System.IO.MemoryStream", [encoded])
        # The third argument is a shared cache key, not an image-format string.
        image = self.b.ctor(self.win_symbols['image_type'], [stream, filename, None, False])
        try:
            _check_context(self, context)
            self.b.set_on(widget, 'Image', image)
            _check_context(self, context)
            if self.image_bytes(widget) != image_bytes:
                raise AxureError('Axure did not retain the supplied image bytes')
        except Exception as exc:
            try:
                _check_context(self, context)
                self.b.set_on(widget, 'Image', previous)
                if self.image_bytes(widget) != previous_bytes:
                    raise AxureError('Previous image content did not match after restoration')
            except Exception as rollback_error:
                raise AxureError(f'{exc}; image rollback could not be verified: {rollback_error}') from exc
            raise AxureError(f'{exc}; previous image restored') from exc
        return {"widget": self.widget_info(widget).get("Name"), "bytes": len(image_bytes),
                "sha256": hashlib.sha256(image_bytes).hexdigest()}

    def image_bytes(self, widget: int) -> bytes:
        image = self.b.get_on(widget, 'Image')
        return self._image_asset_bytes(image)

    def _image_asset_bytes(self, image) -> bytes:
        if not isinstance(image, dict) or '$h' not in image:
            return b''
        try:
            length = self.b.get_on(image['$h'], 'Length')
        except BridgeError as exc:
            if 'NullReferenceException' in str(exc):
                return b''
            raise
        if not length:
            return b''
        stream = self.b.invoke_on(image['$h'], self.win_symbols['image_stream'])
        if not isinstance(stream, dict) or '$h' not in stream:
            raise AxureError('The image reports content but has no readable stream')
        data = base64.b64decode(self.b.invoke_on(stream['$h'], 'ToArray'), validate=True)
        if len(data) != length:
            raise AxureError('The image stream length differs from its metadata')
        return data

    def widget_image(self, package: int, name: str = "", handle: int | None = None,
                     include_data: bool = False) -> dict:
        """Read the image embedded in an ImageBox.

        Returns the stored byte count and SHA-256 so callers can verify what set_image retained;
        include_data adds the raw bytes as base64. The image stream is read through QtaH.dtap()
        (a MemoryStream for embedded assets), so no re-render is involved.
        """
        widget = self.resolve_widget(package, name, handle)
        image = self.b.get_on(widget, "Image")
        if not isinstance(image, dict) or "$h" not in image:
            raise AxureError(f"{self.widget_info(widget).get('Name') or 'widget'} carries no "
                             "embedded image; it is not an image widget")
        data = self.image_bytes(widget)
        out = {"widget": self.widget_info(widget).get("Name"), "bytes": len(data),
               "sha256": hashlib.sha256(data).hexdigest() if data else None}
        if include_data:
            out["base64"] = base64.b64encode(data).decode("ascii")
        return out

    # ---------- copy ----------

    def widget_content(self, widget: int) -> dict | None:
        """Read bounded, complete content for complex Windows copy verification."""
        kind = self.b.identity(widget)['type']
        if kind == WIDGET_TYPES['dynamicpanel']:
            from .windows_content import panel_content
            return panel_content(self, widget)
        if kind == WIDGET_TYPES['image']:
            data = self.image_bytes(widget)
            return {'kind': 'image', 'bytes': len(data),
                    'sha256': hashlib.sha256(data).hexdigest() if data else None}
        if kind in {WIDGET_TYPES['droplist'], WIDGET_TYPES['listbox']}:
            options = self.b.get_on(widget, 'Options')['$h']
            count = int(self.b.get_on(options, 'Count'))
            if not 0 <= count <= 2000:
                raise AxureError('List content exceeds the checked copy limit')
            entries = self.b.iter(options, limit=count + 1) or []
            if len(entries) != count:
                raise AxureError('List content readback is incomplete')
            return {'kind': 'list',
                    'items': [self.b.invoke_on(e['$h'], self.win_symbols['list_label']) for e in entries],
                    'selected': [i for i, e in enumerate(entries) if self.b.get_on(e['$h'], 'Selected')]}
        if kind == WIDGET_TYPES['table']:
            rows, columns = (int(self.b.get_on(widget, prop)) for prop in ('Rows', 'Columns'))
            if rows < 1 or columns < 1 or rows * columns > 10000:
                raise AxureError('Table content exceeds the checked copy limit')
            cells = self.b.iter(self.b.get_on(widget, 'AllTableCells')['$h'], limit=rows * columns + 1) or []
            if len(cells) != rows * columns:
                raise AxureError('Table content readback is incomplete')
            values = [{'text': self.b.get_on(cell['$h'], 'Text'),
                       'width': self.b.get_on(cell['$h'], 'Width'),
                       'height': self.b.get_on(cell['$h'], 'Height'),
                       'style': self._style_summary(self._style_handle(cell['$h']))} for cell in cells]
            heights = self.b.iter(self.b.get_on(widget, 'RowHeights')['$h'], limit=rows + 1) or []
            widths = self.b.iter(self.b.get_on(widget, 'ColumnWidths')['$h'], limit=columns + 1) or []
            if len(heights) != rows or len(widths) != columns:
                raise AxureError('Table dimensions readback is incomplete')
            return {'kind': 'table', 'rows': rows, 'columns': columns,
                    'cells': values, 'row_heights': heights, 'column_widths': widths}
        return None

    def copy_widget(self, package: int, name: str = "", handle: int | None = None,
                    x: float | None = None, y: float | None = None,
                    new_name: str | None = None) -> dict:
        """Duplicate one widget through Axure's own clipboard pipeline (EFqs.djol -> Paste).

        The copy is a deep copy: text, style, geometry and interactions all carry over. It is
        placed with its top-left corner at (x, y), by default 24px right and below the source,
        and it goes through the editor pipeline, so Ctrl+Z / axure_undo removes it. The copy is
        renamed to new_name, or "<source>_copy" plus a numeric suffix when that name is taken.
        """
        from .windows_copy import copy_widget
        return copy_widget(self, package, name=name, handle=handle,
                           x=x, y=y, new_name=new_name)

    # ---------- align / distribute ----------

    def align(self, package: int, names: list[str], mode: str = "left",
              reference: str = "selection") -> list[dict]:
        """Align widgets. mode: left|hcenter|right|top|vcenter|bottom.

        reference="selection" aligns to the artboard (page) edge, "bounds" to the group's bounding box.
        """
        mode = mode.lower()
        widgets = [self.resolve_widget(package, n) for n in names]
        if not widgets:
            raise AxureError("align needs at least one widget")
        boxes = [self._box(w) for w in widgets]

        if reference == "bounds":
            left = min(b["x"] for b in boxes)
            top = min(b["y"] for b in boxes)
            right = max(b["x"] + b["w"] for b in boxes)
            bottom = max(b["y"] + b["h"] for b in boxes)
        else:
            left = top = 0.0
            right = float(self.page_width(package))
            bottom = float(self.page_height(package))

        out = []
        for widget, box in zip(widgets, boxes):
            x, y = box["x"], box["y"]
            if mode == "left":
                x = left
            elif mode == "right":
                x = right - box["w"]
            elif mode == "hcenter":
                x = (left + right) / 2 - box["w"] / 2
            elif mode == "top":
                y = top
            elif mode == "bottom":
                y = bottom - box["h"]
            elif mode == "vcenter":
                y = (top + bottom) / 2 - box["h"] / 2
            else:
                raise AxureError(f"unknown align mode {mode!r}")
            self.set_rect(widget, x, y, box["w"], box["h"])
            out.append({"name": self.widget_info(widget).get("Name"), "x": x, "y": y})
        return out

    def distribute(self, package: int, names: list[str], axis: str = "horizontal",
                   gap: float | None = None) -> list[dict]:
        """Distribute widgets evenly along an axis (equal gaps), keeping their order."""
        widgets = [self.resolve_widget(package, n) for n in names]
        if len(widgets) < 2:
            raise AxureError("distribute needs at least two widgets")
        horizontally = axis.lower().startswith("h")
        boxes = [(w, self._box(w)) for w in widgets]
        boxes.sort(key=lambda item: (item[1]["x"] if horizontally else item[1]["y"]))

        first, last = boxes[0][1], boxes[-1][1]
        if horizontally:
            span = (last["x"] + last["w"]) - first["x"]
            used = sum(box["w"] for _, box in boxes)
        else:
            span = (last["y"] + last["h"]) - first["y"]
            used = sum(box["h"] for _, box in boxes)
        step = gap if gap is not None else max(0.0, (span - used) / (len(boxes) - 1))

        cursor = first["x"] if horizontally else first["y"]
        out = []
        for widget, box in boxes:
            x = cursor if horizontally else box["x"]
            y = box["y"] if horizontally else cursor
            self.set_rect(widget, x, y, box["w"], box["h"])
            out.append({"name": self.widget_info(widget).get("Name"), "x": x, "y": y})
            cursor += (box["w"] if horizontally else box["h"]) + step
        return out

    def _box(self, widget: int) -> dict:
        return {
            "x": float(self.b.get_on(widget, "X") or 0),
            "y": float(self.b.get_on(widget, "Y") or 0),
            "w": float(self.b.get_on(widget, "Width") or 0),
            "h": float(self.b.get_on(widget, "Height") or 0),
        }

    def page_width(self, package: int) -> float:
        return self._page_size(package)[0]

    def page_height(self, package: int) -> float:
        return self._page_size(package)[1]

    def _page_size(self, package: int) -> tuple[float, float]:
        diagram = self.b.get_on(package, "Diagram")
        bounds = self.b.invoke_on(diagram["$h"], "Bounds", [True])
        dump = self.b.dump(bounds["$h"], depth=2, limit=6) or {}
        width = float(dump.get("Width") or 0)
        height = float(dump.get("Height") or 0)
        if width <= 0 or height <= 0:
            width, height = 800.0, 600.0
        return width, height

    # ---------- z-order ----------

    def z_order(self, package: int, names: list[str], action: str = "front") -> list[str]:
        """Use native layer commands without removing or reinserting widget contents."""
        from .windows_copy import inventory, _context, _check_context, _originals_unchanged
        commands = {'front':'BringToFront', 'back':'SendToBack', 'forward':'BringForward', 'backward':'SendBackward'}
        if action.lower() not in commands or not names or len(set(names)) != len(names):
            raise AxureError('z_order needs unique widget names and a valid layer action')
        expected = _context(self)
        before = inventory(self, package)
        chosen = []
        for name in names:
            matches = [key for key, record in before.items() if self.b.get_on(record['handle'], 'Name') == name]
            if len(matches) != 1:
                raise AxureError('Layer source names must identify unique widgets')
            chosen.append(matches[0])
        if len({before[key]['parent'] for key in chosen}) != 1:
            raise AxureError('Layer operations require widgets with the same parent')
        _check_context(self, expected)
        self._native_selection([before[key]['handle'] for key in chosen])
        _check_context(self, expected)
        self.b.invoke_on(self._command(commands[action.lower()]), 'RHhc')
        _check_context(self, expected)
        after = inventory(self, package)
        if set(before) != set(after) or not _originals_unchanged(before, after):
            raise AxureError('Native layer operation changed object identity or membership; inspect the page')
        return names

    def _native_selection(self, handles: list[int]) -> None:
        editor = self.b.get_on(self.client, 'Editor')['$h']
        selection = self.b.get_on(editor, 'Selection')['$h']
        self.b.invoke_on(selection, 'Clear')
        for handle in handles:
            self.b.invoke_on(selection, 'Add', [{'$h': handle}])

    def _position(self, objects: int, widget: int) -> int:
        """Index of a widget inside the DiagramObjects collection."""
        identity = self.b.identity(widget)['id']
        for index, item in enumerate(self.b.iter(objects, limit=4000) or []):
            if isinstance(item, dict) and '$h' in item and self.b.identity(item['$h'])['id'] == identity:
                return index
        return -1

    def resolve_widget(self, package: int, name: str = "", handle: int | None = None) -> int:
        if handle:
            return handle
        found = self.find_widget(package, name)
        if found is None:
            raise AxureError(f"no widget named {name!r} on this page")
        return found

    def update_widget(self, package: int, name: str = "", handle: int | None = None,
                      text: str | None = None, x: float | None = None, y: float | None = None,
                      width: float | None = None, height: float | None = None,
                      visible: bool | None = None, new_name: str | None = None) -> dict:
        widget = self.resolve_widget(package, name, handle)
        if None not in (x, y, width, height):
            self.set_rect(widget, x, y, width, height)
        else:
            current = {k: self.b.get_on(widget, k) for k in ("X", "Y", "Width", "Height")}
            self.set_rect(widget,
                          x if x is not None else current["X"],
                          y if y is not None else current["Y"],
                          width if width is not None else current["Width"],
                          height if height is not None else current["Height"])
        if text is not None:
            self.b.set_on(widget, "Text", str(text))
        if visible is not None:
            # Visible/ForceVisible can be temporary editor state. The writable
            # style proxy owns the persisted initial prototype visibility.
            self.b.set_on(self._style_handle(widget), "Visible", bool(visible))
            self.b.set_on(widget, "Visible", bool(visible))
        if new_name:
            self.b.set_on(widget, "Name", new_name)
        return self.widget_info(widget)

    def delete_widget(self, package: int, name: str = "", handle: int | None = None) -> bool:
        from .windows_copy import inventory, _context, _check_context, _subtree, _originals_unchanged
        expected = _context(self)
        widget = self.resolve_widget(package, name, handle)
        before = inventory(self, package)
        key = self.b.identity(widget)['id']
        if key not in before:
            raise AxureError('Delete requires a page widget or group member')
        if handle is None and name and sum(self.b.get_on(r['handle'], 'Name') == name for r in before.values()) != 1:
            raise AxureError('Ambiguous deletion name; provide widget_id')
        removed = set(_subtree(before, key))
        _check_context(self, expected)
        self._native_selection([widget])
        _check_context(self, expected)
        self.b.invoke_on(self._command('Delete'), 'RHhc')
        _check_context(self, expected)
        after = inventory(self, package)
        remaining = {k:r for k,r in before.items() if k not in removed}
        if set(after) != set(remaining) or not _originals_unchanged(remaining, after):
            raise AxureError('Native deletion did not remove exactly the requested subtree; inspect the page')
        return True

    def clear_widgets(self, package: int) -> int:
        removed = 0
        for item in self.widgets(package):
            if self.b.invoke_on(self.objects(package), "Remove", [{"$h": item["handle"]}]):
                removed += 1
        return removed

    # ---------- render / persist ----------

    def render_page(self, page_id: str, max_dimension: int = 1600) -> bytes:
        payload = self.b.invoke_on(self.service, "GetScreenshot",
                                   [self.document_id, page_id, None, None, int(max_dimension)])
        data = self.b.get_on(payload["$h"], "Data")
        if isinstance(data, str):
            return base64.b64decode(data)
        raw = self.b.iter(data["$h"], limit=8_000_000) or []
        return bytes(raw)

    def commit(self, package: int) -> None:
        """Re-serialize the live package into the .rp container.

        Two steps are needed to make an edit survive a reload: the window's live package has to be
        written back into the document's container store (that is what `stOK` + `gt2C.Save` do,
        gzip-compressed), and only then does Document.Save() rewrite the file.
        """
        b = self.b
        settings = b.invoke_on(self.document, self.win_symbols['document_settings'])
        store = b.invoke_on(self.document, self.win_symbols['document_store'])

        ctx = b.ctor(self.win_symbols['context_type'], [{"$h": package}, {"$h": settings["$h"]}])
        b.invoke_on(ctx["$h"], self.win_symbols['context_subpackages'], ["SaveAllInternally"])
        b.invoke_on(ctx["$h"], self.win_symbols['context_prepare'])

        raw = b.invoke_on(store["$h"], "Create", [{"$h": package}])
        gz = b.ctor("System.IO.Compression.GZipStream", [{"$h": raw["$h"]}, "Compress"])
        try:
            b.invoke(self.win_symbols['serializer_type'], self.win_symbols['serialize'], [{"$h": ctx["$h"]}, {"$h": gz["$h"]}])
        finally:
            for handle in (gz["$h"], raw["$h"]):
                try:
                    b.invoke_on(handle, "Dispose")
                except BridgeError:
                    pass

    def save(self, package: int | None = None, all_pages: bool = False) -> None:
        """Re-serialise pending edits and write the .rp.

        Commit the edited package before switching pages. Other open pages may
        contain uncommitted changes. Committing every page can damage the document.
        """
        if all_pages:
            raise AxureError("save each edited page separately before switching pages")
        package = package if package is not None else self.active_package()
        if package is None:
            raise AxureError("no page is open in Axure; open one first")
        self.commit(package)
        self.b.invoke_on(self.document, "Save")
        self.flush_paint()

    def flush_paint(self, force: bool = False) -> None:
        """Ask Axure to repaint its canvas.

        The bridge suppresses painting while a mutation runs (otherwise Axure's OnPaint enumerates the
        list we are changing and pops a "Report Error" dialog), so a batch of edits leaves the window
        looking stale until something asks for a repaint. Rate limited: painting is expensive and a
        full repaint per tool call made builds ~6x slower.
        """
        now = time.time()
        if not force and now - getattr(self, "_last_flush", 0.0) < 0.4:
            return
        self._last_flush = now
        try:
            self.b.call("flush_paint")
        except BridgeError:
            pass

    def save_as(self, path: str) -> dict:
        """Write the document out to another .rp path.

        Axure's own FileSaveAs / FileExport commands take no arguments and open modal dialogs, and a
        modal dialog blocks the UI thread the bridge marshals onto (that is what makes Redo hang).
        So this saves in place first and then copies the file - the copy is a valid standalone .rp.
        """
        self.save()
        source = self.file_name()
        if not source or not os.path.exists(source):
            raise AxureError("the document is not backed by a file yet")
        shutil.copy2(source, path)
        return {"source": source, "target": path, "bytes": os.path.getsize(path)}

    def export_image(self, page_id: str | None = None, max_dimension: int = 1400) -> bytes:
        return self.render_page(page_id, max_dimension)

    def close(self) -> None:
        self.b.close()









