"""تست‌های رگرسیون آواتار: مقداردهی اولیه پوشه و ترتیب حذف.

این مجموعه کاملاً آفلاین است:
- به‌جای دیتابیس واقعی پروژه، از فایل SQLite موقت استفاده می‌کند
  (PROJECTX_DB_PATH قبل از واردکردن اپ تنظیم می‌شود).
- پوشه آواتار در هر تست یک مسیر موقت است؛ فایل‌های آپلود واقعی کاربران
  هرگز لمس یا حذف نمی‌شوند.
- هیچ درخواست شبکه، حساب واقعی یا اعتبارنامه لازم نیست؛ اتصال دیتابیس
  در تست‌های شکست، با mock شبیه‌سازی می‌شود.

اجرا (از ریشه مخزن یا از پوشه backend):

    python -m unittest discover -s backend/tests -v
"""
import asyncio
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# دیتابیس موقت باید قبل از واردکردن database/main تنظیم شود.
_TMP_ROOT = Path(tempfile.mkdtemp(prefix="projectx_tests_"))
os.environ.setdefault("PROJECTX_DB_PATH", str(_TMP_ROOT / "test.db"))

import database  # noqa: E402
import main  # noqa: E402
import rate_limit  # noqa: E402
from fastapi import HTTPException, UploadFile  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from PIL import Image  # noqa: E402


def setUpModule():
    database.init_db()
    rate_limit.avatar_upload_limiter.clear()
    rate_limit.avatar_delete_limiter.clear()


