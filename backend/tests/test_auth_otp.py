"""Offline security tests for email verification OTP, password reset and Google auth.

Every test uses a temporary SQLite database (PROJECTX_DB_PATH) and fake email /
Google boundaries. No real SMTP connection, Google request or user file is used.
"""
import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import base64
import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from google.auth.exceptions import TransportError as GoogleTransportError

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in str(__import__("sys").path):
    __import__("sys").path.insert(0, str(BACKEND_DIR))

# Must be set before importing database/main when this module runs first.
_TMP_ROOT = Path(tempfile.mkdtemp(prefix="projectx_auth_tests_"))
os.environ.setdefault("PROJECTX_DB_PATH", str(_TMP_ROOT / "test_auth.db"))

import database  # noqa: E402
import email_service  # noqa: E402
import main  # noqa: E402
import migrations  # noqa: E402
import otp  # noqa: E402
import rate_limit  # noqa: E402
import security  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_DB = BACKEND_DIR / "projectx.db"
GOOGLE_CLIENT_ID = "unit-test.apps.googleusercontent.com"
GOOGLE_ISSUER = "https://accounts.google.com"
TEST_ORIGIN = "http://localhost:5173"
TEST_SECRET = "unit-test-only-otp-secret-0123456789abcdef"

ALL_LIMITERS = (
    rate_limit.login_limiter,
    rate_limit.register_limiter,
    rate_limit.google_limiter,
    rate_limit.password_limiter,
    rate_limit.password_src_limiter,
    rate_limit.avatar_upload_limiter,
    rate_limit.avatar_delete_limiter,
    rate_limit.otp_verify_limiter,
    rate_limit.otp_send_limiter,
)


def _set_test_env():
    os.environ.update(
        {
            "PROJECTX_SMTP_HOST": "smtp.test.invalid",
            "PROJECTX_SMTP_PORT": "587",
            "PROJECTX_SMTP_USERNAME": "",
            "PROJECTX_SMTP_PASSWORD": "",
            "PROJECTX_SMTP_FROM": "noreply@test.invalid",
            "PROJECTX_SMTP_FROM_NAME": "ProjectX Tests",
            "PROJECTX_SMTP_STARTTLS": "required",
            "PROJECTX_SMTP_SSL": "0",
            "PROJECTX_SMTP_TIMEOUT": "10",
            "PROJECTX_OTP_SECRET": TEST_SECRET,
            "PROJECTX_OTP_TTL_SECONDS": "600",
            "PROJECTX_OTP_MAX_ATTEMPTS": "5",
            "PROJECTX_OTP_RESEND_COOLDOWN_SECONDS": "60",
            "PROJECTX_OTP_MAX_SENDS": "5",
            "PROJECTX_OTP_SEND_WINDOW_SECONDS": "3600",
            "GOOGLE_CLIENT_ID": GOOGLE_CLIENT_ID,
        }
    )


_set_test_env()


def setUpModule():
    _set_test_env()
    database.init_db()


def _new_email(prefix="user"):
    return f"{prefix}-{uuid.uuid4().hex[:12]}@example.com"


def _clear_limiters():
    for limiter in ALL_LIMITERS:
        limiter.clear()


def _db():
    return database.get_connection()


def _one(sql, params=()):
    conn = _db()
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


def _count(sql, params=()):
    row = _one(sql, params)
    return int(row[0]) if row else 0


def _create_db_user(email=None, password="StrongPass!123", verified=False, google_sub=None, name="کاربر تست"):
    email = email or _new_email("db")
    conn = _db()
    try:
        cur = conn.execute(
            "INSERT INTO users(email,name,password_hash,google_sub,email_verified_at) "
            "VALUES(?,?,?,?,?)",
            (
                email,
                name,
                main.pw_hash(password) if password else "",
                google_sub,
                otp.utc_now_iso() if verified else None,
            ),
        )
        conn.commit()
        return cur.lastrowid, email, password
    finally:
        conn.close()


def _issue_manual_session(user_id):
    conn = _db()
    try:
        token = main.issue_session(conn, user_id)
        conn.commit()
        return token
    finally:
        conn.close()


class _FakeSmtpServer:
    instances = []
    error = None

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.ehlo_calls = 0
        self.starttls_calls = []
        self.login_calls = []
        self.messages = []
        self._is_ssl = context is not None
        _FakeSmtpServer.instances.append(self)

    def __enter__(self):
        if _FakeSmtpServer.error is not None:
            raise _FakeSmtpServer.error
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        self.ehlo_calls += 1

    def starttls(self, context=None):
        self.starttls_calls.append(context)

    def login(self, username, password):
        self.login_calls.append((username, password))

    def send_message(self, message):
        self.messages.append(message)


