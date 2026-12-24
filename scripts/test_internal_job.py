import io
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from run_internal_job import JobError, NoRedirect, config, make_post, run


class InternalJobTests(unittest.TestCase):
    def test_missing_credentials(self):
        for env in ({}, {"API_BASE_URL": "https://example.test"}, {"INTERNAL_JOB_TOKEN": "token"}):
            with self.subTest(env=env), self.assertRaises(JobError):
                config(env)

    def test_bad_origins(self):
        for url in ("http://example.test", "https://user@example.test", "https://example.test/api",
                    "https://example.test?x=1", "https://", "https://example.test:bad"):
            with self.subTest(url=url), self.assertRaises(JobError):
                config({"API_BASE_URL": url, "INTERNAL_JOB_TOKEN": "token"})

    def test_valid_config(self):
        self.assertEqual(config({"API_BASE_URL": "https://example.test/", "INTERNAL_JOB_TOKEN": "token"}),
                         ("https://example.test", "token"))

    def test_billing_batches_and_then_notifications(self):
        post = Mock(side_effect=[{"remaining": 2, "failed": 0}, {"remaining": 0, "failed": 0}, {"failed": 0}])
        run("billing", post, Mock())
        self.assertEqual([call.args[0] for call in post.call_args_list],
                         ["billing/run", "billing/run", "notifications/run"])

    def test_partial_billing_does_not_send_notifications(self):
        post = Mock(return_value={"remaining": 1, "failed": 1})
        with self.assertRaises(JobError):
            run("billing", post, Mock())
        post.assert_called_once_with("billing/run")

    def test_billing_limit(self):
        post = Mock(return_value={"remaining": 1, "failed": 0})
        with self.assertRaises(JobError):
            run("billing", post, Mock())
        self.assertEqual(post.call_count, 20)

    def test_incomplete_or_wrong_type_response_fails(self):
        for body in ({}, {"failed": 0}, {"remaining": 0, "failed": False}, {"remaining": -1, "failed": 0}):
            with self.subTest(body=body), self.assertRaises(JobError):
                run("billing", Mock(return_value=body), Mock())

    def test_transport_posts_correct_path_and_token(self):
        response = Mock()
        response.status = 200
        response.read.return_value = b'{"failed": 0}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch("run_internal_job.build_opener", return_value=opener) as build:
            result = make_post("https://example.test", "secret")("notifications/run")
        self.assertEqual(result, {"failed": 0})
        self.assertIsInstance(build.call_args.args[0], NoRedirect)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.test/api/v1/internal/notifications/run")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("X-internal-token"), "secret")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 90)

    def test_redirect_is_not_followed(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.test"))
        opener = Mock()
        opener.open.side_effect = HTTPError("https://example.test", 302, "", {}, io.BytesIO(b"secret body"))
        with patch("run_internal_job.build_opener", return_value=opener):
            with self.assertRaisesRegex(JobError, "HTTP 302"):
                make_post("https://example.test", "token")("notifications/run")

    def test_retries(self):
        post = Mock(return_value={"retried": 2, "failed": 0})
        run("retries", post, Mock())
        post.assert_called_once_with("notifications/retries")

    def test_delivery_failure(self):
        with self.assertRaises(JobError):
            run("retries", Mock(return_value={"retried": 2, "failed": 1}), Mock())


if __name__ == "__main__":
    unittest.main()
