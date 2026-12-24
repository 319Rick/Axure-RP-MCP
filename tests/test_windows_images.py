import base64
import hashlib
import unittest

from axure_mcp.client import BridgeError
from axure_mcp.ops import Axure, AxureError, WIDGET_TYPES


class ImageBridge:
    def __init__(self):
        self.images = {100: b''}
        self.streams = {}
        self.current = 100
        self.next_handle = 200
        self.shared = {}
        self.writes = []
        self.kind = WIDGET_TYPES['image']
        self.corrupt_next = False
        self.truncated = False

    def ping(self): return {'pid': 123, 'entry': 'AxureRP11', 'appVersion': '11.0.0.4150'}
    def identity(self, handle): return {'type': self.kind}
    def ctor(self, name, args):
        self.next_handle += 1
        key = self.next_handle
        if name == 'System.IO.MemoryStream':
            self.streams[key] = base64.b64decode(args[0])
        else:
            raw, cache_key = self.streams[args[0]['$h']], args[2]
            if cache_key is not None:
                raw = self.shared.setdefault(cache_key, raw)
            self.images[key] = raw
        return {'$h': key}
    def get_on(self, handle, name):
        if name == 'Image': return {'$h': self.current}
        if name == 'Length':
            if not self.images[handle]: raise BridgeError('NullReferenceException: no backing stream')
            return len(self.images[handle])
        raise AssertionError((handle, name))
    def invoke_on(self, handle, method, args=None):
        if method == 'dtap': return {'$h': handle}
        if method == 'ToArray':
            data = self.images[handle]
            return base64.b64encode(data[:-1] if self.truncated else data).decode()
        raise AssertionError((handle, method))
    def set_on(self, handle, name, value):
        assert handle == 10 and name == 'Image'
        self.current = value['$h']
        self.writes.append(self.current)
        if self.corrupt_next:
            self.images[self.current] = b'X' * len(self.images[self.current])
            self.corrupt_next = False


class WindowsImageTests(unittest.TestCase):
    def app(self):
        bridge = ImageBridge()
        app = Axure(bridge=bridge)
        app.resolve_widget = lambda *args, **kwargs: 10
        app.file_name = lambda: 'owned-test.rp'
        app.widget_info = lambda handle: {'Name': 'image'}
        return app, bridge

    def test_same_length_replacement_retains_new_bytes_without_recreating_widget(self):
        app, bridge = self.app()
        app.set_image(1, image_bytes=b'first-image')
        result = app.set_image(1, image_bytes=b'other-image')
        self.assertEqual(app.image_bytes(10), b'other-image')
        self.assertEqual(result['sha256'], hashlib.sha256(b'other-image').hexdigest())
        self.assertEqual(len(bridge.writes), 2)

    def test_different_widgets_do_not_alias_one_shared_format_key(self):
        app, bridge = self.app()
        app.set_image(1, image_bytes=b'first-image')
        original_handle = bridge.current
        bridge.current = 100
        app.set_image(1, image_bytes=b'other-image')
        self.assertEqual(bridge.images[original_handle], b'first-image')
        self.assertEqual(app.image_bytes(10), b'other-image')

    def test_mismatch_restores_previous_image_even_when_length_is_identical(self):
        app, bridge = self.app()
        app.set_image(1, image_bytes=b'first-image')
        original_handle = bridge.current
        bridge.corrupt_next = True
        with self.assertRaisesRegex(AxureError, 'previous image restored'):
            app.set_image(1, image_bytes=b'other-image')
        self.assertEqual(bridge.current, original_handle)
        self.assertEqual(app.image_bytes(10), b'first-image')

    def test_empty_image_has_no_bytes(self):
        app, bridge = self.app()
        self.assertEqual(app.image_bytes(10), b'')
        self.assertEqual(app.widget_image(1)['bytes'], 0)

    def test_wrong_widget_type_is_rejected_before_constructing_an_asset(self):
        app, bridge = self.app()
        bridge.kind = WIDGET_TYPES['button']
        with self.assertRaisesRegex(AxureError, 'image widget'):
            app.set_image(1, image_bytes=b'image')
        self.assertEqual(bridge.streams, {})
        self.assertEqual(bridge.writes, [])

    def test_truncated_stream_is_not_reported_as_valid_image_content(self):
        app, bridge = self.app()
        app.set_image(1, image_bytes=b'first-image')
        bridge.truncated = True
        with self.assertRaisesRegex(AxureError, 'stream length'):
            app.image_bytes(10)


if __name__ == '__main__': unittest.main()
