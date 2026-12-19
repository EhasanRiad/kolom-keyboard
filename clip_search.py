"""CLIP ছবি সার্চ (v2.2.0) — পুরো Believers ক্যাটালগের ছবি মেলানো।

কাস্টমারের আসল ছবি (হাতে ধরা জুতা ইত্যাদি) হ্যাশ ম্যাচিংয়ে ধরা
পড়ে না; CLIP মডেল ছবির অর্থ বোঝে। iDesk পেজের CSP-র কারণে
মডেল ব্রাউজারে চলতে পারে না, তাই কলম অ্যাপের ভিতরে চলে:
Tampermonkey স্ক্রিপ্ট bridge (127.0.0.1:17321/clip-search) দিয়ে
ছবি পাঠায়, এখান থেকে সেরা ৮টা প্রোডাক্ট ফেরত যায়।

- মডেল: Xenova/clip-vit-base-patch32 quantized ONNX (~৯০MB),
  প্রথম ব্যবহারে %APPDATA%/KolomKeyboard/models/-এ নামে, ক্যাশ থাকে।
- ইনডেক্স: ওয়েবসাইটের সব প্রোডাক্টের (category প্যারামিটার API
  উপেক্ষা করে, প্যারামিটার ছাড়াই পুরো ক্যাটালগ আসে) featured+hover
  ছবি; তারপর পেছনে gallery ছবি ধীরে ধীরে যোগ হয়। ডিস্কে
  npz+json, শুধু নতুন/বদলানো ছবি আবার embed হয়, দিনে একবার
  রিফ্রেশ চেক। সব কাজ ব্যাকগ্রাউন্ড থ্রেডে — কীবোর্ড আটকায় না।
- onnxruntime/Pillow/numpy না থাকলে বা নেটওয়ার্ক ব্যর্থ হলে
  status-এ কারণ থাকে, অ্যাপের বাকি সব আগের মতোই চলে।
"""

import io
import json
import os
import threading
import time
import urllib.parse
import urllib.request

import netutil
import voice

MODEL_URL = ("https://huggingface.co/Xenova/clip-vit-base-patch32/"
             "resolve/main/onnx/vision_model_quantized.onnx")
MODEL_NAME = "clip-vit-base-patch32"
MODEL_FILE = "vision_model_quantized.onnx"
CATALOG_API = ("https://api.believers.com.bd/api/v1/front-end/"
               "products-by-category")
DETAIL_API = "https://believers.com.bd/api/front-end/product-details/"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")
REFRESH_AFTER = 86400          # দিনে একবার ক্যাটালগ রিফ্রেশ চেক
BATCH = 8
MEAN = (0.48145466, 0.4578275, 0.40821073)
STD = (0.26862954, 0.26130258, 0.27577711)


class ClipError(Exception):
    """User-facing (Bengali) CLIP failure."""


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def model_path(base=None):
    return os.path.join(voice.models_root(base), MODEL_NAME, MODEL_FILE)


def index_dir(base=None):
    return os.path.join(base or voice.app_data_dir(), "clip-index")


def _index_paths(base=None):
    folder = index_dir(base)
    return (os.path.join(folder, "vectors.npz"),
            os.path.join(folder, "index.json"))


# ---------------------------------------------------------------------------
# Preprocess (CLIP processor-এর হুবহু: resize 224 -> center crop ->
# rescale -> normalize, NCHW float32)
# ---------------------------------------------------------------------------

def preprocess(image):
    """PIL image -> (1,3,224,224) float32 numpy array."""
    import numpy as np
    from PIL import Image
    img = image.convert("RGB")
    w, h = img.size
    scale = 224 / min(w, h)
    img = img.resize((max(224, round(w * scale)),
                      max(224, round(h * scale))), Image.BICUBIC)
    w, h = img.size
    left, top = (w - 224) // 2, (h - 224) // 2
    img = img.crop((left, top, left + 224, top + 224))
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = (arr - np.array(MEAN, dtype=np.float32)) / \
        np.array(STD, dtype=np.float32)
    return np.ascontiguousarray(arr.transpose(2, 0, 1)[None])