def _create_user():
    email = f"{uuid.uuid4().hex[:16]}@test.local"
    conn = database.get_connection()
    try:
        cur = conn.execute(
            "INSERT INTO users (email, name, password_hash) VALUES (?,?,?)",
            (email, "کاربر تست", "pbkdf2_fake_hash"),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _set_avatar_url(user_id, url):
    conn = database.get_connection()
    try:
        conn.execute("UPDATE users SET avatar_url=? WHERE id=?", (url, user_id))
        conn.commit()
    finally:
        conn.close()


def _get_avatar_url(user_id):
    conn = database.get_connection()
    try:
        row = conn.execute("SELECT avatar_url FROM users WHERE id=?", (user_id,)).fetchone()
        return row["avatar_url"]
    finally:
        conn.close()


class CountingUploadFile(UploadFile):
    """UploadFile ای که تعداد بایت‌های خوانده‌شده را می‌شمارد (برای تست خواندن باند)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.bytes_read = 0

    async def read(self, size=-1):
        data = await super().read(size)
        self.bytes_read += len(data)
        return data


class _FailingCommitConnection:
    """کانکشنی که execute را واقعی اجرا می‌کند ولی commit همیشه شکست می‌خورد."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, *args, **kwargs):
        return self._conn.execute(*args, **kwargs)

    def commit(self):
        raise sqlite3.OperationalError("simulated database failure")

    def close(self):
        self._conn.close()


class AvatarTestCase(unittest.TestCase):
    """پایه‌ی تست‌ها: پوشه آواتار موقت و کاربر یکتا برای هر تست."""

    def setUp(self):
        self.avatar_dir = Path(tempfile.mkdtemp(prefix="px_avatars_"))
        patcher = mock.patch.object(main, "AVATAR_DIR", self.avatar_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: shutil.rmtree(self.avatar_dir, ignore_errors=True))
        self.uid = _create_user()
        rate_limit.avatar_upload_limiter.clear()
        rate_limit.avatar_delete_limiter.clear()

    def _upload(self, data, filename="avatar.jpg", user_id=None, counting=False):
        cls = CountingUploadFile if counting else UploadFile
        file_obj = cls(file=io.BytesIO(data), filename=filename)
        return asyncio.run(
            main.upload_avatar(file=file_obj, user={"id": user_id or self.uid}, request=None)
        )


class AvatarDirectoryInitTests(unittest.TestCase):
    """Task: مقداردهی اولیه پوشه آواتار قبل از mount استاتیک."""

    def test_missing_directory_is_created(self):
        target = Path(tempfile.mkdtemp(prefix="px_init_")) / "avatars"
        self.assertFalse(target.exists())
        result = main.ensure_avatar_dir(target)
        self.assertTrue(result.is_dir())
        self.assertEqual(result, target)
        # فراخوانی مجدد روی پوشه موجود نباید خطا بدهد
        main.ensure_avatar_dir(target)

    def test_staticfiles_mounts_after_directory_creation(self):
        # ریشه باگ اصلی: StaticFiles بدون پوشه موجود بالا نمی‌آید.
        target = Path(tempfile.mkdtemp(prefix="px_init_")) / "avatars"
        with self.assertRaises(RuntimeError):
            StaticFiles(directory=str(target))
        main.ensure_avatar_dir(target)
        StaticFiles(directory=str(target))  # نباید خطا بدهد

    def test_app_registers_avatar_mount(self):
        self.assertTrue(main.AVATAR_DIR.is_dir())
        mounted = [getattr(route, "path", None) for route in main.app.routes]
        self.assertIn("/avatars", mounted)

    def test_fresh_clone_without_avatar_dir_starts_backend(self):
        """شبیه‌سازی clone تازه: backend بدون public/avatars باید با موفقیت import شود."""
        clone_root = Path(tempfile.mkdtemp(prefix="px_clone_"))
        self.addCleanup(lambda: shutil.rmtree(clone_root, ignore_errors=True))

        def _ignore(directory, names):
            ignored = {"__pycache__", ".venv", "venv", "tests", "startup_error.txt"}
            return [n for n in names if n in ignored or n.endswith((".db", ".db-shm", ".db-wal"))]

        shutil.copytree(BACKEND_DIR, clone_root / "backend", ignore=_ignore)
        (clone_root / "public").mkdir()  # public بدون avatars — دقیقاً حالت clone تازه
        self.assertFalse((clone_root / "public" / "avatars").exists())

        env = os.environ.copy()
        env["PROJECTX_DB_PATH"] = str(clone_root / "fresh.db")
        env["PYTHONIOENCODING"] = "utf-8"
        code = (
            "import main;"
            "print('AVATAR_DIR_EXISTS=' + str(main.AVATAR_DIR.exists()));"
            "print('MOUNT_OK=' + str(any(getattr(r, 'path', None) == '/avatars' for r in main.app.routes)))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(clone_root / "backend"),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("AVATAR_DIR_EXISTS=True", proc.stdout)
        self.assertIn("MOUNT_OK=True", proc.stdout)
        self.assertTrue((clone_root / "public" / "avatars").is_dir())


class DeleteAvatarTests(AvatarTestCase):
    """Task: ترتیب حذف آواتار — اول دیتابیس، بعد فایل."""

    def _seed_avatar(self):
        filename = f"{self.uid}_old.jpg"
        path = self.avatar_dir / filename
        path.write_bytes(b"old-avatar-bytes")
        _set_avatar_url(self.uid, f"/avatars/{filename}")
        return path

    def test_delete_success(self):
        path = self._seed_avatar()
        result = main.delete_avatar(user={"id": self.uid}, request=None)
        self.assertFalse(path.exists())
        self.assertEqual(_get_avatar_url(self.uid), "")
        self.assertEqual(result["avatar_url"], "")
        self.assertEqual(result["id"], self.uid)

    def test_delete_with_missing_file(self):
        _set_avatar_url(self.uid, "/avatars/does_not_exist.jpg")
        result = main.delete_avatar(user={"id": self.uid}, request=None)
        self.assertEqual(result["avatar_url"], "")
        self.assertEqual(_get_avatar_url(self.uid), "")

    def test_delete_without_avatar(self):
        result = main.delete_avatar(user={"id": self.uid}, request=None)
        self.assertEqual(result["avatar_url"], "")
        self.assertEqual(_get_avatar_url(self.uid), "")

    def test_delete_db_failure_preserves_file_and_record(self):
        path = self._seed_avatar()
        old_url = _get_avatar_url(self.uid)
        real_get = database.get_connection

        def failing_get():
            return _FailingCommitConnection(real_get())

        with mock.patch.object(database, "get_connection", failing_get):
            with self.assertRaises(sqlite3.OperationalError):
                main.delete_avatar(user={"id": self.uid}, request=None)

        # شکست دیتابیس نباید فایل یا رکورد قبلی را از بین ببرد
        self.assertTrue(path.exists())
        self.assertEqual(_get_avatar_url(self.uid), old_url)

    def test_delete_never_removes_file_outside_avatar_dir(self):
        outside_dir = Path(tempfile.mkdtemp(prefix="px_outside_"))
        self.addCleanup(lambda: shutil.rmtree(outside_dir, ignore_errors=True))
        victim = outside_dir / "victim.txt"
        victim.write_bytes(b"must survive")

        for trick in (f"/avatars/../{victim.name}", f"/avatars/../../{victim.name}"):
            with self.subTest(url=trick):
                _set_avatar_url(self.uid, trick)
                result = main.delete_avatar(user={"id": self.uid}, request=None)
                self.assertEqual(result["avatar_url"], "")
                self.assertTrue(victim.exists())
                # رکورد دیتابیس پاک می‌شود ولی هیچ فایلی خارج از پوشه آواتار حذف نمی‌شود
                self.assertEqual(_get_avatar_url(self.uid), "")

    def test_delete_only_removes_own_file_inside_dir(self):
        keep = self.avatar_dir / "other_user_file.jpg"
        keep.write_bytes(b"someone else")
        path = self._seed_avatar()
        main.delete_avatar(user={"id": self.uid}, request=None)
        self.assertFalse(path.exists())
        self.assertTrue(keep.exists())


class UploadAvatarTests(AvatarTestCase):
    """Task: محدودیت حجم و جایگزینی امن هنگام آپلود."""

    def test_oversized_file_rejected_with_bounded_read(self):
        oversized = b"\0" * (main.MAX_AVATAR_SIZE + 7 * 1024 * 1024)  # ~12MB
        file_obj = CountingUploadFile(file=io.BytesIO(oversized), filename="big.jpg")
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(
                main.upload_avatar(file=file_obj, user={"id": self.uid}, request=None)
            )
        self.assertEqual(ctx.exception.status_code, 400)
        # خواندن باید زودتر متوقف شود، نه اینکه کل ۱۲ مگابایت در حافظه بنشیند
        self.assertLessEqual(file_obj.bytes_read, main.MAX_AVATAR_SIZE + 64 * 1024)
        self.assertTrue(file_obj.file.closed)
        self.assertEqual(os.listdir(self.avatar_dir), [])
        self.assertEqual(_get_avatar_url(self.uid), "")

    def test_valid_image_types_accepted_and_replace_safely(self):
        for fmt in ("JPEG", "PNG", "WebP"):
            with self.subTest(format=fmt):
                buffer = io.BytesIO()
                Image.new("RGB", (64, 64), (10, 120, 60)).save(buffer, format=fmt)
                ext = {"JPEG": "jpg", "PNG": "png", "WebP": "webp"}[fmt]

                old_path = self.avatar_dir / f"{self.uid}_old.{ext}"
                old_path.write_bytes(b"old")
                _set_avatar_url(self.uid, f"/avatars/{old_path.name}")

                result = self._upload(buffer.getvalue(), filename=f"new.{ext}")
                new_name = Path(result["avatar_url"]).name
                new_path = self.avatar_dir / new_name
                self.assertTrue(new_path.is_file())
                self.assertEqual(new_path.stat().st_size > 0, True)
                self.assertFalse(old_path.exists())  # جایگزینی امن: قدیمی بعد از کامیت حذف شد
                self.assertEqual(_get_avatar_url(self.uid), f"/avatars/{new_name}")
                self.assertIn("avatar_url", result)
                self.assertIn("email", result)

    def test_fake_mime_and_invalid_content_rejected(self):
        before = set(os.listdir(self.avatar_dir))
        old_url = ""
        for payload, name in ((b"definitely not an image", "fake.jpg"), (b"", "empty.png")):
            with self.subTest(filename=name):
                with self.assertRaises(HTTPException) as ctx:
                    self._upload(payload, filename=name)
                self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(set(os.listdir(self.avatar_dir)), before)
        self.assertEqual(_get_avatar_url(self.uid), old_url)

    def test_unreasonably_small_image_rejected(self):
        buffer = io.BytesIO()
        Image.new("RGB", (5, 5), (1, 2, 3)).save(buffer, format="PNG")
        with self.assertRaises(HTTPException) as ctx:
            self._upload(buffer.getvalue(), filename="tiny.png")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(os.listdir(self.avatar_dir), [])

    def test_upload_db_failure_preserves_old_avatar(self):
        old_path = self.avatar_dir / f"{self.uid}_keep.jpg"
        old_path.write_bytes(b"keep-me")
        old_url = f"/avatars/{old_path.name}"
        _set_avatar_url(self.uid, old_url)

        buffer = io.BytesIO()
        Image.new("RGB", (64, 64), (5, 5, 5)).save(buffer, format="JPEG")
        real_get = database.get_connection

        def failing_get():
            return _FailingCommitConnection(real_get())

        with mock.patch.object(database, "get_connection", failing_get):
            with self.assertRaises(sqlite3.OperationalError):
                self._upload(buffer.getvalue(), filename="new.jpg")

        # فایل قدیمی و رکورد قبلی حفظ می‌شوند و فایل جدید یتیم نمی‌ماند
        self.assertTrue(old_path.exists())
        self.assertEqual(_get_avatar_url(self.uid), old_url)
        leftovers = [f for f in os.listdir(self.avatar_dir) if f != old_path.name]
        self.assertEqual(leftovers, [])

    def test_rate_limit_still_applied_on_upload(self):
        # محدودیت نرخ موجود باید حفظ شده باشد (۱۰ آپلود در ساعت برای هر کاربر)
        buffer = io.BytesIO()
        Image.new("RGB", (64, 64), (7, 7, 7)).save(buffer, format="PNG")
        payload = buffer.getvalue()
        for _ in range(rate_limit.avatar_upload_limiter.limit):
            self._upload(payload, filename="ok.png")
        with self.assertRaises(HTTPException) as ctx:
            self._upload(payload, filename="ok.png")
        self.assertEqual(ctx.exception.status_code, 429)


if __name__ == "__main__":
    unittest.main()