class OTPServiceTests(unittest.TestCase):
    def test_code_generation_and_hmac_properties(self):
        codes = {otp.generate_code() for _ in range(50)}
        self.assertTrue(all(re.fullmatch(r"\d{6}", code) for code in codes))
        self.assertGreater(len(codes), 1)

        user_id = 77
        first = otp.hash_code("123456", otp.PURPOSE_EMAIL_VERIFY, user_id)
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        self.assertNotIn("123456", first)
        self.assertEqual(first, otp.hash_code(" 123456 ", otp.PURPOSE_EMAIL_VERIFY, user_id))
        self.assertNotEqual(first, otp.hash_code("123456", otp.PURPOSE_PASSWORD_RESET, user_id))
        self.assertNotEqual(first, otp.hash_code("123456", otp.PURPOSE_EMAIL_VERIFY, 78))
        self.assertNotEqual(first, otp.hash_code("654321", otp.PURPOSE_EMAIL_VERIFY, user_id))

    def test_secret_is_required_and_must_be_long_enough(self):
        with mock.patch.dict(os.environ, {"PROJECTX_OTP_SECRET": ""}):
            self.assertFalse(otp.secret_configured())
            with self.assertRaises(otp.OTPConfigurationError):
                otp.hash_code("123456", otp.PURPOSE_EMAIL_VERIFY, 1)
        with mock.patch.dict(os.environ, {"PROJECTX_OTP_SECRET": "too-short"}):
            self.assertFalse(otp.secret_configured())
            with self.assertRaises(otp.OTPConfigurationError):
                otp.hash_code("123456", otp.PURPOSE_EMAIL_VERIFY, 1)

    def test_code_is_stored_only_as_hmac_and_is_single_use(self):
        uid, email, _ = _create_db_user()
        now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        conn = _db()
        try:
            code, otp_id, retry = otp.create_otp(conn, uid, email, otp.PURPOSE_EMAIL_VERIFY, now=now)
            self.assertEqual(retry, 0)
            self.assertRegex(code, r"^\d{6}$")
            row = conn.execute("SELECT * FROM auth_otps WHERE id=?", (otp_id,)).fetchone()
            self.assertNotEqual(row["code_hash"], code)
            self.assertNotIn(code, row["code_hash"])
            self.assertEqual(row["code_hash"], otp.hash_code(code, otp.PURPOSE_EMAIL_VERIFY, uid))
            self.assertIsNone(row["consumed_at"])
            self.assertIsNone(row["invalidated_at"])

            self.assertIsNone(otp.verify_code(conn, uid, otp.PURPOSE_EMAIL_VERIFY, "000000" if code != "000000" else "111111", now=now))
            self.assertEqual(conn.execute("SELECT attempts FROM auth_otps WHERE id=?", (otp_id,)).fetchone()[0], 1)

            verified_id = otp.verify_code(conn, uid, otp.PURPOSE_EMAIL_VERIFY, code, now=now)
            self.assertEqual(verified_id, otp_id)
            self.assertTrue(otp.consume_code(conn, verified_id, uid, otp.PURPOSE_EMAIL_VERIFY, now=now))
            self.assertFalse(otp.consume_code(conn, verified_id, uid, otp.PURPOSE_EMAIL_VERIFY, now=now))
            self.assertIsNone(otp.verify_code(conn, uid, otp.PURPOSE_EMAIL_VERIFY, code, now=now))
            consumed = conn.execute("SELECT consumed_at FROM auth_otps WHERE id=?", (otp_id,)).fetchone()
            self.assertIsNotNone(consumed["consumed_at"])
        finally:
            conn.close()

    def test_wrong_code_attempts_cap_invalidates_code(self):
        uid, email, _ = _create_db_user()
        now = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        conn = _db()
        try:
            code, otp_id, _ = otp.create_otp(conn, uid, email, otp.PURPOSE_PASSWORD_RESET, now=now)
            wrong = "000000" if code != "000000" else "111111"
            for attempt in range(5):
                self.assertIsNone(otp.verify_code(conn, uid, otp.PURPOSE_PASSWORD_RESET, wrong, now=now))
                row = conn.execute("SELECT attempts, invalidated_at FROM auth_otps WHERE id=?", (otp_id,)).fetchone()
                self.assertEqual(row["attempts"], attempt + 1)
                if attempt < 4:
                    self.assertIsNone(row["invalidated_at"])
                else:
                    self.assertIsNotNone(row["invalidated_at"])
            self.assertIsNone(otp.verify_code(conn, uid, otp.PURPOSE_PASSWORD_RESET, code, now=now))
            self.assertFalse(otp.consume_code(conn, otp_id, uid, otp.PURPOSE_PASSWORD_RESET, now=now))
        finally:
            conn.close()

    def test_expired_code_is_rejected_and_invalidated(self):
        uid, email, _ = _create_db_user()
        now = datetime(2026, 3, 1, 8, 0, 0, tzinfo=timezone.utc)
        conn = _db()
        try:
            code, otp_id, _ = otp.create_otp(conn, uid, email, otp.PURPOSE_EMAIL_VERIFY, now=now)
            self.assertIsNone(
                otp.verify_code(conn, uid, otp.PURPOSE_EMAIL_VERIFY, code, now=now + timedelta(seconds=601))
            )
            row = conn.execute("SELECT invalidated_at FROM auth_otps WHERE id=?", (otp_id,)).fetchone()
            self.assertIsNotNone(row["invalidated_at"])
        finally:
            conn.close()

    def test_consume_rejects_code_that_expires_between_verify_and_consume(self):
        uid, email, _ = _create_db_user()
        now = datetime(2026, 3, 2, 8, 0, 0, tzinfo=timezone.utc)
        conn = _db()
        try:
            code, otp_id, _ = otp.create_otp(conn, uid, email, otp.PURPOSE_PASSWORD_RESET, now=now)
            self.assertEqual(
                otp.verify_code(conn, uid, otp.PURPOSE_PASSWORD_RESET, code, now=now + timedelta(seconds=599)),
                otp_id,
            )
            self.assertFalse(
                otp.consume_code(conn, otp_id, uid, otp.PURPOSE_PASSWORD_RESET, now=now + timedelta(seconds=601))
            )
        finally:
            conn.close()

    def test_resend_cooldown_invalidates_previous_and_hourly_cap(self):
        uid, email, _ = _create_db_user()
        t0 = datetime(2026, 4, 1, 10, 0, 0, tzinfo=timezone.utc)
        env = {
            "PROJECTX_OTP_TTL_SECONDS": "600",
            "PROJECTX_OTP_RESEND_COOLDOWN_SECONDS": "60",
            "PROJECTX_OTP_MAX_SENDS": "5",
            "PROJECTX_OTP_SEND_WINDOW_SECONDS": "3600",
        }
        with mock.patch.dict(os.environ, env):
            conn = _db()
            try:
                code1, id1, retry = otp.create_otp(conn, uid, email, otp.PURPOSE_EMAIL_VERIFY, now=t0)
                self.assertEqual(retry, 0)
                code_blocked, id_blocked, retry = otp.create_otp(
                    conn, uid, email, otp.PURPOSE_EMAIL_VERIFY, now=t0 + timedelta(seconds=59)
                )
                self.assertIsNone(code_blocked)
                self.assertIsNone(id_blocked)
                self.assertGreaterEqual(retry, 1)

                code2, id2, retry2 = otp.create_otp(
                    conn, uid, email, otp.PURPOSE_EMAIL_VERIFY, now=t0 + timedelta(seconds=60)
                )
                self.assertEqual(retry2, 0)
                self.assertNotEqual(code1, code2)
                self.assertIsNone(otp.verify_code(conn, uid, otp.PURPOSE_EMAIL_VERIFY, code1, now=t0 + timedelta(seconds=61)))
                old_row = conn.execute("SELECT invalidated_at FROM auth_otps WHERE id=?", (id1,)).fetchone()
                self.assertIsNotNone(old_row["invalidated_at"])
                self.assertEqual(otp.verify_code(conn, uid, otp.PURPOSE_EMAIL_VERIFY, code2, now=t0 + timedelta(seconds=61)), id2)

                # Send #3, #4, #5 within the hourly window; after 5 sends the cap blocks.
                for offset in (120, 180, 240):
                    sent, sent_id, wait = otp.create_otp(
                        conn, uid, email, otp.PURPOSE_EMAIL_VERIFY, now=t0 + timedelta(seconds=offset)
                    )
                    self.assertIsNotNone(sent)
                    self.assertIsNotNone(sent_id)
                    self.assertEqual(wait, 0)
                capped_code, capped_id, retry_after = otp.create_otp(
                    conn, uid, email, otp.PURPOSE_EMAIL_VERIFY, now=t0 + timedelta(seconds=300)
                )
                self.assertIsNone(capped_code)
                self.assertIsNone(capped_id)
                self.assertGreater(retry_after, 0)
                self.assertEqual(
                    conn.execute(
                        "SELECT COUNT(*) FROM auth_otps WHERE user_id=? AND purpose=?",
                        (uid, otp.PURPOSE_EMAIL_VERIFY),
                    ).fetchone()[0],
                    5,
                )
                # At window + 1s the oldest send leaves the window and a new code is allowed.
                late_code, late_id, late_retry = otp.create_otp(
                    conn, uid, email, otp.PURPOSE_EMAIL_VERIFY, now=t0 + timedelta(seconds=3601)
                )
                self.assertIsNotNone(late_code)
                self.assertIsNotNone(late_id)
                self.assertEqual(late_retry, 0)
            finally:
                conn.close()


