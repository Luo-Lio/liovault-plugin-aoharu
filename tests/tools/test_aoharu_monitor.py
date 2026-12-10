"""Aoharu catalog inventory and HEAD-only monitor tests; no live network."""
import json
from urllib.parse import urlsplit

from tests.fixtures_catalog import key_str, synthetic_catalog
from tools.aoharu_monitor import capture_snapshot, compare_snapshots, inventory_from_catalog


def _content_catalog():
    bundle_names = ["anime.bundle", "thumb.bundle", "sound.bundle"]
    asset_paths = [
        "Assets/Hal.Unity/AA/Adult/AnimeBytes/episode-1.bytes",
        "Assets/Hal.Unity/AA/Adult/AnimeBytes/episode-2.bytes",
        "Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/episode.png",
        "Assets/Hal.Unity/AA/Adult/NSFW_Anime/Icon/episode.png",
        "Assets/Hal.Unity/AA/Adult/Sound/Remote/Voice/episode.wav",
        "Assets/Other/ordinary.png",
    ]
    all_keys = bundle_names + asset_paths
    blob = b""
    offsets = []
    for value in all_keys:
        offsets.append(len(blob))
        blob += key_str(value)
    entries = [
        (0, 0, 0, 0, -1, 3, 0),
        (1, 0, 0, 0, -1, 4, 0),  # same bundle, distinct asset location
        (2, 0, 1, 0, -1, 5, 0),
        (3, 0, 1, 0, -1, 6, 0),  # same bundle, distinct category
        (4, 0, 2, 0, -1, 7, 0),
        (5, 0, 0, 0, -1, 8, 0),  # outside Adult prefix; ignored
    ]
    buckets = {offsets[i]: [i] for i in range(len(all_keys))}
    raw = synthetic_catalog(
        keys=[("str", value) for value in all_keys],
        buckets=buckets,
        entries=entries,
        providers=["BundledAssetProvider", "AssetBundleProvider"],
        key_blob=blob,
    )
    doc = json.loads(raw)
    doc["m_InternalIds"] = asset_paths
    return json.dumps(doc).encode("utf-8")


class _Response:
    def __init__(self, body=b"", headers=None):
        self.body = body
        self.headers = headers or {}

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _Opener:
    def __init__(self):
        self.catalog = _content_catalog()
        self.calls = []

    def open(self, request, timeout=None):
        url = request.full_url
        method = request.method
        self.calls.append((method, url, dict(request.header_items())))
        if url.endswith(".hash"):
            body = b"app-hash-1" if "ApplicationAssets" in url else b"content-hash-1"
            return _Response(body, {"Content-Length": str(len(body)), "ETag": '"hash-etag"'})
        if url.endswith("catalog_appv107.json"):
            return _Response(self.catalog, {"Content-Length": str(len(self.catalog)), "ETag": '"catalog-etag"'})
        assert method == "HEAD", "bundle monitor must not download bundle bodies"
        return _Response(b"", {"Content-Length": "100", "ETag": '"bundle-etag"',
                                "Last-Modified": "Wed, 14 Oct 2026 06:38:13 GMT"})


def test_inventory_maps_adult_assets_through_dependency_ordinals():
    inventory = inventory_from_catalog(_content_catalog(), "https://cdn.invalid/content")
    assert inventory["asset_rows"] == 5
    assert inventory["bundle_count"] == 3
    assert inventory["unresolved_count"] == 0
    assert inventory["by_category"] == {
        "AnimeBytes": {"assets": 2, "bundles": 1},
        "NSFW_Anime/Icon": {"assets": 1, "bundles": 1},
        "NSFW_Anime/Thumbnail": {"assets": 1, "bundles": 1},
        "Sound": {"assets": 1, "bundles": 1},
    }
    anime = next(r for r in inventory["resources"] if r["bundle"] == "anime.bundle")
    assert anime["assets"] == [
        "Assets/Hal.Unity/AA/Adult/AnimeBytes/episode-1.bytes",
        "Assets/Hal.Unity/AA/Adult/AnimeBytes/episode-2.bytes",
    ]


def test_capture_snapshot_uses_public_hash_and_head_only_for_bundles():
    opener = _Opener()
    snapshot = capture_snapshot(opener=opener, head_all=True, workers=2)
    content = snapshot["content_catalog"]
    assert snapshot["application_catalog"]["value"] == "app-hash-1"
    assert content["value"] == "content-hash-1"
    assert content["catalog_headers"]["ETag"] == '"catalog-etag"'
    assert content["bundle_count"] == 3
    assert all(item["probe"]["status"] == 200 for item in content["resources"])
    bundle_calls = [(method, url, headers) for method, url, headers in opener.calls
                    if url.endswith(".bundle")]
    assert len(bundle_calls) == 3
    assert all(method == "HEAD" for method, _url, _headers in bundle_calls)
    assert all("Authorization" not in headers and "Cookie" not in headers
               for _method, _url, headers in opener.calls)
    assert all(urlsplit(url).netloc == "asset.ao-kano.com" for _method, url, _headers in bundle_calls)


def test_compare_snapshots_reports_hashes_bundles_and_republished_etag():
    previous = {
        "application_catalog": {"value": "app-1"},
        "content_catalog": {"value": "content-1", "build_result_hash": "build-1", "resources": [
            {"bundle": "same.bundle", "probe": {"status": 200, "ETag": '"old"', "Content-Length": "10"}},
            {"bundle": "removed.bundle", "probe": {"status": 200}},
        ]},
    }
    current = {
        "application_catalog": {"value": "app-2"},
        "content_catalog": {"value": "content-2", "build_result_hash": "build-2", "resources": [
            {"bundle": "same.bundle", "probe": {"status": 200, "ETag": '"new"', "Content-Length": "10"}},
            {"bundle": "added.bundle", "probe": {"status": 200}},
        ]},
    }
    result = compare_snapshots(previous, current)
    assert result == {
        "application_hash_changed": True,
        "content_hash_changed": True,
        "catalog_build_hash_changed": True,
        "added_bundles": ["added.bundle"],
        "removed_bundles": ["removed.bundle"],
        "changed_bundle_headers": ["same.bundle"],
    }


def test_unchanged_content_hash_reuses_catalog_inventory():
    opener = _Opener()
    first = capture_snapshot(opener=opener)
    second = capture_snapshot(opener=opener, previous=first)
    assert first["catalog_fetched"] is True
    assert second["catalog_fetched"] is False
    assert second["content_catalog"]["resources"] == first["content_catalog"]["resources"]
    assert sum(url.endswith("catalog_appv107.json") for _method, url, _headers in opener.calls) == 1
