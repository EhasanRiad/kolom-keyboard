"""v2.2.0: CLIP image search (preprocess, catalog, index, bridge)."""

import base64
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import clip_search
import status_bridge


def png_bytes(color=(200, 30, 30), size=(300, 200)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class PreprocessTests(unittest.TestCase):
    def test_shape_and_normalization(self):
        import numpy as np
        arr = clip_search.preprocess_bytes(png_bytes())
        self.assertEqual(arr.shape, (1, 3, 224, 224))
        self.assertEqual(arr.dtype, np.float32)
        # solid red: R channel = (200/255-mean)/std everywhere
        expected = (200 / 255 - clip_search.MEAN[0]) / clip_search.STD[0]
        self.assertAlmostEqual(float(arr[0, 0, 0, 0]), expected, places=4)

    def test_tall_image_center_crop(self):
        arr = clip_search.preprocess_bytes(
            png_bytes(size=(100, 900)))
        self.assertEqual(arr.shape, (1, 3, 224, 224))


class CatalogTests(unittest.TestCase):
    def test_fetch_all_pages_dedupes(self):
        pages = {
            1: {"data": [{"slug": "a"}, {"slug": "b"}],
                "meta": {"last_page": 2}},
            2: {"data": [{"slug": "b"}, {"slug": "c"}],
                "meta": {"last_page": 2}},
        }
        got = clip_search.fetch_catalog(
            get_json=lambda url: pages[int(url.rsplit("=", 1)[1])])
        self.assertEqual([p["slug"] for p in got], ["a", "b", "c"])

    def test_image_jobs_featured_hover_dedupe(self):
        products = [
            {"slug": "a", "name": "A", "featured_image": "u1",
             "hover_image": "u2", "variants": {"sale_price": 100}},
            {"slug": "b", "name": "B", "featured_image": "u1",
             "hover_image": None, "variants": {"sale_price": 200}},
        ]
        jobs = clip_search.catalog_image_jobs(products)
        self.assertEqual([(j[0], j[3]) for j in jobs],
                         [("a", "u1"), ("a", "u2")])


class IndexTests(unittest.TestCase):
    def test_search_max_per_product_and_persist(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as base:
            index = clip_search.ClipIndex(base=base)
            entries = [
                {"slug": "a", "name": "A", "price": 100, "image": "u1"},
                {"slug": "a", "name": "A", "price": 100, "image": "u2"},
                {"slug": "b", "name": "B", "price": 200, "image": "u3"},
            ]
            vecs = clip_search.normalize_rows(np.array(
                [[1, 0], [0.6, 0.8], [0, 1]], dtype=np.float32))
            index.add(entries, vecs)
            index.featured_complete = True
            index.save()
            loaded = clip_search.ClipIndex(base=base)
            self.assertTrue(loaded.load())
            self.assertEqual(loaded.stats()["products"], 2)
            top = loaded.search(np.array([1, 0], dtype=np.float32))
            self.assertEqual(top[0]["slug"], "a")
            self.assertEqual(top[0]["score"], 1.0)
            self.assertEqual(top[0]["image"], "u1")


class FakeService:
    def accept_catalog(self, products):
        self.catalog = products
        return len(products)

    def status(self):
        return {"ok": True, "state": "ready",
                "index": {"products": 1191, "images": 3000,
                          "ready": True}}

    def search(self, image):
        assert image == b"fake-image"
        return {"ok": True,
                "results": [{"name": "Jordan", "slug": "j",
                             "price": 3750, "image": "u",
                             "score": 0.9867}],
                "index": {"products": 1191, "images": 3000,
                          "ready": True}}


class BridgeClipTests(unittest.TestCase):
    def setUp(self):
        self.server = status_bridge.StatusBridgeServer(
            port=0, clip_service=FakeService())
        self.assertTrue(self.server.start())
        self.port = self.server._server.server_address[1]

    def tearDown(self):
        self.server.stop()

    def test_clip_status_and_search(self):
        with urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/clip-status",
                timeout=5) as r:
            body = json.loads(r.read())
        self.assertTrue(body["index"]["ready"])
        payload = json.dumps({"image_base64": base64.b64encode(
            b"fake-image").decode()}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/clip-search", data=payload,
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            body = json.loads(r.read())
        self.assertTrue(body["ok"])
        self.assertEqual(body["results"][0]["score"], 0.9867)

    def test_clip_catalog_accepted(self):
        payload = json.dumps({"products": [
            {"slug": "a", "name": "A", "price": 100,
             "featured_image": "u1", "hover_image": "u2"}]}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/clip-catalog",
            data=payload, headers={"Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            body = json.loads(r.read())
        self.assertEqual(body, {"ok": True, "count": 1})
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/clip-catalog",
            data=b'{"products": "nope"}', method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected 400")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)

    def test_bad_payload_and_other_post_rejected(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/clip-search",
            data=b'{"image_base64": "!!!"}', method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected 400")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/latest-phone",
            data=b"{}", method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected 405")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 405)


class ServiceNotReadyTests(unittest.TestCase):
    def test_search_before_index_graceful(self):
        with tempfile.TemporaryDirectory() as base:
            service = clip_search.ClipSearchService(
                base=base,
                fetch_catalog_fn=lambda: (_ for _ in ()).throw(
                    RuntimeError("offline")))
            service._loaded = True          # skip disk load
            service.ensure_background_build = lambda: None
            out = service.search(png_bytes())
            self.assertFalse(out["ok"])
            self.assertIn("reason", out)


class AcceptCatalogTests(unittest.TestCase):
    def test_builds_index_from_supplied_catalog_no_fetch(self):
        import time as _time
        import numpy as np

        class FakeModel:
            download_percent = 100

            def ready(self):
                return True

            def ensure(self):
                return None

            def embed_bytes_list(self, blobs):
                return clip_search.normalize_rows(np.ones(
                    (len(blobs), 4), dtype=np.float32))

        def boom():
            raise AssertionError("python catalog fetch must not run")

        with tempfile.TemporaryDirectory() as base:
            service = clip_search.ClipSearchService(
                base=base, model=FakeModel(),
                fetch_catalog_fn=boom,
                download_image_fn=lambda url: png_bytes(),
                gallery_fn=lambda slug: (_ for _ in ()).throw(
                    AssertionError("gallery fetch must not run")))
            service._loaded = True
            self.assertTrue(service.status()["needs_catalog"])
            count = service.accept_catalog([
                {"slug": "a", "name": "A", "price": 100,
                 "featured_image": "u1", "hover_image": "u2"},
                {"slug": "a", "name": "dup"},
                {"name": "no slug"}, "junk"])
            self.assertEqual(count, 1)
            for _ in range(100):
                if service.state == "ready":
                    break
                _time.sleep(0.05)
            self.assertEqual(service.state, "ready")
            stats = service.index.stats()
            self.assertEqual((stats["products"], stats["images"]),
                             (1, 2))
            self.assertFalse(service.status()["needs_catalog"])
            out = service.search(png_bytes())
            self.assertTrue(out["ok"])
            self.assertEqual(out["results"][0]["price"], 100)


if __name__ == "__main__":
    unittest.main()