class EmailServiceTests(unittest.TestCase):
    def setUp(self):
        _FakeSmtpServer.instances = []
        _FakeSmtpServer.error = None
        self.smtp_patcher = mock.patch.object(email_service.smtplib, "SMTP", _FakeSmtpServer)
        self.smtp_patcher.start()
        self.addCleanup(self.smtp_patcher.stop)

    def _env(self, **overrides):
        env = {
            "PROJECTX_SMTP_HOST": "smtp.example.test",
            "PROJECTX_SMTP_PORT": "587",
            "PROJECTX_SMTP_USERNAME": "mailer",
            "PROJECTX_SMTP_PASSWORD": "very-secret-smtp-password",
            "PROJECTX_SMTP_FROM": "noreply@example.test",
            "PROJECTX_SMTP_FROM_NAME": "ProjectX",
            "PROJECTX_SMTP_STARTTLS": "required",
            "PROJECTX_SMTP_SSL": "0",
            "PROJECTX_SMTP_TIMEOUT": "7",
        }
        env.update(overrides)
        return mock.patch.dict(os.environ, env)

    def test_starttls_is_synchronous_verified_and_bounded(self):
        with self._env():
            email_service.send_verification_code("user@example.test", "482913", 10)
        self.assertEqual(len(_FakeSmtpServer.instances), 1)
        server = _FakeSmtpServer.instances[0]
        self.assertEqual((server.host, server.port, server.timeout), ("smtp.example.test", 587, 7))
        self.assertEqual(server.ehlo_calls, 2)
        self.assertEqual(len(server.starttls_calls), 1)
        context = server.starttls_calls[0]
        self.assertIsNotNone(context)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, __import__("ssl").CERT_REQUIRED)
        self.assertEqual(server.login_calls, [("mailer", "very-secret-smtp-password")])
        self.assertEqual(len(server.messages), 1)
        message = server.messages[0]
        self.assertEqual(message["To"], "user@example.test")
        self.assertIn("noreply@example.test", str(message["From"]))
        self.assertIn("482913", message.get_content())
        self.assertIn("10", message.get_content())

    def test_ssl_mode_uses_implicit_tls(self):
        ssl_instances = []

        class _FakeSslServer(_FakeSmtpServer):
            def __init__(self, host, port, timeout=None, context=None):
                super().__init__(host, port, timeout=timeout, context=context)
                ssl_instances.append(self)

        with self._env(PROJECTX_SMTP_SSL="1", PROJECTX_SMTP_PORT="465", PROJECTX_SMTP_STARTTLS="required"):
            with mock.patch.object(email_service.smtplib, "SMTP_SSL", _FakeSslServer):
                email_service.send_password_reset_code("user@example.test", "731502", 10)
        self.assertEqual(len(ssl_instances), 1)
        server = ssl_instances[0]
        self.assertEqual((server.host, server.port, server.timeout), ("smtp.example.test", 465, 7))
        self.assertEqual(server.ehlo_calls, 1)
        self.assertEqual(server.starttls_calls, [])
        self.assertIsNotNone(server.context)
        self.assertTrue(server.context.check_hostname)
        self.assertIn("731502", server.messages[0].get_content())

    def test_plaintext_smtp_is_not_allowed(self):
        with self._env(PROJECTX_SMTP_STARTTLS="off", PROJECTX_SMTP_SSL="0"):
            self.assertFalse(email_service.is_configured())
            with self.assertRaises(email_service.EmailConfigurationError):
                email_service.send_email("user@example.test", "subject", "body")
        self.assertEqual(_FakeSmtpServer.instances, [])

    def test_missing_or_incomplete_smtp_config_is_rejected(self):
        for overrides in (
            {"PROJECTX_SMTP_HOST": ""},
            {"PROJECTX_SMTP_FROM": ""},
            {"PROJECTX_SMTP_USERNAME": "mailer", "PROJECTX_SMTP_PASSWORD": ""},
            {"PROJECTX_SMTP_PORT": "99999"},
        ):
            with self.subTest(overrides=overrides):
                with self._env(**overrides):
                    self.assertFalse(email_service.is_configured())
                    with self.assertRaises(email_service.EmailConfigurationError):
                        email_service.send_email("user@example.test", "subject", "body")

    def test_smtp_failure_is_sanitized_and_never_logs_secrets(self):
        secret = "smtp-password-should-not-leak"
        code = "918273"
        _FakeSmtpServer.error = RuntimeError(f"auth failed for {secret} code {code}")
        with self._env(PROJECTX_SMTP_PASSWORD=secret):
            with self.assertLogs("projectx.email", level="ERROR") as captured:
                with self.assertRaises(email_service.EmailSendError) as ctx:
                    email_service.send_verification_code("user@example.test", code, 10)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertNotIn(code, str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        output = "\n".join(captured.output)
        self.assertIn("RuntimeError", output)
        self.assertNotIn(secret, output)
        self.assertNotIn(code, output)
        self.assertNotIn("user@example.test", output)

    def test_message_subjects_are_distinct(self):
        with self._env():
            email_service.send_verification_code("a@example.test", "111222", 10)
            email_service.send_password_reset_code("b@example.test", "333444", 10)
        messages = [m for server in _FakeSmtpServer.instances for m in server.messages]
        self.assertEqual(len(messages), 2)
        subjects = [m["Subject"] for m in messages]
        self.assertEqual(len(set(subjects)), 2)
        self.assertIn("111222", messages[0].get_content())
        self.assertIn("333444", messages[1].get_content())


class AuthHTTPTestCase(unittest.TestCase):
    """Base: temp DB, fake email boundary, deterministic origin and clean limiters."""

    def setUp(self):
        _clear_limiters()
        self._saved_enabled = rate_limit.ENABLED
        self._saved_guard = security.ORIGIN_GUARD_ENABLED
        self._saved_origins = security.ALLOWED_ORIGINS
        rate_limit.ENABLED = True
        security.ORIGIN_GUARD_ENABLED = True
        security.ALLOWED_ORIGINS = frozenset({TEST_ORIGIN})
        self.addCleanup(self._restore_security)

        # Any accidental real SMTP call fails at the boundary, offline.
        self._no_smtp = mock.patch.object(
            email_service, "send_email", side_effect=email_service.EmailSendError("network disabled in tests")
        )
        self._no_smtp.start()
        self.addCleanup(self._no_smtp.stop)

        self.sent_verification = []
        self.sent_reset = []

        def fake_verify(to_email, code, ttl_minutes):
            self.sent_verification.append((to_email, code, ttl_minutes))

        def fake_reset(to_email, code, ttl_minutes):
            self.sent_reset.append((to_email, code, ttl_minutes))

        for name, fake in (
            ("send_verification_code", fake_verify),
            ("send_password_reset_code", fake_reset),
        ):
            patcher = mock.patch.object(email_service, name, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

        self._clients = []
        self.client = self._new_client()

    def _restore_security(self):
        rate_limit.ENABLED = self._saved_enabled
        security.ORIGIN_GUARD_ENABLED = self._saved_guard
        security.ALLOWED_ORIGINS = self._saved_origins
        _clear_limiters()

    def _new_client(self):
        client = TestClient(main.app)
        self._clients.append(client)
        self.addCleanup(client.close)
        return client

    @property
    def origin(self):
        return {"Origin": TEST_ORIGIN}

    def post(self, path, payload, client=None, headers=None, with_origin=True):
        h = dict(self.origin) if with_origin else {}
        if headers:
            h.update(headers)
        return (client or self.client).post(path, json=payload, headers=h)

    def last_code(self, kind, email):
        source = self.sent_verification if kind == "verify" else self.sent_reset
        for to_email, code, _ttl in reversed(source):
            if to_email == email:
                return code
        self.fail(f"no {kind} email captured for {email}")

    def register(self, email=None, password="StrongPass!123", name="کاربر تست", client=None):
        email = email or _new_email("reg")
        response = self.post(
            "/api/auth/register",
            {"email": email, "name": name, "password": password, "specialty": "برنامه‌نویس وب"},
            client=client,
        )
        return response, email, password

    def register_and_verify(self, email=None, password="StrongPass!123", client=None):
        client = client or self.client
        response, email, password = self.register(email, password, client=client)
        self.assertEqual(response.status_code, 202, response.text)
        code = self.last_code("verify", email)
        response = self.post(
            "/api/auth/verify-email",
            {"email": email, "code": code, "password": password},
            client=client,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response, email, password

    def google_token(self, **overrides):
        info = {
            "aud": GOOGLE_CLIENT_ID,
            "iss": GOOGLE_ISSUER,
            "sub": "google-sub-" + uuid.uuid4().hex[:10],
            "email": _new_email("google"),
            "email_verified": True,
            "name": "Google User",
            "picture": "https://example.test/avatar.png",
        }
        info.update(overrides)
        return info

    def mock_google(self, info=None, side_effect=None):
        info = info or self.google_token()
        patcher = mock.patch.object(
            main,
            "verify_google_credential",
            new=mock.AsyncMock(return_value=info, side_effect=side_effect) if side_effect else mock.AsyncMock(return_value=info),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return info


class RegistrationAndVerificationTests(AuthHTTPTestCase):
    def test_register_requires_configured_otp_and_smtp_without_creating_account(self):
        email = _new_email("no-smtp")
        with mock.patch.dict(os.environ, {"PROJECTX_OTP_SECRET": ""}):
            response = self.post(
                "/api/auth/register",
                {"email": email, "name": "کاربر", "password": "StrongPass!123"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("set-cookie", response.headers)
        self.assertIsNone(_one("SELECT id FROM users WHERE email=?", (email,)))

        with mock.patch.dict(os.environ, {"PROJECTX_SMTP_HOST": ""}):
            response = self.post(
                "/api/auth/register",
                {"email": email, "name": "کاربر", "password": "StrongPass!123"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("set-cookie", response.headers)
        self.assertIsNone(_one("SELECT id FROM users WHERE email=?", (email,)))

    def test_register_creates_unverified_user_and_sends_code_without_session(self):
        response, email, _ = self.register()
        self.assertEqual(response.status_code, 202)
        self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(response.json()["status"], "verification_required")
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        self.assertIsNotNone(row)
        self.assertIsNone(row["email_verified_at"])
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (row["id"],)), 0)
        code = self.last_code("verify", email)
        self.assertNotIn(code, response.text)
        self.assertRegex(code, r"^\d{6}$")
        otp_row = _one("SELECT * FROM auth_otps WHERE user_id=? ORDER BY id DESC LIMIT 1", (row["id"],))
        self.assertIsNotNone(otp_row)
        self.assertNotEqual(otp_row["code_hash"], code)
        self.assertNotIn(code, otp_row["code_hash"])
        self.assertEqual(otp_row["purpose"], otp.PURPOSE_EMAIL_VERIFY)

    def test_verify_email_requires_original_password_and_valid_code(self):
        response, email, password = self.register()
        self.assertEqual(response.status_code, 202)
        code = self.last_code("verify", email)

        wrong_pw = self.post(
            "/api/auth/verify-email", {"email": email, "code": code, "password": "WrongPass!123"}
        )
        self.assertEqual(wrong_pw.status_code, 400)
        self.assertNotIn("set-cookie", wrong_pw.headers)

        wrong_code = "000000" if code != "000000" else "111111"
        bad = self.post(
            "/api/auth/verify-email", {"email": email, "code": wrong_code, "password": password}
        )
        self.assertEqual(bad.status_code, 400)
        self.assertNotIn("set-cookie", bad.headers)

        ok = self.post("/api/auth/verify-email", {"email": email, "code": code, "password": password})
        self.assertEqual(ok.status_code, 200, ok.text)
        body = ok.json()
        self.assertEqual(body["user"]["email"], email)
        self.assertTrue(body["user"]["email_verified"])
        cookie_header = ok.headers.get("set-cookie", "")
        self.assertIn("HttpOnly", cookie_header)
        self.assertIn("px_session=", cookie_header)
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        self.assertIsNotNone(row["email_verified_at"])
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (row["id"],)), 1)

        me = self.client.get("/api/users/me")
        self.assertEqual(me.status_code, 200)
        self.assertTrue(me.json()["email_verified"])

        # Consumed/used code can never verify again.
        again = self.post("/api/auth/verify-email", {"email": email, "code": code, "password": password})
        self.assertEqual(again.status_code, 400)
        self.assertNotIn("set-cookie", again.headers)
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (row["id"],)), 1)

    def test_unverified_login_is_rejected_without_cookie_and_manual_session_is_blocked(self):
        response, email, password = self.register()
        self.assertEqual(response.status_code, 202)
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        self.assertIsNone(row["email_verified_at"])

        login = self.post("/api/auth/login", {"email": email, "password": password})
        self.assertEqual(login.status_code, 403)
        self.assertNotIn("set-cookie", login.headers)
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (row["id"],)), 0)
        self.assertEqual(self.client.get("/api/users/me").status_code, 401)

        # Even a session row inserted directly for an unverified user must not authenticate.
        token = _issue_manual_session(row["id"])
        blocked = self.client.get("/api/users/me", headers={"Cookie": f"px_session={token}"})
        self.assertEqual(blocked.status_code, 401)
        # And auth endpoints requiring auth_user refuse the same session.
        blocked_patch = self.client.patch(
            "/api/users/me",
            json={"name": "Hacker", "specialty": "x", "skills": "[]", "keywords": "[]"},
            headers={"Cookie": f"px_session={token}", **self.origin},
        )
        self.assertEqual(blocked_patch.status_code, 401)

    def test_register_cannot_change_password_of_existing_unverified_account(self):
        _clear_limiters()
        response, email, original = self.register()
        self.assertEqual(response.status_code, 202)
        code = self.last_code("verify", email)
        row_before = _one("SELECT * FROM users WHERE email=?", (email,))
        sent_before = len(self.sent_verification)

        attacker = self.post(
            "/api/auth/register",
            {"email": email, "name": "مهاجم", "password": "AttackerPass!123", "specialty": "x"},
        )
        self.assertEqual(attacker.status_code, 202)
        self.assertNotIn("set-cookie", attacker.headers)
        row_after = _one("SELECT * FROM users WHERE email=?", (email,))
        self.assertEqual(row_after["password_hash"], row_before["password_hash"])
        self.assertEqual(row_after["name"], row_before["name"])
        self.assertEqual(len(self.sent_verification), sent_before)

        # Attacker's password cannot verify the account and original password still can.
        wrong = self.post(
            "/api/auth/verify-email", {"email": email, "code": code, "password": "AttackerPass!123"}
        )
        self.assertEqual(wrong.status_code, 400)
        ok = self.post("/api/auth/verify-email", {"email": email, "code": code, "password": original})
        self.assertEqual(ok.status_code, 200)

    def test_register_with_correct_password_resends_and_invalidates_old_code(self):
        response, email, password = self.register()
        self.assertEqual(response.status_code, 202)
        first_code = self.last_code("verify", email)
        row_before = _one("SELECT * FROM users WHERE email=?", (email,))
        with mock.patch.dict(os.environ, {"PROJECTX_OTP_RESEND_COOLDOWN_SECONDS": "0"}):
            again = self.post(
                "/api/auth/register",
                {"email": email, "name": "کاربر", "password": password, "specialty": "x"},
            )
        self.assertEqual(again.status_code, 202)
        self.assertNotIn("set-cookie", again.headers)
        self.assertEqual(len(self.sent_verification), 2)
        second_code = self.last_code("verify", email)
        self.assertEqual(_one("SELECT password_hash FROM users WHERE email=?", (email,))["password_hash"], row_before["password_hash"])

        if first_code != second_code:
            old = self.post("/api/auth/verify-email", {"email": email, "code": first_code, "password": password})
            self.assertEqual(old.status_code, 400)
            self.assertNotIn("set-cookie", old.headers)
        ok = self.post("/api/auth/verify-email", {"email": email, "code": second_code, "password": password})
        self.assertEqual(ok.status_code, 200)

    def test_resend_verification_is_generic_and_never_changes_password(self):
        response, email, password = self.register()
        self.assertEqual(response.status_code, 202)
        first_code = self.last_code("verify", email)
        row_before = _one("SELECT * FROM users WHERE email=?", (email,))
        sent_before = len(self.sent_verification)

        # Generic response for unknown and already-verified addresses; no mail.
        unknown_email = _new_email("unknown")
        with mock.patch.dict(os.environ, {"PROJECTX_OTP_RESEND_COOLDOWN_SECONDS": "0"}):
            unknown = self.post("/api/auth/verify-email/resend", {"email": unknown_email})
            resend = self.post("/api/auth/verify-email/resend", {"email": email})
        self.assertEqual(unknown.status_code, 202)
        self.assertEqual(resend.status_code, 202)
        self.assertEqual(unknown.json()["message"], resend.json()["message"])
        self.assertEqual(resend.json()["status"], "verification_required")
        self.assertNotIn("set-cookie", resend.headers)
        self.assertEqual(len(self.sent_verification), sent_before + 1)
        self.assertEqual(_one("SELECT password_hash FROM users WHERE email=?", (email,))["password_hash"], row_before["password_hash"])
        self.assertEqual(_one("SELECT name FROM users WHERE email=?", (email,))["name"], row_before["name"])

        second_code = self.last_code("verify", email)
        if first_code != second_code:
            old = self.post("/api/auth/verify-email", {"email": email, "code": first_code, "password": password})
            self.assertEqual(old.status_code, 400)
        ok = self.post("/api/auth/verify-email", {"email": email, "code": second_code, "password": password})
        self.assertEqual(ok.status_code, 200)
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        sent_after_verify = len(self.sent_verification)
        with mock.patch.dict(os.environ, {"PROJECTX_OTP_RESEND_COOLDOWN_SECONDS": "0"}):
            verified_resend = self.post("/api/auth/verify-email/resend", {"email": email})
        self.assertEqual(verified_resend.status_code, 202)
        self.assertEqual(len(self.sent_verification), sent_after_verify)
        self.assertEqual(_one("SELECT password_hash FROM users WHERE id=?", (row["id"],))["password_hash"], row_before["password_hash"])

    def test_smtp_failure_on_register_invalidates_unsent_code(self):
        email = _new_email("smtp-fail")
        captured = []

        def fail_send(to_email, code, ttl_minutes):
            captured.append((to_email, code))
            raise email_service.EmailSendError("ارسال ایمیل ناموفق بود.")

        with mock.patch.object(email_service, "send_verification_code", side_effect=fail_send):
            response = self.post(
                "/api/auth/register",
                {"email": email, "name": "کاربر", "password": "StrongPass!123"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(len(captured), 1)
        code = captured[0][1]
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        self.assertIsNone(row["email_verified_at"])
        otp_row = _one("SELECT * FROM auth_otps WHERE user_id=? ORDER BY id DESC LIMIT 1", (row["id"],))
        self.assertIsNotNone(otp_row["invalidated_at"])
        self.assertIsNone(otp_row["consumed_at"])
        verify = self.post(
            "/api/auth/verify-email", {"email": email, "code": code, "password": "StrongPass!123"}
        )
        self.assertEqual(verify.status_code, 400)
        self.assertNotIn("set-cookie", verify.headers)
        self.assertIsNone(_one("SELECT email_verified_at FROM users WHERE id=?", (row["id"],))["email_verified_at"])


class PasswordResetFlowTests(AuthHTTPTestCase):
    def test_reset_request_response_is_identical_for_existing_and_missing_email(self):
        _, email, _ = _create_db_user(verified=True)
        missing = _new_email("missing")
        existing = self.post("/api/auth/password-reset/request", {"email": email})
        absent = self.post("/api/auth/password-reset/request", {"email": missing})
        self.assertEqual(existing.status_code, 202)
        self.assertEqual(absent.status_code, 202)
        self.assertEqual(existing.json(), absent.json())
        self.assertNotIn("set-cookie", existing.headers)
        self.assertNotIn("set-cookie", absent.headers)
        self.assertEqual(len(self.sent_reset), 1)
        self.assertEqual(self.sent_reset[0][0], email)
        self.assertNotIn(self.last_code("reset", email), existing.text)
        self.assertNotIn(self.last_code("reset", email), absent.text)

    def test_reset_request_response_stays_generic_when_smtp_is_unavailable(self):
        _, email, _ = _create_db_user(verified=True)
        missing = _new_email("missing")
        with mock.patch.object(
            email_service, "send_password_reset_code", side_effect=email_service.EmailSendError("down")
        ):
            existing = self.post("/api/auth/password-reset/request", {"email": email})
        absent = self.post("/api/auth/password-reset/request", {"email": missing})
        self.assertEqual(existing.status_code, 202)
        self.assertEqual(absent.status_code, 202)
        self.assertEqual(existing.json(), absent.json())
        self.assertNotIn("set-cookie", existing.headers)
        row = _one("SELECT id FROM users WHERE email=?", (email,))
        otp_row = _one("SELECT * FROM auth_otps WHERE user_id=? ORDER BY id DESC LIMIT 1", (row["id"],))
        self.assertIsNotNone(otp_row["invalidated_at"])

    def test_reset_confirm_validates_code_changes_password_but_issues_no_session(self):
        response, email, old_password = self.register()
        self.assertEqual(response.status_code, 202)
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        self.assertIsNone(row["email_verified_at"])
        old_hash = row["password_hash"]

        request = self.post("/api/auth/password-reset/request", {"email": email})
        self.assertEqual(request.status_code, 202)
        code = self.last_code("reset", email)

        wrong_code = "000000" if code != "000000" else "111111"
        bad = self.post(
            "/api/auth/password-reset/confirm",
            {"email": email, "code": wrong_code, "new_password": "NewStrongPass!456"},
        )
        self.assertEqual(bad.status_code, 400)
        self.assertNotIn("set-cookie", bad.headers)
        self.assertEqual(_one("SELECT password_hash FROM users WHERE id=?", (row["id"],))["password_hash"], old_hash)

        new_password = "NewStrongPass!456"
        ok = self.post(
            "/api/auth/password-reset/confirm",
            {"email": email, "code": code, "new_password": new_password},
        )
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json(), {"ok": True})
        self.assertNotIn("px_session=", ok.headers.get("set-cookie", "").replace('px_session="";', ""))
        # No auto-login: no session row is created by the reset.
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (row["id"],)), 0)
        self.assertEqual(self.client.get("/api/users/me").status_code, 401)

        updated = _one("SELECT * FROM users WHERE id=?", (row["id"],))
        self.assertIsNotNone(updated["email_verified_at"])
        self.assertNotEqual(updated["password_hash"], old_hash)
        self.assertTrue(main.verify_password(new_password, updated["password_hash"]))
        self.assertFalse(main.verify_password(old_password, updated["password_hash"]))

        reuse = self.post(
            "/api/auth/password-reset/confirm",
            {"email": email, "code": code, "new_password": "AnotherPass!789"},
        )
        self.assertEqual(reuse.status_code, 400)
        self.assertNotIn("set-cookie", reuse.headers)

        old_login = self.post("/api/auth/login", {"email": email, "password": old_password})
        self.assertEqual(old_login.status_code, 401)
        self.assertNotIn("set-cookie", old_login.headers)
        new_login = self.post("/api/auth/login", {"email": email, "password": new_password})
        self.assertEqual(new_login.status_code, 200, new_login.text)
        self.assertIn("px_session=", new_login.headers.get("set-cookie", ""))
        self.assertIn("HttpOnly", new_login.headers.get("set-cookie", ""))

    def test_reset_confirm_revokes_all_existing_sessions_and_clears_cookie(self):
        reg_client = self._new_client()
        _, email, old_password = self.register_and_verify(client=reg_client)
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        first_token = reg_client.cookies.get("px_session")
        self.assertTrue(first_token)

        second_client = self._new_client()
        login2 = self.post("/api/auth/login", {"email": email, "password": old_password}, client=second_client)
        self.assertEqual(login2.status_code, 200)
        second_token = second_client.cookies.get("px_session")
        self.assertTrue(second_token)
        self.assertNotEqual(first_token, second_token)
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (row["id"],)), 2)

        reset_client = self._new_client()
        request = self.post("/api/auth/password-reset/request", {"email": email}, client=reset_client)
        self.assertEqual(request.status_code, 202)
        code = self.last_code("reset", email)
        new_password = "RecoveredPass!789"
        confirm = self.post(
            "/api/auth/password-reset/confirm",
            {"email": email, "code": code, "new_password": new_password},
            client=reset_client,
        )
        self.assertEqual(confirm.status_code, 200)
        self.assertIsNone(reset_client.cookies.get("px_session"))
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (row["id"],)), 0)

        for client in (reg_client, second_client):
            me = client.get("/api/users/me")
            self.assertEqual(me.status_code, 401)
        for token in (first_token, second_token):
            me = self.client.get("/api/users/me", headers={"Cookie": f"px_session={token}"})
            self.assertEqual(me.status_code, 401)

        # Reset also invalidates any other outstanding OTP rows for this user.
        open_otps = _count(
            "SELECT COUNT(*) FROM auth_otps WHERE user_id=? AND consumed_at IS NULL AND invalidated_at IS NULL",
            (row["id"],),
        )
        self.assertEqual(open_otps, 0)
        login = self.post("/api/auth/login", {"email": email, "password": new_password})
        self.assertEqual(login.status_code, 200)

    def test_reset_confirm_wrong_code_attempts_cap_then_correct_code_rejected(self):
        _, email, _ = _create_db_user(verified=True)
        request = self.post("/api/auth/password-reset/request", {"email": email})
        self.assertEqual(request.status_code, 202)
        code = self.last_code("reset", email)
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            response = self.post(
                "/api/auth/password-reset/confirm",
                {"email": email, "code": wrong, "new_password": "NewStrongPass!456"},
            )
            self.assertEqual(response.status_code, 400)
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        otp_row = _one("SELECT * FROM auth_otps WHERE user_id=? ORDER BY id DESC LIMIT 1", (row["id"],))
        self.assertEqual(otp_row["attempts"], 5)
        self.assertIsNotNone(otp_row["invalidated_at"])
        correct = self.post(
            "/api/auth/password-reset/confirm",
            {"email": email, "code": code, "new_password": "NewStrongPass!456"},
        )
        self.assertEqual(correct.status_code, 400)
        self.assertNotIn("set-cookie", correct.headers)

    def test_reset_confirm_invalidates_active_verification_codes(self):
        response, email, password = self.register()
        self.assertEqual(response.status_code, 202)
        row = _one("SELECT * FROM users WHERE email=?", (email,))
        verify_code = self.last_code("verify", email)
        request = self.post("/api/auth/password-reset/request", {"email": email})
        self.assertEqual(request.status_code, 202)
        reset_code = self.last_code("reset", email)
        confirm = self.post(
            "/api/auth/password-reset/confirm",
            {"email": email, "code": reset_code, "new_password": "NewStrongPass!456"},
        )
        self.assertEqual(confirm.status_code, 200)
        open_otps = _count(
            "SELECT COUNT(*) FROM auth_otps WHERE user_id=? AND consumed_at IS NULL AND invalidated_at IS NULL",
            (row["id"],),
        )
        self.assertEqual(open_otps, 0)
        verify = self.post("/api/auth/verify-email", {"email": email, "code": verify_code, "password": password})
        self.assertEqual(verify.status_code, 400)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _new_gmail():
    return f"{uuid.uuid4().hex[:12]}@gmail.com"


