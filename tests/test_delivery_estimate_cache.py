import logging
import sys
import unittest
from pathlib import Path
from urllib.error import URLError


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from api.delivery_estimate_cache import (  # noqa: E402
    revalidate_delivery_estimate_cache, revalidate_product_prices_cache,
)


class _Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return b'{"revalidated": true}'


class DeliveryEstimateCacheTest(unittest.TestCase):
    secret = "s" * 32
    local_config = {
        "APP_ENV": "test", "DELIVERY_ESTIMATE_REVALIDATION_SECRET": secret,
        "DELIVERY_ESTIMATE_REVALIDATION_URL":
            "http://127.0.0.1:3002/api/internal/revalidate-delivery-estimate",
    }

    def setUp(self):
        self.logger = logging.getLogger("delivery-estimate-cache-test")

    def test_no_configuration_or_remote_development_target_never_calls_network(self):
        def forbidden(*args, **kwargs):
            self.fail("Network should not be called")

        self.assertFalse(revalidate_delivery_estimate_cache(self.logger, environ={}, http_open=forbidden))
        wrong = {**self.local_config, "DELIVERY_ESTIMATE_REVALIDATION_URL":
                 "https://www.metalwolft.com/api/internal/revalidate-delivery-estimate"}
        self.assertFalse(revalidate_delivery_estimate_cache(self.logger, environ=wrong, http_open=forbidden))

    def test_production_requires_canonical_https_target(self):
        config = {**self.local_config, "APP_ENV": "production",
                  "FRONTEND_URL": "https://www.metalwolft.com",
                  "DELIVERY_ESTIMATE_REVALIDATION_URL":
                      "https://www.metalwolft.com/api/internal/revalidate-delivery-estimate"}
        calls = []

        def open_request(request, timeout):
            calls.append((request, timeout))
            return _Response()

        self.assertTrue(revalidate_delivery_estimate_cache(self.logger, environ=config,
                                                            http_open=open_request))
        self.assertEqual(calls[0][0].get_method(), "POST")
        self.assertEqual(calls[0][1], 3)
        self.assertEqual(calls[0][0].get_header("X-delivery-revalidation-secret"), self.secret)
        config["DELIVERY_ESTIMATE_REVALIDATION_URL"] = "https://other.example/api/internal/revalidate-delivery-estimate"
        self.assertFalse(revalidate_delivery_estimate_cache(self.logger, environ=config,
                                                             http_open=open_request))
        self.assertEqual(len(calls), 1)

    def test_connection_failure_is_reported_without_affecting_committed_change(self):
        def failing(*args, **kwargs):
            raise URLError("unavailable")

        self.assertFalse(revalidate_delivery_estimate_cache(self.logger, environ=self.local_config,
                                                             http_open=failing))

    def test_malformed_target_is_reported_without_network_access(self):
        def forbidden(*args, **kwargs):
            self.fail("Network should not be called")

        malformed = {**self.local_config, "DELIVERY_ESTIMATE_REVALIDATION_URL":
                     "http://[invalid/api/internal/revalidate-delivery-estimate"}
        self.assertFalse(revalidate_delivery_estimate_cache(self.logger, environ=malformed,
                                                             http_open=forbidden))

    def test_product_price_invalidation_reuses_authenticated_origin(self):
        calls = []

        def open_request(request, timeout):
            calls.append(request)
            return _Response()

        self.assertTrue(revalidate_product_prices_cache(
            self.logger, environ=self.local_config, http_open=open_request))
        self.assertEqual(calls[0].full_url,
                         'http://127.0.0.1:3002/api/internal/revalidate-product-prices')
        self.assertEqual(calls[0].get_header('X-delivery-revalidation-secret'), self.secret)


if __name__ == "__main__":
    unittest.main()
