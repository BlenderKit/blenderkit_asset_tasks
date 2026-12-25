"""logger.exception must write the exception, not only the message.

The task formatter returned just the message line, so every caught exception in
the job logs (e.g. "Failed to download thumbnail" on Blender 3.6) lost its cause.
"""

from __future__ import annotations

import io
import unittest

from helpers.testutils import ensure_src_on_path

ensure_src_on_path()

from blenderkit_server_utils import log  # noqa: E402


def _fail_verification() -> None:
    raise ValueError("certificate verify failed")


def _fail_presigned_put() -> None:
    raise ConnectionError(
        "HTTPSConnectionPool(host='bucket.s3.amazonaws.com', port=443): Max retries exceeded with url: "
        "/uploads/asset.blend?X-Amz-Credential=AKIDEXAMPLE&X-Amz-Signature=deadbeef (Caused by timeout)",
    )


class LogExceptionTextTests(unittest.TestCase):
    def test_exception_type_and_text_are_logged(self) -> None:
        logger = log.create_logger("blenderkit.test.exception_text")
        stream = io.StringIO()
        logger.handlers[0].setStream(stream)
        try:
            _fail_verification()
        except ValueError:
            logger.exception("Failed to download thumbnail")

        output = stream.getvalue()
        self.assertIn("| ERROR | test_exception_type_and_text_are_logged |", output)
        self.assertIn("ValueError: certificate verify failed", output)

    def test_url_query_strings_are_redacted_from_traceback(self) -> None:
        logger = log.create_logger("blenderkit.test.exception_redaction")
        stream = io.StringIO()
        logger.handlers[0].setStream(stream)
        try:
            _fail_presigned_put()
        except ConnectionError:
            logger.exception("Upload attempt raised exception")

        output = stream.getvalue()
        self.assertIn("with url: /uploads/asset.blend?<redacted> (Caused by timeout)", output)
        self.assertNotIn("deadbeef", output)
        self.assertNotIn("AKIDEXAMPLE", output)


if __name__ == "__main__":
    unittest.main()