def _make_signed_id_token(key, claims, kid="test-key"):
    header = {"alg": "RS256", "kid": kid, "typ": "JWT"}
    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        + "."
        + _b64url(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    )
    signature = key.sign(signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    return signing_input + "." + _b64url(signature)


def _public_jwk(key, kid="test-key"):
    numbers = key.public_key().public_numbers()

    def _num(value):
        return _b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))

    return {
        "kid": kid,
        "kty": "RSA",
        "alg": "RS256",
        "use": "sig",
        "n": _num(numbers.n),
        "e": _num(numbers.e),
    }


class _FakeCertResponse:
    def __init__(self, status=200, data=b"{}"):
        self.status = status
        self.data = data


class _FakeGoogleCertsRequest:
    """Replacement for google.auth.transport.requests.Request (offline certs)."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    def __call__(self, url, method="GET", **kwargs):
        self.calls.append((url, method))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class GoogleTokenValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.jwk = _public_jwk(cls.key)

    def _claims(self, **overrides):
        now = int(datetime.now(timezone.utc).timestamp())
        claims = {
            "aud": GOOGLE_CLIENT_ID,
            "iss": GOOGLE_ISSUER,
            "sub": "sub-valid",
            "email": "valid@gmail.com",
            "email_verified": True,
            "iat": now,
            "exp": now + 600,
            "name": "Valid",
        }
        claims.update(overrides)
        return claims

    def _verify(self, token, certs_outcome=None, client_id=GOOGLE_CLIENT_ID):
        if certs_outcome is None:
            certs_outcome = _FakeCertResponse(200, json.dumps({"keys": [self.jwk]}).encode("utf-8"))
        fake_req = _FakeGoogleCertsRequest(certs_outcome)
        with mock.patch.dict(os.environ, {"GOOGLE_CLIENT_ID": client_id}):
            with mock.patch.object(main, "GoogleRequest", return_value=fake_req):
                try:
                    return asyncio.run(main.verify_google_credential(token))
                finally:
                    # Signature verification must fetch Google's public certs.
                    self.assertTrue(fake_req.calls)

    def test_valid_signed_token_is_accepted(self):
        info = self._verify(_make_signed_id_token(self.key, self._claims()))
        self.assertEqual(info["sub"], "sub-valid")
        self.assertEqual(info["email_verified"], True)

    def test_missing_client_id_returns_controlled_503(self):
        with mock.patch.dict(os.environ, {"GOOGLE_CLIENT_ID": ""}):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(main.verify_google_credential("token-value"))
        self.assertEqual(ctx.exception.status_code, 503)

    def test_cert_fetch_failures_return_controlled_503(self):
        for outcome in (GoogleTransportError("offline"), _FakeCertResponse(500, b"{}")):
            with self.subTest(outcome=type(outcome).__name__):
                with self.assertRaises(HTTPException) as ctx:
                    self._verify(_make_signed_id_token(self.key, self._claims()), certs_outcome=outcome)
                self.assertEqual(ctx.exception.status_code, 503)

    def test_invalid_signature_and_claims_are_rejected(self):
        expired = int(datetime.now(timezone.utc).timestamp()) - 60
        cases = [
            {"aud": "other-client"},
            {"iss": "https://evil.example"},
            {"email_verified": False},
            {"email_verified": "false"},
            {"sub": ""},
            {"email": ""},
            {"exp": expired},
        ]
        for change in cases:
            with self.subTest(change=change):
                with self.assertRaises(HTTPException) as ctx:
                    self._verify(_make_signed_id_token(self.key, self._claims(**change)))
                self.assertEqual(ctx.exception.status_code, 401)
        # A token signed by a different private key must be rejected.
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with self.assertRaises(HTTPException) as ctx:
            self._verify(_make_signed_id_token(other_key, self._claims()))
        self.assertEqual(ctx.exception.status_code, 401)


class GoogleOAuthFlowTests(AuthHTTPTestCase):
    def test_google_auth_is_enabled_and_valid_gmail_token_creates_session_without_email(self):
        self.assertTrue(main.GOOGLE_AUTH_ENABLED)
        info = self.mock_google(self.google_token(email=_new_gmail()))
        response = self.post("/api/auth/google", {"credential": "valid-id-token"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("px_session=", response.headers.get("set-cookie", ""))
        self.assertIn("HttpOnly", response.headers.get("set-cookie", ""))
        row = _one("SELECT * FROM users WHERE google_sub=?", (info["sub"],))
        self.assertIsNotNone(row)
        self.assertEqual(row["email"], info["email"])
        self.assertIsNotNone(row["email_verified_at"])
        self.assertEqual(row["account_role"], "user")
        self.assertEqual(self.client.get("/api/users/me").status_code, 200)
        # Normal Google login must not send any extra verification/reset email.
        self.assertEqual(len(self.sent_verification), 0)
        self.assertEqual(len(self.sent_reset), 0)

    def test_missing_client_id_and_verification_failures_have_no_side_effects(self):
        cases = [
            ("", None, 503),
            (GOOGLE_CLIENT_ID, HTTPException(401, "اعتبارسنجی هویت گوگل ناموفق بود."), 401),
            (GOOGLE_CLIENT_ID, HTTPException(503, "سرویس ورود گوگل موقتاً در دسترس نیست؛ کمی بعد دوباره تلاش کن."), 503),
        ]
        for client_id, side_effect, expected in cases:
            with self.subTest(client_id=bool(client_id), expected=expected):
                fake = (
                    mock.AsyncMock(side_effect=side_effect)
                    if side_effect
                    else mock.AsyncMock(return_value=self.google_token())
                )
                with mock.patch.dict(os.environ, {"GOOGLE_CLIENT_ID": client_id}):
                    if client_id:
                        with mock.patch.object(main, "verify_google_credential", new=fake):
                            response = self.post("/api/auth/google", {"credential": "invalid-token"})
                    else:
                        # Real verify_google_credential must stop before any cert fetch.
                        response = self.post("/api/auth/google", {"credential": "invalid-token"})
                self.assertEqual(response.status_code, expected)
                self.assertNotIn("set-cookie", response.headers)
                self.assertEqual(_count("SELECT COUNT(*) FROM users WHERE google_sub=?", ("nonexistent-sub",)), 0)
                if client_id:
                    self.assertEqual(fake.await_count, 1)

    def test_pre_hijacking_unverified_gmail_account_is_never_claimed_by_google(self):
        """Attacker registers victim's Gmail; Google never claims the unverified row."""
        victim_email = _new_gmail()
        attacker_password = "AttackerPass!123"
        reg = self.post(
            "/api/auth/register",
            {"email": victim_email, "name": "مهاجم", "password": attacker_password},
        )
        self.assertEqual(reg.status_code, 202)
        row = _one("SELECT * FROM users WHERE email=?", (victim_email,))
        self.assertIsNone(row["email_verified_at"])
        self.assertIsNone(row["google_sub"])
        attacker_hash = row["password_hash"]

        victim_info = self.mock_google(self.google_token(email=victim_email, sub="victim-google-sub"))
        google_attempt = self.post("/api/auth/google", {"credential": "victim-google-credential"})
        self.assertEqual(google_attempt.status_code, 403)
        self.assertEqual(google_attempt.json()["detail"], main.UNVERIFIED_LOGIN_MESSAGE)
        self.assertNotIn("set-cookie", google_attempt.headers)
        self.assertNotIn("access_token", google_attempt.text)
        row_after_attack = _one("SELECT * FROM users WHERE id=?", (row["id"],))
        self.assertIsNone(row_after_attack["google_sub"])
        self.assertIsNone(row_after_attack["email_verified_at"])
        self.assertEqual(row_after_attack["password_hash"], attacker_hash)
        self.assertEqual(row_after_attack["name"], "مهاجم")
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (row["id"],)), 0)
        attacker_login = self.post("/api/auth/login", {"email": victim_email, "password": attacker_password})
        self.assertEqual(attacker_login.status_code, 403)
        self.assertNotIn("set-cookie", attacker_login.headers)

        # Victim proves mailbox ownership via reset OTP and invalidates attacker's password.
        victim_client = self._new_client()
        request = self.post("/api/auth/password-reset/request", {"email": victim_email}, client=victim_client)
        self.assertEqual(request.status_code, 202)
        reset_code = self.last_code("reset", victim_email)
        new_password = "VictimNewPass!456"
        confirm = self.post(
            "/api/auth/password-reset/confirm",
            {"email": victim_email, "code": reset_code, "new_password": new_password},
            client=victim_client,
        )
        self.assertEqual(confirm.status_code, 200, confirm.text)
        self.assertIn("Max-Age=0", confirm.headers.get("set-cookie", ""))
        victim_row = _one("SELECT * FROM users WHERE id=?", (row["id"],))
        self.assertIsNotNone(victim_row["email_verified_at"])
        self.assertNotEqual(victim_row["password_hash"], attacker_hash)
        self.assertEqual(
            self.post("/api/auth/login", {"email": victim_email, "password": attacker_password}).status_code,
            401,
        )
        victim_login = self.post(
            "/api/auth/login", {"email": victim_email, "password": new_password}, client=victim_client
        )
        self.assertEqual(victim_login.status_code, 200, victim_login.text)

        # Only now, after full token validation and verified email, Google links the Gmail account.
        sends_before = (len(self.sent_verification), len(self.sent_reset))
        with mock.patch.object(main, "verify_google_credential", new=mock.AsyncMock(return_value=victim_info)):
            linked = self.post("/api/auth/google", {"credential": "victim-google-credential"}, client=victim_client)
        self.assertEqual(linked.status_code, 200, linked.text)
        final_row = _one("SELECT * FROM users WHERE id=?", (row["id"],))
        self.assertEqual(final_row["google_sub"], "victim-google-sub")
        self.assertEqual(final_row["password_hash"], victim_row["password_hash"])
        self.assertEqual(final_row["name"], "مهاجم")
        self.assertEqual((len(self.sent_verification), len(self.sent_reset)), sends_before)
        self.assertEqual(_count("SELECT COUNT(*) FROM users WHERE email=?", (victim_email,)), 1)

    def test_non_gmail_email_auto_link_is_forbidden_even_with_valid_google_token(self):
        uid, email, password = _create_db_user(email=_new_email("corp"), password="StrongPass!123", verified=True)
        self.mock_google(self.google_token(email=email, sub="corp-google-sub"))
        response = self.post("/api/auth/google", {"credential": "corp-token"})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("set-cookie", response.headers)
        row = _one("SELECT * FROM users WHERE id=?", (uid,))
        self.assertIsNone(row["google_sub"])
        self.assertTrue(main.verify_password(password, row["password_hash"]))
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (uid,)), 0)
        self.assertEqual(len(self.sent_verification), 0)

    def test_verified_gmail_account_links_by_email_then_relogs_in_by_sub(self):
        uid, email, password = _create_db_user(email=_new_gmail(), password="StrongPass!123", verified=True)
        conn = _db()
        conn.execute("UPDATE users SET account_role='admin' WHERE id=?", (uid,))
        conn.commit()
        conn.close()
        self.mock_google(self.google_token(email=email, sub="stable-gmail-sub"))
        linked = self.post("/api/auth/google", {"credential": "first-token"})
        self.assertEqual(linked.status_code, 200, linked.text)
        self.assertEqual(linked.json()["user"]["account_role"], "admin")
        row = _one("SELECT * FROM users WHERE id=?", (uid,))
        self.assertEqual(row["google_sub"], "stable-gmail-sub")
        self.assertEqual(row["email"], email)
        self.assertEqual(row["account_role"], "admin")
        self.assertTrue(main.verify_password(password, row["password_hash"]))

        # Relogin with the same google_sub and a changed Google primary email.
        changed = self.google_token(email=_new_gmail(), sub="stable-gmail-sub")
        with mock.patch.object(main, "verify_google_credential", new=mock.AsyncMock(return_value=changed)):
            relogin = self.post("/api/auth/google", {"credential": "relogin-token"})
        self.assertEqual(relogin.status_code, 200, relogin.text)
        self.assertEqual(relogin.json()["user"]["id"], uid)
        row2 = _one("SELECT * FROM users WHERE id=?", (uid,))
        self.assertEqual(row2["email"], email)
        self.assertEqual(row2["google_sub"], "stable-gmail-sub")
        self.assertEqual(_count("SELECT COUNT(*) FROM users WHERE lower(email)=?", (changed["email"],)), 0)

    def test_unverified_row_with_matching_google_sub_is_not_auto_upgraded(self):
        email = _new_gmail()
        uid, _, _ = _create_db_user(email=email, password="", verified=False, google_sub="legacy-sub")
        self.mock_google(self.google_token(email=email, sub="legacy-sub"))
        response = self.post("/api/auth/google", {"credential": "legacy-token"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], main.UNVERIFIED_LOGIN_MESSAGE)
        self.assertNotIn("set-cookie", response.headers)
        row = _one("SELECT * FROM users WHERE id=?", (uid,))
        self.assertIsNone(row["email_verified_at"])
        self.assertEqual(row["google_sub"], "legacy-sub")
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (uid,)), 0)

    def test_google_never_overwrites_a_different_google_sub(self):
        email = _new_gmail()
        uid, _, _ = _create_db_user(email=email, verified=True, google_sub="original-sub")
        self.mock_google(self.google_token(email=email, sub="attacker-sub"))
        response = self.post("/api/auth/google", {"credential": "attacker-token"})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("set-cookie", response.headers)
        row = _one("SELECT * FROM users WHERE id=?", (uid,))
        self.assertEqual(row["google_sub"], "original-sub")
        self.assertEqual(_count("SELECT COUNT(*) FROM sessions WHERE user_id=?", (uid,)), 0)

    def test_google_only_account_can_set_password_with_matching_google_credential(self):
        email = _new_gmail()
        uid, _, _ = _create_db_user(email=email, password="", verified=True, google_sub="google-owner-sub")
        token = _issue_manual_session(uid)
        cookie_headers = {"Cookie": f"px_session={token}", **self.origin}

        other = self.google_token(email=email, sub="other-sub")
        with mock.patch.object(main, "verify_google_credential", new=mock.AsyncMock(return_value=other)):
            rejected = self.post(
                "/api/auth/set-password",
                {"password": "NewPassword!123", "google_credential": "other-token"},
                headers=cookie_headers,
            )
        self.assertEqual(rejected.status_code, 401)
        _clear_limiters()
        with mock.patch.object(
            main, "verify_google_credential",
            new=mock.AsyncMock(side_effect=HTTPException(503, "سرویس ورود گوگل موقتاً در دسترس نیست؛ کمی بعد دوباره تلاش کن.")),
        ):
            offline = self.post(
                "/api/auth/set-password",
                {"password": "NewPassword!123", "google_credential": "owner-token"},
                headers=cookie_headers,
            )
        self.assertEqual(offline.status_code, 503)
        _clear_limiters()

        owner = self.google_token(email=email, sub="google-owner-sub")
        with mock.patch.object(main, "verify_google_credential", new=mock.AsyncMock(return_value=owner)):
            ok = self.post(
                "/api/auth/set-password",
                {"password": "NewPassword!123", "google_credential": "owner-token"},
                headers=cookie_headers,
            )
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertIn("px_session=", ok.headers.get("set-cookie", ""))
        self.assertIn("HttpOnly", ok.headers.get("set-cookie", ""))
        row = _one("SELECT * FROM users WHERE id=?", (uid,))
        self.assertTrue(main.verify_password("NewPassword!123", row["password_hash"]))
        self.assertEqual(row["google_sub"], "google-owner-sub")
        self.assertEqual(row["email"], email)
        self.assertEqual(self.client.get("/api/users/me", headers={"Cookie": f"px_session={token}"}).status_code, 401)

    def test_password_account_can_still_change_password_with_current_password(self):
        uid, email, old_password = _create_db_user(verified=True)
        token = _issue_manual_session(uid)
        cookie_headers = {"Cookie": f"px_session={token}", **self.origin}
        wrong = self.post(
            "/api/auth/set-password",
            {"password": "BrandNewPass!123", "current_password": "WrongPass!123"},
            headers=cookie_headers,
        )
        self.assertEqual(wrong.status_code, 401)
        ok = self.post(
            "/api/auth/set-password",
            {"password": "BrandNewPass!123", "current_password": old_password},
            headers=cookie_headers,
        )
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertIn("px_session=", ok.headers.get("set-cookie", ""))
        self.assertIn("HttpOnly", ok.headers.get("set-cookie", ""))
        row = _one("SELECT * FROM users WHERE id=?", (uid,))
        self.assertTrue(main.verify_password("BrandNewPass!123", row["password_hash"]))
        self.assertFalse(main.verify_password(old_password, row["password_hash"]))
        self.assertIsNone(row["google_sub"])
        # Old session was revoked.
        me = self.client.get("/api/users/me", headers={"Cookie": f"px_session={token}"})
        self.assertEqual(me.status_code, 401)
        self.assertEqual(email, row["email"])


