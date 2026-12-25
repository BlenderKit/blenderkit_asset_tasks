"""Thumbnail download must verify TLS on Blender builds without a CA store.

Blender 3.x's bundled OpenSSL looks for CA certificates in its build directory
(/src/build_linux/deps/Release/ssl in 3.6.23) and, unlike Blender 4.0+, does not
point SSL_CERT_FILE at its bundled certifi. Every https thumbnail download there
failed with CERTIFICATE_VERIFY_FAILED, so 3.x assets got no author preview.
"""

from __future__ import annotations

import os
import ssl
import tempfile
import unittest
from unittest import mock

from helpers.testutils import ensure_src_on_path, install_bpy_mock

ensure_src_on_path()
install_bpy_mock()

from blender_bg_scripts import unpack_asset_bg  # noqa: E402

bpy = unpack_asset_bg.bpy

NO_CA_STORE = {"SSL_CERT_FILE": "/nonexistent/cert.pem", "SSL_CERT_DIR": "/nonexistent/certs"}


class ThumbnailDownloadTlsTests(unittest.TestCase):
    def test_download_trusts_bundled_ca_bundle_without_system_store(self) -> None:
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"jpeg"
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, NO_CA_STORE),
            mock.patch.object(bpy.data, "filepath", os.path.join(tmp, "asset.blend"), create=True),
            mock.patch.object(unpack_asset_bg.urllib.request, "urlopen", return_value=response) as urlopen,
        ):
            path = unpack_asset_bg._download_thumbnail("https://public.blenderkit.com/thumbnails/x.jpg")

        self.assertTrue(path.endswith("preview.png"))
        context = urlopen.call_args.kwargs.get("context")
        self.assertIsInstance(context, ssl.SSLContext)
        self.assertGreater(context.cert_store_stats()["x509_ca"], 0)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)


if __name__ == "__main__":
    unittest.main()