def preprocess_bytes(data):
    from PIL import Image
    return preprocess(Image.open(io.BytesIO(data)))


def normalize_rows(vecs):
    import numpy as np
    vecs = np.asarray(vecs, dtype=np.float32)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return vecs / norms


# ---------------------------------------------------------------------------
# Model download + session
# ---------------------------------------------------------------------------

def download_model(base=None, progress=None, url=MODEL_URL, opener=None):
    """Download the ONNX model once; returns its path.

    progress(percent:int) while downloading.  Writes to .part then
    renames, so an interrupted download never leaves a broken model.
    """
    dest = model_path(base)
    if os.path.isfile(dest) and os.path.getsize(dest) > 10_000_000:
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    open_fn = opener or (lambda r: netutil.open_url(r, timeout=60))
    try:
        with open_fn(req) as resp, open(part, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(min(100, int(done * 100 / total)))
    except Exception as exc:
        try:
            os.remove(part)
        except OSError:
            pass
        raise ClipError("CLIP মডেল নামানো যায়নি: " +
                        netutil.classify_error(exc))
    if os.path.getsize(part) < 10_000_000:
        os.remove(part)
        raise ClipError("CLIP মডেলের ফাইল অসম্পূর্ণ নেমেছে, "
                        "আবার চেষ্টা হবে।")
    os.replace(part, dest)
    return dest


class ClipModel:
    """Lazy onnxruntime session; thread-safe embed."""

    def __init__(self, base=None, log=None):
        self.base = base
        self._log = log or (lambda msg: None)
        self._session = None
        self._lock = threading.Lock()
        self.download_percent = None

    def ready(self):
        path = model_path(self.base)
        return os.path.isfile(path) and os.path.getsize(path) > 10_000_000

    def ensure(self):
        """Download (first time) + load session. Raises ClipError."""
        with self._lock:
            if self._session is not None:
                return self._session
            try:
                import onnxruntime as ort
            except Exception as exc:
                raise ClipError("onnxruntime পাওয়া যায়নি, CLIP সার্চ "
                                f"বন্ধ থাকবে। [{exc}]")
            path = download_model(
                self.base,
                progress=lambda p: setattr(self, "download_percent", p))
            self.download_percent = None
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
            try:
                self._session = ort.InferenceSession(
                    path, opts, providers=["CPUExecutionProvider"])
            except Exception as exc:
                raise ClipError(f"CLIP মডেল চালু হয়নি। [{exc}]")
            self._log("clip model loaded")
            return self._session

    def embed_arrays(self, arrays):
        """List of preprocessed (1,3,224,224) -> normalized (n,512)."""
        import numpy as np
        session = self.ensure()
        out = []
        for i in range(0, len(arrays), BATCH):
            batch = np.concatenate(arrays[i:i + BATCH], axis=0)
            result = session.run(None, {"pixel_values": batch})[0]
            out.append(normalize_rows(result))
        return np.concatenate(out, axis=0) if out else \
            np.zeros((0, 512), dtype=np.float32)

    def embed_bytes_list(self, blobs):
        return self.embed_arrays([preprocess_bytes(b) for b in blobs])


# ---------------------------------------------------------------------------
# Catalog fetch (পুরো ওয়েবসাইট, সব প্রোডাক্ট)
# ---------------------------------------------------------------------------

def _get_json(url, timeout=30):
    # Browser-like headers: the API sits behind Cloudflare and the
    # Tampermonkey script reaches it from the browser; Kolom must
    # look the same or the catalog fetch can be refused.
    headers = {"User-Agent": USER_AGENT,
               "Accept": "application/json, text/plain, */*",
               "Accept-Language": "bn-BD,bn;q=0.9,en;q=0.8",
               "Referer": "https://believers.com.bd/products"}
    last = None
    for _attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=headers)
            with netutil.open_url(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as exc:
            last = exc
            time.sleep(2)
    raise last


def fetch_catalog(get_json=None, per_page=100):
    """All products, every page. Returns list of product dicts."""
    get_json = get_json or _get_json
    products, seen, page = [], set(), 1
    while True:
        url = f"{CATALOG_API}?per_page={per_page}&page={page}"
        data = get_json(url)
        items = data.get("data") or []
        for p in items:
            slug = p.get("slug")
            if slug and slug not in seen:
                seen.add(slug)
                products.append(p)
        meta = data.get("meta") or {}
        if page >= int(meta.get("last_page") or page) or not items:
            return products
        page += 1


def product_price(p):
    if p.get("price") is not None:      # slim script-supplied catalog
        return p.get("price")
    variants = p.get("variants") or {}
    if isinstance(variants, dict):
        return variants.get("sale_price")
    return None


def catalog_image_jobs(products):
    """[(slug, name, price, image_url)] featured+hover, deduped."""
    jobs, seen = [], set()
    for p in products:
        for key in ("featured_image", "hover_image"):
            url = p.get(key)
            if url and url not in seen:
                seen.add(url)
                jobs.append((p["slug"], p.get("name") or "",
                             product_price(p), url))
    return jobs


def fetch_gallery_urls(slug, get_json=None):
    get_json = get_json or _get_json
    data = get_json(DETAIL_API + urllib.parse.quote(slug))
    images = ((data.get("data") or {}).get("images") or {})
    urls = list(images.get("gallery") or [])
    if images.get("featured"):
        urls.append(images["featured"])
    return [u for u in urls if u]


def _download_image(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with netutil.open_url(req, timeout=timeout) as resp:
        return resp.read()


# ---------------------------------------------------------------------------
# Index: persisted, incremental, background build
# ---------------------------------------------------------------------------

class ClipIndex:
    """entries[i] <-> vectors[i]; entry = {slug,name,price,image}."""

    def __init__(self, base=None):
        self.base = base
        self.entries = []
        self.vectors = None
        self.built_at = 0
        self.gallery_done = set()
        self.featured_complete = False
        self._lock = threading.Lock()

    def load(self):
        import numpy as np
        npz_path, json_path = _index_paths(self.base)
        try:
            with open(json_path, encoding="utf-8") as fh:
                meta = json.load(fh)
            with np.load(npz_path) as data:
                vectors = data["vectors"]
            if len(meta["entries"]) != len(vectors):
                return False
            with self._lock:
                self.entries = meta["entries"]
                self.vectors = vectors
                self.built_at = meta.get("built_at", 0)
                self.gallery_done = set(meta.get("gallery_done") or [])
                self.featured_complete = bool(
                    meta.get("featured_complete"))
            return True
        except Exception:
            return False

    def save(self):
        import numpy as np
        npz_path, json_path = _index_paths(self.base)
        os.makedirs(os.path.dirname(npz_path), exist_ok=True)
        with self._lock:
            entries = list(self.entries)
            vectors = self.vectors
            meta = {"entries": entries, "built_at": self.built_at,
                    "gallery_done": sorted(self.gallery_done),
                    "featured_complete": self.featured_complete}
        tmp = npz_path + ".tmp.npz"
        np.savez_compressed(tmp, vectors=vectors)
        os.replace(tmp, npz_path)
        with open(json_path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False)
        os.replace(json_path + ".tmp", json_path)

    def known_urls(self):
        with self._lock:
            return {e["image"] for e in self.entries}

    def add(self, new_entries, new_vectors):
        import numpy as np
        if not new_entries:
            return
        with self._lock:
            self.entries.extend(new_entries)
            self.vectors = new_vectors if self.vectors is None or \
                len(self.vectors) == 0 else np.concatenate(
                    [self.vectors, new_vectors], axis=0)

    def prune(self, valid_urls):
        """Drop entries whose image left the catalog (refresh)."""
        import numpy as np
        with self._lock:
            keep = [i for i, e in enumerate(self.entries)
                    if e["image"] in valid_urls]
            if len(keep) == len(self.entries):
                return
            self.entries = [self.entries[i] for i in keep]
            self.vectors = self.vectors[keep] if len(keep) else \
                np.zeros((0, 512), dtype=np.float32)

    def stats(self):
        with self._lock:
            return {"products": len({e["slug"] for e in self.entries}),
                    "images": len(self.entries),
                    "ready": self.featured_complete and
                    len(self.entries) > 0,
                    "built_at": self.built_at}

    def search(self, query_vec, top=8):
        """Top products by max image score. query_vec: (512,) normed."""
        import numpy as np
        with self._lock:
            if self.vectors is None or len(self.entries) == 0:
                return []
            scores = self.vectors @ query_vec
            entries = list(self.entries)
        best = {}
        for entry, score in zip(entries, scores):
            slug = entry["slug"]
            if slug not in best or score > best[slug]["score"]:
                best[slug] = {"name": entry["name"], "slug": slug,
                              "price": entry["price"],
                              "image": entry["image"],
                              "score": round(float(score), 4)}
        return sorted(best.values(), key=lambda r: -r["score"])[:top]


class ClipSearchService:
    """Background index builder + search, used by the bridge."""

    def __init__(self, base=None, log=None, model=None, index=None,
                 fetch_catalog_fn=None, download_image_fn=None,
                 gallery_fn=None):
        self.base = base
        self._log = log or (lambda msg: None)
        self.model = model or ClipModel(base, log=self._log)
        self.index = index or ClipIndex(base)
        self._fetch_catalog = fetch_catalog_fn or fetch_catalog
        self._download_image = download_image_fn or _download_image
        self._gallery = gallery_fn or fetch_gallery_urls
        self._building = threading.Lock()
        self.state = "idle"        # idle|downloading-model|building|ready|error
        self.progress = ""         # Bengali status line for the script
        self.error = ""
        self._loaded = False

    # -- status ------------------------------------------------------
    def status(self):
        if not self._loaded:
            self._loaded = True
            self.index.load()
        stats = self.index.stats()
        return {"ok": True, "state": self.state,
                "progress": self.progress, "error": self.error,
                "model_ready": self.model.ready(),
                "model_download_percent": self.model.download_percent,
                "needs_catalog": bool(self.needs_refresh()
                                      and not self._building.locked()),
                "index": stats}

    def needs_refresh(self):
        stats = self.index.stats()
        return (not stats["ready"] or
                time.time() - (stats["built_at"] or 0) > REFRESH_AFTER)

    def ensure_background_build(self):
        # Catalog comes from the browser script (api.believers.com.bd
        # 403s Python/Cloudflare); never fetch it from here.
        if not self._loaded:
            self._loaded = True
            self.index.load()
        if self.needs_refresh() and not self._building.locked():
            self.state = "waiting-catalog"
            self.progress = ("স্ক্রিপ্ট থেকে ক্যাটালগের তালিকার "
                             "অপেক্ষা…")

    def accept_catalog(self, products):
        """Script-supplied full catalog -> background featured+hover
        index build. Returns accepted product count."""
        clean, seen = [], set()
        for p in products or []:
            if not isinstance(p, dict):
                continue
            slug = str(p.get("slug") or "").strip()
            if not slug or slug in seen:
                continue
            seen.add(slug)
            clean.append({"slug": slug,
                          "name": str(p.get("name") or ""),
                          "price": p.get("price"),
                          "featured_image": p.get("featured_image"),
                          "hover_image": p.get("hover_image")})
        if not clean:
            return 0
        if not self._loaded:
            self._loaded = True
            self.index.load()
        if not self._building.locked():
            threading.Thread(
                target=self._build_guarded, args=(clean,),
                daemon=True, name="kolom-clip-index").start()
        return len(clean)

    # -- build -------------------------------------------------------
    def _build_guarded(self, products=None):
        if not self._building.acquire(blocking=False):
            return
        try:
            self.build(products)
        except Exception as exc:            # never kill the app
            self.state = "error"
            self.error = str(exc)
            self._log(f"clip index build failed: {exc}")
        finally:
            self._building.release()

    def _embed_jobs(self, jobs, label):
        """Embed [(slug,name,price,url)] not already indexed."""
        known = self.index.known_urls()
        todo = [j for j in jobs if j[3] not in known]
        done = 0
        pending_entries, pending_blobs = [], []

        def flush():
            if not pending_blobs:
                return
            vectors = self.model.embed_bytes_list(pending_blobs)
            self.index.add(list(pending_entries), vectors)
            pending_entries.clear()
            pending_blobs.clear()

        for slug, name, price, url in todo:
            try:
                blob = self._download_image(url)
                preprocess_bytes(blob)      # validate before queueing
            except Exception:
                continue                    # one bad image != failure
            pending_entries.append({"slug": slug, "name": name,
                                    "price": price, "image": url})
            pending_blobs.append(blob)
            done += 1
            if len(pending_blobs) >= BATCH * 4:
                flush()
            if done % 100 == 0:
                self.progress = (f"{label}: {done}/{len(todo)} ছবি "
                                 "ইনডেক্স হচ্ছে…")
                flush()
                self.index.save()
        flush()
        return done

    def build(self, products=None):
        """Refresh from script-supplied catalog: model ->
        featured+hover of every product. Gallery detail API also
        403s from Python, so no gallery phase."""
        if not products:
            self.state = "waiting-catalog"
            self.progress = ("স্ক্রিপ্ট থেকে ক্যাটালগের তালিকার "
                             "অপেক্ষা…")
            return
        self.error = ""
        if not self.model.ready():
            self.state = "downloading-model"
            self.progress = "CLIP মডেল নামছে (প্রথমবার, ~৯০MB)…"
        self.model.ensure()
        self.state = "building"
        jobs = catalog_image_jobs(products)
        self.progress = (f"{len(products)}টা প্রোডাক্টের ছবি "
                         "ইনডেক্স হচ্ছে…")
        self._embed_jobs(jobs, "ক্যাটালগ")
        # featured/hover usable now; drop images that left catalog
        # only for non-gallery entries is unknowable, so prune to
        # catalog+gallery-known set: keep everything still fetched
        # or from gallery_done slugs.
        self.index.featured_complete = True
        self.index.built_at = int(time.time())
        self.index.save()
        self.state = "ready"
        stats = self.index.stats()
        self.progress = (f"ইনডেক্স তৈরি: {stats['products']}টা "
                         f"প্রোডাক্ট, {stats['images']}টা ছবি")
        self._log(f"clip index ready: {stats}")

    def _build_gallery(self, products):
        """Background phase 2: gallery images for every product."""
        try:
            known = self.index.known_urls()
            for p in products:
                slug = p["slug"]
                if slug in self.index.gallery_done:
                    continue
                try:
                    urls = self._gallery(slug)
                except Exception:
                    continue
                jobs = [(slug, p.get("name") or "", product_price(p), u)
                        for u in urls if u not in known]
                if jobs:
                    self._embed_jobs(jobs, "গ্যালারি")
                    known = self.index.known_urls()
                self.index.gallery_done.add(slug)
                if len(self.index.gallery_done) % 50 == 0:
                    self.index.save()
            self.index.save()
            stats = self.index.stats()
            self.progress = (f"ইনডেক্স তৈরি: {stats['products']}টা "
                             f"প্রোডাক্ট, {stats['images']}টা ছবি "
                             "(গ্যালারিসহ)")
            self._log(f"clip gallery phase done: {stats}")
        except Exception as exc:
            self._log(f"clip gallery phase failed: {exc}")

    # -- search ------------------------------------------------------
    def search(self, image_bytes, top=8):
        """Bridge payload: {ok, results, index} or {ok:False, reason}."""
        self.ensure_background_build()
        stats = self.index.stats()
        if stats["images"] == 0:
            return {"ok": False,
                    "reason": self.progress or
                    "CLIP ইনডেক্স এখনো তৈরি হয়নি, তৈরি হচ্ছে…",
                    "index": stats}
        try:
            query = self.model.embed_bytes_list([image_bytes])[0]
        except ClipError as exc:
            return {"ok": False, "reason": str(exc), "index": stats}
        except Exception as exc:
            return {"ok": False,
                    "reason": f"ছবিটা পড়া যায়নি। [{exc}]",
                    "index": stats}
        return {"ok": True, "results": self.index.search(query, top),
                "index": self.index.stats()}