class OriginGuardAndRateLimitTests(AuthHTTPTestCase):
    def test_origin_guard_blocks_new_auth_endpoints_before_side_effects(self):
        email = _new_email("origin")
        otps_before = _count("SELECT COUNT(*) FROM auth_otps")
        cases = [
            ("/api/auth/register", {"email": email, "name": "کاربر", "password": "StrongPass!123"}),
            ("/api/auth/verify-email", {"email": email, "code": "123456", "password": "StrongPass!123"}),
            ("/api/auth/verify-email/resend", {"email": email}),
            ("/api/auth/password-reset/request", {"email": email}),
            ("/api/auth/password-reset/confirm", {"email": email, "code": "123456", "new_password": "StrongPass!123"}),
            ("/api/auth/google", {"credential": "token"}),
        ]
        for path, payload in cases:
            with self.subTest(path=path, mode="missing-origin"):
                response = self.post(path, payload, with_origin=False)
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("set-cookie", response.headers)
            with self.subTest(path=path, mode="evil-origin"):
                response = self.post(path, payload, headers={"Origin": "https://evil.example"})
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("set-cookie", response.headers)
        self.assertIsNone(_one("SELECT id FROM users WHERE email=?", (email,)))
        self.assertEqual(len(self.sent_verification), 0)
        self.assertEqual(len(self.sent_reset), 0)
        self.assertEqual(_count("SELECT COUNT(*) FROM auth_otps"), otps_before)

    def test_origin_guard_accepts_allowlisted_origin_and_get_remains_open(self):
        response = self.post("/api/auth/password-reset/request", {"email": _new_email("ok-origin")})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_otp_verify_rate_limit_returns_429_with_retry_after(self):
        with mock.patch.object(rate_limit.otp_verify_limiter, "limit", 2):
            _clear_limiters()
            email = _new_email("rl-verify")
            payload = {"email": email, "code": "000000", "password": "StrongPass!123"}
            first = self.post("/api/auth/verify-email", payload)
            second = self.post("/api/auth/verify-email", payload)
            third = self.post("/api/auth/verify-email", payload)
        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(third.status_code, 429)
        self.assertIn("Retry-After", third.headers)
        self.assertGreaterEqual(int(third.headers["Retry-After"]), 1)
        self.assertNotIn("set-cookie", third.headers)

    def test_otp_send_rate_limit_returns_429_before_sending_mail(self):
        with mock.patch.object(rate_limit.otp_send_limiter, "limit", 2):
            _clear_limiters()
            payload = {"email": _new_email("rl-send")}
            first = self.post("/api/auth/password-reset/request", payload)
            second = self.post("/api/auth/password-reset/request", payload)
            third = self.post("/api/auth/password-reset/request", payload)
        self.assertEqual(first.status_code, 202)
        self.assertEqual(second.status_code, 202)
        self.assertEqual(third.status_code, 429)
        self.assertIn("Retry-After", third.headers)
        self.assertEqual(len(self.sent_reset), 0)

    def test_verify_email_and_reset_confirm_share_ip_verification_limiter(self):
        with mock.patch.object(rate_limit.otp_verify_limiter, "limit", 2):
            _clear_limiters()
            email = _new_email("rl-shared")
            first = self.post("/api/auth/password-reset/confirm", {"email": email, "code": "000000", "new_password": "StrongPass!123"})
            second = self.post("/api/auth/verify-email", {"email": email, "code": "000000", "password": "StrongPass!123"})
            third = self.post("/api/auth/password-reset/confirm", {"email": email, "code": "000000", "new_password": "StrongPass!123"})
        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(third.status_code, 429)


class MigrationTests(unittest.TestCase):
    """Runs against a read-only copy of the real DB; the original is never written."""

    def _copy_real_db(self):
        if not REAL_DB.is_file():
            self.skipTest("real projectx.db not present")
        tmp_dir = Path(tempfile.mkdtemp(prefix="px_migration_test_"))
        self.addCleanup(lambda: shutil.rmtree(tmp_dir, ignore_errors=True))
        dst_path = tmp_dir / "copy.db"
        src = sqlite3.connect(f"file:{REAL_DB.as_posix()}?mode=ro", uri=True)
        dst = sqlite3.connect(dst_path)
        try:
            src.backup(dst)
            dst.commit()
        finally:
            src.close()
            dst.close()
        return dst_path

    @staticmethod
    def _table_counts(conn):
        tables = (
            "users",
            "sessions",
            "opportunities",
            "user_opportunity_states",
            "agent_runs",
            "admin_audit",
        )
        return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tables}

    @staticmethod
    def _user_rows_except_new_column(conn):
        columns = [row[1] for row in conn.execute("PRAGMA table_info(users)") if row[1] != "email_verified_at"]
        sql = "SELECT " + ",".join(columns) + " FROM users ORDER BY id"
        return [tuple(row) for row in conn.execute(sql)]

    @staticmethod
    def _index_names(conn):
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}

    def test_copy_upgrade_is_additive_preserves_existing_rows_and_sets_null_verified(self):
        copy_path = self._copy_real_db()
        conn = sqlite3.connect(copy_path)
        self.addCleanup(conn.close)
        if 2 in migrations.applied_versions(conn):
            migrations.rollback_to(conn, 1)
            conn.commit()
        before_counts = self._table_counts(conn)
        before_users = self._user_rows_except_new_column(conn)
        self.assertGreaterEqual(before_counts["users"], 1)
        self.assertNotIn("email_verified_at", {row[1] for row in conn.execute("PRAGMA table_info(users)")})
        self.assertNotIn("auth_otps", {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")})

        applied = migrations.apply_pending(conn)
        conn.commit()
        self.assertIn(2, applied)
        latest = max(version for version, *_ in migrations.MIGRATIONS)
        # Later additive migrations (e.g. connector v3) may also be applied;
        # the auth migration only needs to keep its own guarantees.
        self.assertEqual(migrations.applied_versions(conn), list(range(1, latest + 1)))
        self.assertEqual(self._table_counts(conn), before_counts)
        self.assertEqual(self._user_rows_except_new_column(conn), before_users)
        user_cols = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        self.assertIn("email_verified_at", user_cols)
        verified_rows = conn.execute("SELECT COUNT(*) FROM users WHERE email_verified_at IS NOT NULL").fetchone()[0]
        self.assertEqual(verified_rows, 0)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("auth_otps", tables)
        indexes = self._index_names(conn)
        for name in (
            "idx_auth_otps_user_purpose",
            "idx_auth_otps_expires",
            "idx_sessions_user_id",
            "idx_sessions_expires_at",
        ):
            self.assertIn(name, indexes)
        otp_cols = [row[1] for row in conn.execute("PRAGMA table_info(auth_otps)")]
        self.assertEqual(
            otp_cols,
            [
                "id",
                "user_id",
                "email",
                "purpose",
                "code_hash",
                "expires_at",
                "attempts",
                "max_attempts",
                "consumed_at",
                "invalidated_at",
                "created_at",
            ],
        )
        # Applying again is idempotent.
        self.assertEqual(migrations.apply_pending(conn), [])

    def test_copy_rollback_to_v1_preserves_data_and_can_reapply(self):
        copy_path = self._copy_real_db()
        conn = sqlite3.connect(copy_path)
        self.addCleanup(conn.close)
        latest = max(version for version, *_ in migrations.MIGRATIONS)
        expected_versions = list(range(1, latest + 1))
        if latest not in migrations.applied_versions(conn):
            migrations.apply_pending(conn)
            conn.commit()
        self.assertEqual(migrations.applied_versions(conn), expected_versions)
        before_counts = self._table_counts(conn)
        before_users = self._user_rows_except_new_column(conn)

        undone = migrations.rollback_to(conn, 1)
        conn.commit()
        self.assertEqual(undone, list(reversed(expected_versions[1:])))
        self.assertEqual(migrations.applied_versions(conn), [1])
        self.assertNotIn("email_verified_at", {row[1] for row in conn.execute("PRAGMA table_info(users)")})
        self.assertNotIn("auth_otps", {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")})
        indexes = self._index_names(conn)
        for name in (
            "idx_auth_otps_user_purpose",
            "idx_auth_otps_expires",
            "idx_sessions_user_id",
            "idx_sessions_expires_at",
        ):
            self.assertNotIn(name, indexes)
        self.assertEqual(self._table_counts(conn), before_counts)
        self.assertEqual(self._user_rows_except_new_column(conn), before_users)

        reapplied = migrations.apply_pending(conn)
        conn.commit()
        self.assertEqual(reapplied, expected_versions[1:])
        self.assertEqual(migrations.applied_versions(conn), expected_versions)
        self.assertEqual(self._table_counts(conn), before_counts)
        self.assertEqual(self._user_rows_except_new_column(conn), before_users)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM users WHERE email_verified_at IS NOT NULL").fetchone()[0], 0)


class FrontendContractTests(unittest.TestCase):
    def test_auth_modal_restores_google_identity_services_and_keeps_memory_only(self):
        source = (REPO_ROOT / "src" / "components" / "AuthModal.jsx").read_text(encoding="utf-8")
        self.assertNotIn("sessionStorage", source)
        self.assertIsNone(re.search(r"localStorage\s*\.", source))
        for endpoint in (
            "/api/auth/register",
            "/api/auth/verify-email",
            "/api/auth/verify-email/resend",
            "/api/auth/password-reset/request",
            "/api/auth/password-reset/confirm",
            "/api/auth/google",
        ):
            self.assertIn(endpoint, source)
        self.assertIn("forgot", source)
        self.assertIn("reset", source)
        self.assertIn("VITE_GOOGLE_CLIENT_ID", source)
        self.assertIn("accounts.id.initialize", source)
        self.assertIn("accounts.id.renderButton", source)
        self.assertIn("px-auth__google", source)

    def test_settings_page_restores_google_reauth_and_keeps_email_reset_path(self):
        source = (REPO_ROOT / "src" / "pages" / "SettingsPage.jsx").read_text(encoding="utf-8")
        self.assertIn("VITE_GOOGLE_CLIENT_ID", source)
        self.assertIn("google_credential", source)
        self.assertIn("accounts.id.renderButton", source)
        self.assertIn("openAuth('forgot')", source)
        self.assertIn("تعیین رمز با کد ایمیل", source)

    def test_index_html_loads_google_gis_script(self):
        source = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("https://accounts.google.com/gsi/client", source)

    def test_requirements_declare_google_auth_for_signature_verification(self):
        source = (BACKEND_DIR / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("google-auth", source)
        self.assertIn("requests", source)

    def test_api_401_suppression_covers_new_auth_endpoints(self):
        source = (REPO_ROOT / "src" / "lib" / "api.js").read_text(encoding="utf-8")
        for endpoint in (
            "/api/auth/verify-email",
            "/api/auth/verify-email/resend",
            "/api/auth/password-reset/request",
            "/api/auth/password-reset/confirm",
        ):
            self.assertIn(f"'{endpoint}'", source)

    def test_env_example_documents_smtp_and_otp_with_empty_secrets(self):
        source = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
        for name in (
            "PROJECTX_SMTP_HOST=",
            "PROJECTX_SMTP_PORT=587",
            "PROJECTX_SMTP_USERNAME=",
            "PROJECTX_SMTP_PASSWORD=",
            "PROJECTX_SMTP_FROM=",
            "PROJECTX_SMTP_FROM_NAME=ProjectX",
            "PROJECTX_SMTP_STARTTLS=required",
            "PROJECTX_SMTP_SSL=0",
            "PROJECTX_SMTP_TIMEOUT=10",
            "PROJECTX_OTP_SECRET=",
            "PROJECTX_OTP_TTL_SECONDS=600",
            "PROJECTX_OTP_MAX_ATTEMPTS=5",
            "PROJECTX_OTP_RESEND_COOLDOWN_SECONDS=60",
            "PROJECTX_OTP_MAX_SENDS=5",
            "PROJECTX_OTP_SEND_WINDOW_SECONDS=3600",
        ):
            self.assertIn(name, source)
        for line in source.splitlines():
            if line.startswith(("PROJECTX_SMTP_PASSWORD=", "PROJECTX_OTP_SECRET=")):
                self.assertEqual(line.split("=", 1)[1], "")


if __name__ == "__main__":
    unittest.main()
