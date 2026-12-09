from contextlib import redirect_stdout
from dataclasses import replace as replace_metadata
from datetime import datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import re
import unittest

from config.settings import Settings
from snapsync.actions.fix_audit_issues import run_audit_issue_fix
from snapsync.metadata import Metadata
from snapsync.util.console import RESET, YELLOW


class FixAuditIssuesTests(unittest.TestCase):
    def test_custom_timezone_applies_to_all_scanned_files(self):
        for dry_run, confirmation in [(False, "yes"), (True, "yes"), (False, "no")]:
            with self.subTest(dry_run=dry_run, confirmation=confirmation), TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                files = [root / "matching.JPG", root / "missing.JPG", root / "different.JPG"]
                for photo in files:
                    photo.write_bytes(b"photo")
                capture_time = datetime(2026, 7, 1, 10, 0, 0)
                metadata_by_path = {
                    photo: Metadata(
                        selected_datetime=capture_time,
                        timestamp_field="DateTimeOriginal",
                        device_name="iPhone",
                        quality="metadata",
                        timezone_offset=offset,
                    )
                    for photo, offset in zip(files, ["+03:00", None, "-04:00"])
                }
                output = StringIO()
                with (
                    patch("snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback", return_value=metadata_by_path),
                    patch("sys.stdin.isatty", return_value=True),
                    patch("builtins.input", side_effect=["3", "4", "", "+05:30", "1", confirmation]),
                    patch("snapsync.actions.fix_audit_issues_prompts.write_timezone_offset") as write,
                    patch("snapsync.actions.fix_audit_issues_prompts.verify_timezone_offset") as verify,
                    redirect_stdout(output),
                ):
                    result = run_audit_issue_fix(root, _settings(root, dry_run=dry_run))
                self.assertEqual(result, 0)
                expected_count = 3 if not dry_run and confirmation == "yes" else 0
                self.assertEqual(write.call_count, expected_count)
                self.assertEqual(verify.call_count, expected_count)
                self.assertEqual({call.args[0] for call in write.call_args_list}, set(files) if expected_count else set())
                for call in write.call_args_list:
                    self.assertEqual(call.args[1], "+05:30")
                self.assertIn("Recorded date and clock time stay unchanged", output.getvalue())

    def test_custom_timezone_filters_current_offset_without_changing_capture_time(self):
        for current_offset, expected_result, expected_count in [
            ("+02:00", 0, 1), ("+09:00", 0, 0), ("invalid", 1, 0),
        ]:
            with self.subTest(current_offset=current_offset), TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                files = [root / name for name in ["match.JPG", "already.JPG", "missing.JPG"]]
                capture_time = datetime(2025, 12, 18, 12, 47, 41)
                metadata_by_path = {}
                for photo, offset in zip(files, ["+02:00", "+01:00", None]):
                    photo.write_bytes(b"photo")
                    metadata_by_path[photo] = Metadata(
                        selected_datetime=capture_time, timestamp_field="DateTimeOriginal",
                        device_name="Canon EOS M50", quality="metadata", timezone_offset=offset,
                    )
                output = StringIO()
                settings = _settings(root, dry_run=False)
                with (
                    patch("snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback", return_value=metadata_by_path),
                    patch("sys.stdin.isatty", return_value=True),
                    patch("builtins.input", side_effect=["3", "4", current_offset, "+01:00", "1", "yes"]),
                    patch("snapsync.actions.fix_audit_issues_prompts.write_timezone_offset") as write,
                    patch("snapsync.actions.fix_audit_issues_prompts.verify_timezone_offset") as verify,
                    patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write_datetime,
                    redirect_stdout(output),
                ):
                    self.assertEqual(run_audit_issue_fix(root, settings), expected_result)
                self.assertEqual(write.call_count, expected_count)
                self.assertEqual(verify.call_count, expected_count)
                write_datetime.assert_not_called()
                if expected_count:
                    write.assert_called_once_with(files[0], "+01:00", settings)
                    verify.assert_called_once_with(files[0], "+01:00", settings)
                    self.assertIn("12:47:41", output.getvalue())
                    self.assertNotIn("already.JPG", output.getvalue())
                    self.assertNotIn("missing.JPG", output.getvalue())

    def test_custom_timezone_adjusts_capture_time_and_date_after_confirmation(self):
        for dry_run, confirmation, hour in [
            (dry_run, confirmation, hour)
            for dry_run, confirmation in [(False, "yes"), (True, "yes"), (False, "no")]
            for hour in [0, 16]
        ]:
            with self.subTest(dry_run=dry_run, confirmation=confirmation, hour=hour), TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                photo = root / "match.JPG"
                other = root / "other.JPG"
                for file in [photo, other]:
                    file.write_bytes(b"photo")
                metadata = Metadata(
                    selected_datetime=datetime(2025, 12, 18, hour, 30),
                    timestamp_field="DateTimeOriginal", device_name="Canon",
                    quality="metadata", timezone_offset="+02:00",
                )
                expected = datetime(2025, 12, 17, 23, 30) if hour == 0 else datetime(2025, 12, 18, 15, 30)
                output = StringIO()
                settings = _settings(root, dry_run=dry_run)
                with (
                    patch("snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                          return_value={photo: metadata, other: replace_metadata(metadata, timezone_offset="+01:00")}),
                    patch("sys.stdin.isatty", return_value=True),
                    patch("builtins.input", side_effect=["3", "4", "+02:00", "+01:00", "2", confirmation]),
                    patch("snapsync.actions.fix_audit_issues_prompts.write_timezone_offset") as write_offset,
                    patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write,
                    patch("snapsync.actions.fix_audit_issues_prompts.verify_datetime") as verify,
                    redirect_stdout(output),
                ):
                    self.assertEqual(run_audit_issue_fix(root, settings), 0)
                write_offset.assert_not_called()
                if not dry_run and confirmation == "yes":
                    write.assert_called_once_with(photo, expected, "+01:00", settings)
                    verify.assert_called_once_with(photo, expected, "+01:00", settings)
                else:
                    write.assert_not_called()
                    verify.assert_not_called()
                if confirmation == "yes":
                    result = output.getvalue().split(
                        "Dry Run Timezone Offset Preview" if dry_run else "Updated Timezone Offsets"
                    )[-1]
                    self.assertIn(_yellow(expected.strftime("%H:%M:%S")), result)
                    self.assertIn(_yellow("+01:00"), result)
                    date = expected.strftime("%d-%m-%Y")
                    if hour == 0:
                        self.assertIn(_yellow(date), result)
                    else:
                        self.assertIn(date, result)
                        self.assertNotIn(_yellow(date), result)
                self.assertNotIn("other.JPG", output.getvalue())

    def test_custom_timezone_cannot_adjust_time_without_current_offset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "missing.JPG"
            photo.write_bytes(b"photo")
            metadata = Metadata(
                selected_datetime=datetime(2025, 12, 18, 12),
                timestamp_field="DateTimeOriginal", device_name="Canon",
                quality="metadata", timezone_offset=None,
            )
            with (
                patch("snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback", return_value={photo: metadata}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "4", "", "+01:00", "2"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write,
                patch("snapsync.actions.fix_audit_issues_prompts.write_timezone_offset") as write_offset,
                redirect_stdout(StringIO()),
            ):
                self.assertEqual(run_audit_issue_fix(root, _settings(root, dry_run=False)), 1)
            write.assert_not_called()
            write_offset.assert_not_called()

    def test_custom_timezone_available_without_audit_issues(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "photo.JPG"
            photo.write_bytes(b"photo")
            metadata = Metadata(
                selected_datetime=datetime(2026, 7, 1, 10, 0, 0),
                timestamp_field="DateTimeOriginal", device_name="iPhone",
                quality="metadata", timezone_offset="+03:00",
            )
            with (
                patch("snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback", return_value={photo: metadata}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "4", "", "+05:30", "1", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_timezone_offset") as write,
                patch("snapsync.actions.fix_audit_issues_prompts.verify_timezone_offset"),
                redirect_stdout(StringIO()),
            ):
                settings = _settings(root, dry_run=False)
                self.assertEqual(run_audit_issue_fix(root, settings), 0)
            write.assert_called_once_with(photo, "+05:30", settings)

    def test_custom_timezone_rejects_invalid_offset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "photo.JPG"
            photo.write_bytes(b"photo")
            with (
                patch("snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback", return_value={photo: _metadata_with_timezone_issue(datetime(2026, 7, 1))}),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "4", "", "+25:00"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_timezone_offset") as write,
                redirect_stdout(StringIO()),
            ):
                self.assertEqual(run_audit_issue_fix(root, _settings(root, dry_run=False)), 1)
            write.assert_not_called()

    def test_fixes_timezone_offsets_after_confirmation(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "IMG_2026.JPG"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                photo: Metadata(
                    selected_datetime=datetime(2026, 4, 19, 10, 38, 13),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS M50",
                    quality="metadata",
                    timezone_offset="+02:00",
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "3", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=Metadata(
                        selected_datetime=datetime(2026, 4, 19, 10, 38, 13),
                        timestamp_field="DateTimeOriginal",
                        device_name="Canon EOS M50",
                        quality="metadata",
                        timezone_offset="+03:00",
                    ),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-OffsetTimeOriginal=+03:00",
                    "-OffsetTime=+03:00",
                    "-OffsetTimeDigitized=+03:00",
                    str(photo),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            text = output.getvalue()
            plain_text = _strip_colors(text)
            self.assertIn("snapsync > Fix audit issues", text)
            self.assertIn("3 Fix timezone mismatch or missing offset 1 file", _compact(plain_text))
            self.assertIn("i.\033[0m Choose timezone offset fix mode:", text)
            self.assertIn("1. Set only files with offset (none) to Helsinki timezone for each file date", text)
            self.assertIn("2. Set only files with offset (none) to a custom offset", text)
            self.assertIn("3. Change all timezone audit matches to Helsinki timezone", text)
            self.assertIn("ii.\033[0m Review timezone rules and preview:", text)
            self.assertIn("Rules", plain_text)
            self.assertIn("Timezone baseline  Europe/Helsinki", plain_text)
            self.assertIn(
                "\033[90mHelsinki 2026: \033[0m+03:00 from 29-03-2026, +02:00 from 25-10-2026",
                text,
            )
            self.assertIn(
                "Timestamp priority  DateTimeOriginal > CreateDate > MediaCreateDate > TrackCreateDate > FileModifyDate > FileCreateDate",
                plain_text,
            )
            self.assertIn(
                "IMG_2026.JPG 19-04-2026 10:38:13 Canon EOS M50 +02:00 +03:00 update offset",
                _compact(_strip_colors(text)),
            )
            self.assertIn("iii.\033[0m Type yes to write timezone metadata:", text)
            self.assertIn("Updated Timezone Offsets", _strip_colors(text))
            self.assertIn(
                "IMG_2026.JPG 19-04-2026 10:38:13 DateTimeOriginal +03:00 Canon EOS M50",
                _compact(_strip_colors(text)),
            )
            self.assertIn("\033[31m+02:00\033[0m", text)
            self.assertIn("\033[32m+03:00\033[0m", text)
            self.assertIn("\033[33m+03:00\033[0m", text)

    def test_fixes_missing_video_timezone_with_creation_date_and_verifies_readback(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / "clip.mp4"
            video.write_bytes(b"video")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                video: Metadata(
                    selected_datetime=datetime(2026, 5, 17, 12, 15, 45),
                    timestamp_field="CreateDate",
                    device_name="UnknownDevice",
                    quality="metadata",
                    timezone_offset=None,
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "1", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    side_effect=[
                        metadata_by_path[video],
                        Metadata(
                            selected_datetime=datetime(2026, 5, 17, 12, 15, 45),
                            timestamp_field="CreateDate",
                            device_name="UnknownDevice",
                            quality="metadata",
                            timezone_offset="+03:00",
                            timezone_field="CreationDate",
                        ),
                    ],
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-OffsetTimeOriginal=+03:00",
                    "-OffsetTime=+03:00",
                    "-OffsetTimeDigitized=+03:00",
                    "-Keys:CreationDate=2026:05:17 12:15:45+03:00",
                    str(video),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn(
                "clip.mp4 17-05-2026 12:15:45 CreateDate +03:00 UnknownDevice",
                _compact(_strip_colors(output.getvalue())),
            )

    def test_fixes_finder_created_date_after_confirmation(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "finder-wrong.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                photo: Metadata(
                    selected_datetime=datetime(2026, 8, 26, 11, 33, 3),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS 700D",
                    quality="metadata",
                    timezone_offset="+05:30",
                    file_create_datetime=datetime(2026, 7, 26, 11, 33, 4),
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["5", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=replace_metadata(
                        metadata_by_path[photo],
                        file_create_datetime=datetime(2026, 8, 26, 11, 33, 3),
                    ),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-FileCreateDate=2026:08:26 11:33:03",
                    str(photo),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            text = output.getvalue()
            compact_text = _compact(_strip_colors(text))
            self.assertIn("5 Fix Finder created date 1 file", compact_text)
            self.assertIn("Finder Created Date Fix", text)
            self.assertIn(
                "finder-wrong.jpg 26-08-2026 11:33:03 DateTimeOriginal 26-07-2026 11:33:04 26-08-2026 11:33:03",
                compact_text,
            )
            self.assertIn("Updated Finder Created Dates", text)
            self.assertIn(
                "finder-wrong.jpg 26-08-2026 11:33:03 DateTimeOriginal 26-08-2026 11:33:03 +05:30 Canon EOS 700D",
                compact_text,
            )

    def test_finder_created_date_fix_ignores_matching_and_missing_file_create_dates(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            wrong = root / "wrong.jpg"
            right = root / "right.jpg"
            missing = root / "missing.jpg"
            for path in (wrong, right, missing):
                path.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {
                wrong: Metadata(
                    selected_datetime=datetime(2026, 8, 26, 11, 33, 3),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS 700D",
                    quality="metadata",
                    timezone_offset="+05:30",
                    file_create_datetime=datetime(2026, 7, 26, 11, 33, 4),
                ),
                right: Metadata(
                    selected_datetime=datetime(2026, 8, 26, 11, 33, 4),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS 700D",
                    quality="metadata",
                    timezone_offset="+05:30",
                    file_create_datetime=datetime(2026, 8, 26, 11, 33, 4),
                ),
                missing: Metadata(
                    selected_datetime=datetime(2026, 8, 26, 11, 33, 5),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS 700D",
                    quality="metadata",
                    timezone_offset="+05:30",
                    file_create_datetime=None,
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["5", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_file_create_date") as write_file_create_date,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            write_file_create_date.assert_not_called()
            text = output.getvalue()
            compact_text = _compact(_strip_colors(text))
            self.assertIn("5 Fix Finder created date 1 file", compact_text)
            self.assertIn("wrong.jpg", text)
            self.assertNotIn("right.jpg", text)
            self.assertNotIn("missing.jpg", text)

    def test_timezone_fix_missing_only_leaves_existing_offsets_unchanged(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            missing = root / "missing.jpg"
            existing = root / "india.jpg"
            missing.write_bytes(b"missing")
            existing.write_bytes(b"existing")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                missing: Metadata(
                    selected_datetime=datetime(2026, 7, 13, 15, 58, 0),
                    timestamp_field="DateTimeOriginal",
                    device_name="iPhone 13 Pro",
                    quality="metadata",
                    timezone_offset=None,
                ),
                existing: Metadata(
                    selected_datetime=datetime(2026, 7, 13, 13, 24, 38),
                    timestamp_field="DateTimeOriginal",
                    device_name="iPhone 13 Pro",
                    quality="metadata",
                    timezone_offset="+05:30",
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "1", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=replace_metadata(metadata_by_path[missing], timezone_offset="+03:00"),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-1], str(missing))
            text = output.getvalue()
            self.assertIn(
                "missing.jpg 13-07-2026 15:58:00 DateTimeOriginal +03:00 iPhone 13 Pro",
                _compact(_strip_colors(text)),
            )
            self.assertNotIn("india.jpg 13-07-2026", _compact(_strip_colors(text)).split("Updated Timezone Offsets")[-1])

    def test_timezone_fix_missing_only_can_use_custom_offset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "missing.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                photo: Metadata(
                    selected_datetime=datetime(2026, 7, 13, 15, 58, 0),
                    timestamp_field="DateTimeOriginal",
                    device_name="iPhone 13 Pro",
                    quality="metadata",
                    timezone_offset=None,
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "2", "+05:30", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=replace_metadata(metadata_by_path[photo], timezone_offset="+05:30"),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            self.assertIn("-OffsetTimeOriginal=+05:30", run.call_args.args[0])
            text = output.getvalue()
            self.assertIn("iii.\033[0m Review timezone rules and preview:", text)
            self.assertIn("iv.\033[0m Type yes to write timezone metadata:", text)
            self.assertIn(
                "missing.jpg 13-07-2026 15:58:00 DateTimeOriginal +05:30 iPhone 13 Pro",
                _compact(_strip_colors(text)),
            )
            self.assertIn("\033[33m+05:30\033[0m", text)

    def test_reports_error_when_timezone_write_does_not_read_back(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "IMG_2026.JPG"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                photo: Metadata(
                    selected_datetime=datetime(2026, 4, 19, 10, 38, 13),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS M50",
                    quality="metadata",
                    timezone_offset="+02:00",
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "3", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run"),
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=metadata_by_path[photo],
                ),
                patch("snapsync.actions.fix_audit_issues_prompts.logger.error") as error,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 1)
            self.assertNotIn("Updated IMG_2026.JPG", output.getvalue())
            error.assert_called_once()

    def test_timezone_fix_respects_dry_run(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "IMG_2026.JPG"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {
                photo: Metadata(
                    selected_datetime=datetime(2026, 4, 19, 10, 38, 13),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS M50",
                    quality="metadata",
                    timezone_offset=None,
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "1", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_not_called()
            text = output.getvalue()
            self.assertIn("No metadata will be written.", text)
            self.assertIn("\033[31m(none)\033[0m", text)
            self.assertIn("Dry Run Timezone Offset Preview", _strip_colors(text))
            self.assertIn(
                "IMG_2026.JPG 19-04-2026 10:38:13 DateTimeOriginal +03:00 Canon EOS M50",
                _compact(_strip_colors(text)),
            )
            self.assertIn("\033[33m+03:00\033[0m", text)

    def test_timezone_fix_preview_orders_by_date_time_then_filename(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            later = root / "A_later.jpg"
            early_b = root / "B_same_time.jpg"
            early_a = root / "A_same_time.jpg"
            for path in (later, early_b, early_a):
                path.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {
                later: _metadata_with_timezone_issue(datetime(2026, 5, 6, 8, 0, 0)),
                early_b: _metadata_with_timezone_issue(datetime(2026, 5, 5, 8, 0, 0)),
                early_a: _metadata_with_timezone_issue(datetime(2026, 5, 5, 8, 0, 0)),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "3", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            text = output.getvalue()
            self.assertEqual(exit_code, 0)
            run.assert_not_called()
            self.assertLess(text.index("A_same_time.jpg"), text.index("B_same_time.jpg"))
            self.assertLess(text.index("B_same_time.jpg"), text.index("A_later.jpg"))
            self.assertIn("Fingerprint", _strip_colors(text))

    def test_timezone_fix_preview_groups_files_by_date(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = root / "first.jpg"
            second = root / "second.jpg"
            third = root / "third.jpg"
            for path in (first, second, third):
                path.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {
                first: _metadata_with_timezone_issue(datetime(2026, 5, 5, 12, 0, 0)),
                second: _metadata_with_timezone_issue(datetime(2026, 5, 5, 13, 0, 0)),
                third: _metadata_with_timezone_issue(datetime(2026, 5, 6, 12, 0, 0)),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["3", "3", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run"),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            lines = _strip_colors(output.getvalue()).splitlines()
            header_index = next(index for index, line in enumerate(lines) if line.startswith("Filename"))
            first_index = next(index for index, line in enumerate(lines) if line.startswith("first.jpg"))
            second_index = next(index for index, line in enumerate(lines) if line.startswith("second.jpg"))
            third_index = next(index for index, line in enumerate(lines) if line.startswith("third.jpg"))
            divider_indexes = [
                index
                for index, line in enumerate(lines)
                if set(line) == {"─"} and len(line) == len(lines[header_index])
            ]
            self.assertLess(first_index, second_index)
            self.assertLess(second_index, third_index)

    def test_fixes_unknown_devices_per_file_and_exits(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = root / "first.jpg"
            second = root / "second.jpg"
            first.write_bytes(b"photo")
            second.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                first: _unknown_device_metadata(),
                second: _unknown_device_metadata(),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["4", "b", "Canon EOS M50", ""]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-Model=Canon EOS M50",
                    str(first),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            text = output.getvalue()
            plain_text = _strip_colors(text)
            self.assertIn("i.\033[0m Review file:", text)
            compact_text = _compact(plain_text)
            self.assertIn("File Date Time Taken From Offset Current Device", compact_text)
            self.assertIn("(Capture Date Time)", compact_text)
            self.assertIn("first.jpg 05-01-2026 12:00:00 DateTimeOriginal +02:00 UnknownDevice", compact_text)
            self.assertIn("ii.\033[0m Choose device value:", text)
            self.assertIn("iii.\033[0m Device name:", text)
            self.assertIn("Set Model first.jpg: Canon EOS M50", text)
            self.assertIn("Skipped second.jpg", text)
            self.assertNotIn("Timezone Offset Fix Preview", text)

    def test_unknown_device_fix_orders_files_by_date_time_then_filename(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            later = root / "A_later.jpg"
            early_b = root / "B_same_time.jpg"
            early_a = root / "A_same_time.jpg"
            for path in (later, early_b, early_a):
                path.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {
                later: _unknown_device_metadata_at(datetime(2026, 5, 6, 8, 0, 0)),
                early_b: _unknown_device_metadata_at(datetime(2026, 5, 5, 8, 0, 0)),
                early_a: _unknown_device_metadata_at(datetime(2026, 5, 5, 8, 0, 0)),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["4", "", "", ""]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            text = output.getvalue()
            self.assertEqual(exit_code, 0)
            run.assert_not_called()
            self.assertLess(text.index("A_same_time.jpg"), text.index("B_same_time.jpg"))
            self.assertLess(text.index("B_same_time.jpg"), text.index("A_later.jpg"))

    def test_unknown_device_fix_can_use_whatsapp_shortcut(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "shared.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                photo: _unknown_device_metadata(),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["4", "a"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-Model=WhatsApp",
                    str(photo),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            text = output.getvalue()
            self.assertIn("i.\033[0m Review file:", text)
            self.assertIn("ii.\033[0m Choose device value:", text)
            self.assertIn("a. WhatsApp", text)
            self.assertIn("b. Type the device name", text)
            self.assertIn("Set Model shared.jpg: WhatsApp", text)

    def test_manual_fix_can_update_one_file_device(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "Leya-Skiing-2.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["6", "Leya-Skiing-2.jpg", "d", "b", "Canon EOS M50", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=Metadata(
                        selected_datetime=datetime(2026, 1, 5, 12, 0, 0),
                        timestamp_field="DateTimeOriginal",
                        device_name="Canon EOS M50",
                        quality="metadata",
                        timezone_offset="+02:00",
                    ),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-Model=Canon EOS M50",
                    str(photo),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            text = output.getvalue()
            plain_text = _strip_colors(text)
            self.assertIn("i.\033[0m Enter filename:", text)
            compact_text = _compact(plain_text)
            self.assertIn("File Date Time Taken From Offset Device", compact_text)
            self.assertIn("(Capture Date Time)", compact_text)
            self.assertIn("Leya-Skiing-2.jpg 05-01-2026 12:00:00 DateTimeOriginal +02:00 UnknownDevice", compact_text)
            self.assertIn("ii.\033[0m Choose what to change:", text)
            self.assertIn("iii.\033[0m Choose device value:", text)
            self.assertIn("iv.\033[0m Device name:", text)
            self.assertIn("v.\033[0m Type yes to write metadata:", text)
            self.assertIn("Updated Metadata", text)
            self.assertIn(
                "Leya-Skiing-2.jpg 05-01-2026 12:00:00 DateTimeOriginal +02:00 Canon EOS M50",
                compact_text,
            )
            self.assertIn(_yellow("Canon EOS M50"), text)

    def test_manual_fix_can_update_one_file_offset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "Leya-Skiing-2.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["6", "Leya-Skiing-2.jpg", "c", "+03:00", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=Metadata(
                        selected_datetime=datetime(2026, 1, 5, 12, 0, 0),
                        timestamp_field="DateTimeOriginal",
                        device_name="UnknownDevice",
                        quality="metadata",
                        timezone_offset="+03:00",
                    ),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once()
            compact_text = _compact(_strip_colors(output.getvalue()))
            self.assertIn("Updated Metadata", output.getvalue())
            self.assertIn("Filename Date Time Taken From Offset Device", compact_text)
            self.assertIn("(Capture Date Time)", compact_text)
            self.assertIn(
                "Leya-Skiing-2.jpg 05-01-2026 12:00:00 DateTimeOriginal +03:00 UnknownDevice",
                compact_text,
            )
            self.assertIn(_yellow("+03:00"), output.getvalue())

    def test_manual_fix_can_update_one_file_date(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "Leya-Skiing-2.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["6", "Leya-Skiing-2.jpg", "a", "06-02-2026", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=Metadata(
                        selected_datetime=datetime(2026, 2, 6, 12, 0, 0),
                        timestamp_field="DateTimeOriginal",
                        device_name="UnknownDevice",
                        quality="metadata",
                        timezone_offset="+02:00",
                    ),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-DateTimeOriginal=2026:02:06 12:00:00",
                    "-CreateDate=2026:02:06 12:00:00",
                    "-OffsetTimeOriginal=+02:00",
                    "-OffsetTime=+02:00",
                    "-OffsetTimeDigitized=+02:00",
                    str(photo),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn(
                "Will change Leya-Skiing-2.jpg: 05-01-2026 12:00:00 -> 06-02-2026 12:00:00",
                output.getvalue(),
            )
            compact_text = _compact(_strip_colors(output.getvalue()))
            self.assertIn("Updated Metadata", output.getvalue())
            self.assertIn("Filename Date Time Taken From Offset Device", compact_text)
            self.assertIn("(Capture Date Time)", compact_text)
            self.assertIn(
                "Leya-Skiing-2.jpg 06-02-2026 12:00:00 DateTimeOriginal +02:00 UnknownDevice",
                compact_text,
            )
            text = output.getvalue()
            self.assertIn(_yellow("06-02-2026"), text)
            self.assertIn(_yellow("12:00:00"), text)

    def test_manual_video_date_fix_preserves_existing_offset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / "0871a475-a7c9-4090-bc6e-68c47ca1ff4f.MP4"
            video.write_bytes(b"video")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                video: Metadata(
                    selected_datetime=datetime(2026, 5, 17, 12, 15, 45),
                    timestamp_field="CreateDate",
                    device_name="UnknownDevice",
                    quality="metadata",
                    timezone_offset="+03:00",
                    timezone_field="CreationDate",
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch(
                    "builtins.input",
                    side_effect=["6", "0871a475-a7c9-4090-bc6e-68c47ca1ff4f.MP4", "a", "02-05-2026", "yes"],
                ),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=Metadata(
                        selected_datetime=datetime(2026, 5, 2, 12, 15, 45),
                        timestamp_field="DateTimeOriginal",
                        device_name="UnknownDevice",
                        quality="metadata",
                        timezone_offset="+03:00",
                        timezone_field="OffsetTimeOriginal",
                    ),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-DateTimeOriginal=2026:05:02 12:15:45",
                    "-CreateDate=2026:05:02 12:15:45",
                    "-OffsetTimeOriginal=+03:00",
                    "-OffsetTime=+03:00",
                    "-OffsetTimeDigitized=+03:00",
                    "-Keys:CreationDate=2026:05:02 12:15:45+03:00",
                    str(video),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("Updated Metadata", output.getvalue())
            self.assertIn(
                "0871a475-a7c9-4090-bc6e-68c47ca1ff4f.MP4 02-05-2026 12:15:45 CreateDate +03:00 UnknownDevice",
                _compact(_strip_colors(output.getvalue())),
            )

    def test_manual_video_date_fix_does_not_create_local_machine_offset_when_missing(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / "1911202200134_encoded.mp4"
            video.write_bytes(b"video")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                video: Metadata(
                    selected_datetime=datetime(2022, 11, 21, 2, 0, 34),
                    timestamp_field="FileModifyDate",
                    device_name="UnknownDevice",
                    quality="metadata",
                    timezone_offset=None,
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["6", "1911202200134_encoded.mp4", "a", "19-11-2022", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=Metadata(
                        selected_datetime=datetime(2022, 11, 19, 2, 0, 34),
                        timestamp_field="DateTimeOriginal",
                        device_name="UnknownDevice",
                        quality="metadata",
                        timezone_offset=None,
                    ),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_called_once_with(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-DateTimeOriginal=2022:11:19 02:00:34",
                    "-CreateDate=2022:11:19 02:00:34",
                    str(video),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("Updated Metadata", output.getvalue())
            self.assertIn(
                "1911202200134_encoded.mp4 19-11-2022 02:00:34 FileModifyDate (none) UnknownDevice",
                _compact(_strip_colors(output.getvalue())),
            )

    def test_manual_fix_can_update_one_file_time(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "Leya-Skiing-2.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["6", "Leya-Skiing-2.jpg", "b", "13:14:15", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run"),
                patch(
                    "snapsync.actions.fix_audit_issues_writer.extract_metadata",
                    return_value=Metadata(
                        selected_datetime=datetime(2026, 1, 5, 13, 14, 15),
                        timestamp_field="DateTimeOriginal",
                        device_name="UnknownDevice",
                        quality="metadata",
                        timezone_offset="+02:00",
                    ),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            self.assertIn("Updated Metadata", output.getvalue())
            self.assertIn(
                "Leya-Skiing-2.jpg 05-01-2026 13:14:15 DateTimeOriginal +02:00 UnknownDevice",
                _compact(_strip_colors(output.getvalue())),
            )
            self.assertIn(_yellow("13:14:15"), output.getvalue())

    def test_manual_fix_handles_duplicate_filenames_by_prompting_for_one_match(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first_folder = root / "one"
            second_folder = root / "two"
            first_folder.mkdir()
            second_folder.mkdir()
            first = first_folder / "same.jpg"
            second = second_folder / "same.jpg"
            first.write_bytes(b"photo")
            second.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {
                first: _unknown_device_metadata(),
                second: _unknown_device_metadata(),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["6", "same.jpg", "2", "d", "a", "yes"]),
                patch("snapsync.actions.fix_audit_issues_writer.subprocess.run") as run,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            run.assert_not_called()
            text = output.getvalue()
            self.assertIn("Multiple files found:", text)
            self.assertIn("2 two/same.jpg", _compact(_strip_colors(text)))
            self.assertIn("Dry Run Metadata Preview", text)
            self.assertIn("DRY RUN: no metadata was written.", text)
            self.assertIn(
                "same.jpg 05-01-2026 12:00:00 DateTimeOriginal +02:00 WhatsApp",
                _compact(_strip_colors(text)),
            )

    def test_manual_fix_rejects_invalid_date(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "Leya-Skiing-2.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["6", "Leya-Skiing-2.jpg", "a", "not-a-date"]),
                patch("snapsync.actions.fix_audit_issues_prompts.logger.error") as error,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 1)
            error.assert_called_once()

    def test_bulk_date_fix_previews_change_and_highlights_final_date(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "wrong-day.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["1", "1", "26-08-2026", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write_datetime,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            text = output.getvalue()
            self.assertEqual(exit_code, 0)
            write_datetime.assert_not_called()
            self.assertIn("No metadata will be written.", text)
            self.assertIn("Preview tables show planned values only.", text)
            self.assertIn("DRY RUN: no metadata was written.", text)
            self.assertIn("1 Repair all scanned files", _compact(_strip_colors(text)))
            self.assertIn("snapsync > Fix audit issues > Repair all scanned files > Change date", text)
            compact_text = _compact(_strip_colors(text))
            self.assertIn("Filename Old Date New Date", compact_text)
            self.assertIn("wrong-day.jpg 05-01-2026 26-08-2026", compact_text)
            self.assertIn("\033[31m05-01-2026\033[0m", text)
            self.assertIn("\033[32m26-08-2026\033[0m", text)
            self.assertIn("wrong-day.jpg 26-08-2026 12:00:00 DateTimeOriginal +02:00 UnknownDevice", compact_text)

    def test_bulk_time_fix_previews_change_and_highlights_final_time(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "wrong-time.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["1", "2", "08:09:10", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write_datetime,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            text = output.getvalue()
            self.assertEqual(exit_code, 0)
            write_datetime.assert_not_called()
            self.assertIn("No metadata will be written.", text)
            self.assertIn("DRY RUN: no metadata was written.", text)
            compact_text = _compact(_strip_colors(text))
            self.assertIn("Filename Old Time New Time", compact_text)
            self.assertIn("wrong-time.jpg 12:00:00 08:09:10", compact_text)
            self.assertIn("wrong-time.jpg 05-01-2026 08:09:10 DateTimeOriginal +02:00 UnknownDevice", compact_text)

    def test_bulk_timezone_fix_moves_time_and_highlights_time_and_offset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "wrong-offset.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["1", "3", "+05:30", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write_datetime,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            text = output.getvalue()
            self.assertEqual(exit_code, 0)
            write_datetime.assert_not_called()
            self.assertIn("No metadata will be written.", text)
            self.assertIn("DRY RUN: no metadata was written.", text)
            compact_text = _compact(_strip_colors(text))
            self.assertIn("Filename Old Date/Time New Date/Time Old Offset New Offset", compact_text)
            self.assertIn(
                "wrong-offset.jpg 05-01-2026 12:00:00 05-01-2026 15:30:00 +02:00 +05:30",
                compact_text,
            )
            self.assertIn(
                "wrong-offset.jpg 05-01-2026 15:30:00 DateTimeOriginal +05:30 UnknownDevice",
                compact_text,
            )

    def test_bulk_timezone_fix_reads_metadata_back_in_one_batch_after_writes(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = root / "first.jpg"
            second = root / "second.jpg"
            first.write_bytes(b"photo")
            second.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                first: _unknown_device_metadata(),
                second: _unknown_device_metadata_at(datetime(2026, 1, 5, 12, 1, 0)),
            }
            final_metadata_by_path = {
                path: Metadata(
                    selected_datetime=metadata.selected_datetime.replace(
                        hour=metadata.selected_datetime.hour + 3,
                        minute=metadata.selected_datetime.minute + 30,
                    ),
                    timestamp_field=metadata.timestamp_field,
                    device_name=metadata.device_name,
                    quality=metadata.quality,
                    timezone_offset="+05:30",
                )
                for path, metadata in metadata_by_path.items()
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch(
                    "snapsync.actions.fix_audit_issues_prompts.read_metadata_batch_or_fallback",
                    return_value=final_metadata_by_path,
                ) as readback,
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["1", "3", "+05:30", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write_datetime,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            self.assertEqual(write_datetime.call_count, 2)
            write_datetime.assert_any_call(first, datetime(2026, 1, 5, 15, 30, 0), "+05:30", settings)
            write_datetime.assert_any_call(second, datetime(2026, 1, 5, 15, 31, 0), "+05:30", settings)
            readback.assert_called_once_with([first, second], settings)
            self.assertIn("Updated Metadata", output.getvalue())

    def test_batch_date_repair_changes_matching_date_and_device_only(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            iphone = root / "IMG_7780.heic"
            canon = root / "Canon.jpg"
            iphone.write_bytes(b"photo")
            canon.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {
                iphone: Metadata(
                    selected_datetime=datetime(2026, 7, 26, 9, 41, 37),
                    timestamp_field="DateTimeOriginal",
                    device_name="iPhone 16 Pro",
                    quality="metadata",
                    timezone_offset="+05:30",
                ),
                canon: Metadata(
                    selected_datetime=datetime(2026, 7, 26, 11, 28, 3),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS 700D",
                    quality="metadata",
                    timezone_offset="+05:30",
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["2", "1", "26-07-2026", "26-08-2026", "iPhone", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write_datetime,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            text = output.getvalue()
            self.assertEqual(exit_code, 0)
            write_datetime.assert_not_called()
            self.assertIn("Batch Date Repair Preview", text)
            self.assertIn(
                "IMG_7780.heic 26-07-2026 26-08-2026 09:41:37 +05:30 iPhone 16 Pro",
                _compact(_strip_colors(text)),
            )
            self.assertNotIn("Canon.jpg", text)

    def test_bulk_datetime_timezone_move_shifts_matching_iphone_files_only(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            iphone = root / "IMG_7780.heic"
            canon = root / "2026-08-26_112803_CanonEOS700D_1ac860b024d9.jpg"
            iphone.write_bytes(b"photo")
            canon.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {
                iphone: Metadata(
                    selected_datetime=datetime(2026, 8, 26, 9, 41, 37),
                    timestamp_field="DateTimeOriginal",
                    device_name="iPhone 16 Pro",
                    quality="metadata",
                    timezone_offset="+03:00",
                ),
                canon: Metadata(
                    selected_datetime=datetime(2026, 8, 26, 11, 28, 3),
                    timestamp_field="DateTimeOriginal",
                    device_name="Canon EOS 700D",
                    quality="metadata",
                    timezone_offset="+05:30",
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["2", "3", "+03:00", "+05:30", "iPhone", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write_datetime,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            text = output.getvalue()
            self.assertEqual(exit_code, 0)
            write_datetime.assert_not_called()
            self.assertIn("2 Repair matching audit issues", _compact(_strip_colors(text)))
            self.assertIn("Use this option when you need to fix metadata for only some files in this folder.", text)
            self.assertIn("1. Change date", text)
            self.assertIn("3. Change timezone offset", text)
            self.assertIn("snapsync > Fix audit issues > Repair matching audit issues > Change timezone offset", text)
            self.assertIn(
                "IMG_7780.heic 26-08-2026 09:41:37 26-08-2026 12:11:37 +03:00 +05:30",
                _compact(_strip_colors(text)),
            )
            self.assertNotIn("CanonEOS700D", text)
            self.assertIn(
                "IMG_7780.heic 26-08-2026 12:11:37 DateTimeOriginal +05:30 iPhone 16 Pro",
                _compact(_strip_colors(text)),
            )

    def test_bulk_datetime_timezone_move_writes_shifted_datetime_and_new_offset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            iphone = root / "IMG_7780.heic"
            iphone.write_bytes(b"photo")
            settings = _settings(root, dry_run=False)
            output = StringIO()

            metadata_by_path = {
                iphone: Metadata(
                    selected_datetime=datetime(2026, 8, 26, 9, 41, 37),
                    timestamp_field="DateTimeOriginal",
                    device_name="iPhone 16 Pro",
                    quality="metadata",
                    timezone_offset="+03:00",
                ),
            }
            final_metadata_by_path = {
                iphone: Metadata(
                    selected_datetime=datetime(2026, 8, 26, 12, 11, 37),
                    timestamp_field="DateTimeOriginal",
                    device_name="iPhone 16 Pro",
                    quality="metadata",
                    timezone_offset="+05:30",
                ),
            }

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch(
                    "snapsync.actions.fix_audit_issues_prompts.read_metadata_batch_or_fallback",
                    return_value=final_metadata_by_path,
                ) as readback,
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["2", "3", "+03:00", "+05:30", "iPhone", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_datetime") as write_datetime,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            self.assertEqual(exit_code, 0)
            write_datetime.assert_called_once_with(
                iphone,
                datetime(2026, 8, 26, 12, 11, 37),
                "+05:30",
                settings,
            )
            readback.assert_called_once_with([iphone], settings)
            self.assertIn("Updated Metadata", output.getvalue())

    def test_bulk_device_fix_previews_change_and_highlights_final_device(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "wrong-device.jpg"
            photo.write_bytes(b"photo")
            settings = _settings(root, dry_run=True)
            output = StringIO()

            metadata_by_path = {photo: _unknown_device_metadata()}

            with (
                patch(
                    "snapsync.actions.fix_audit_issues.read_metadata_batch_or_fallback",
                    return_value=metadata_by_path,
                ),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=["1", "4", "b", "Canon EOS R50", "yes"]),
                patch("snapsync.actions.fix_audit_issues_prompts.write_device_model") as write_device_model,
                redirect_stdout(output),
            ):
                exit_code = run_audit_issue_fix(root, settings)

            text = output.getvalue()
            self.assertEqual(exit_code, 0)
            write_device_model.assert_not_called()
            self.assertIn("No metadata will be written.", text)
            self.assertIn("DRY RUN: no metadata was written.", text)
            compact_text = _compact(_strip_colors(text))
            self.assertIn("Filename Old Device New Device", compact_text)
            self.assertIn("wrong-device.jpg UnknownDevice Canon EOS R50", compact_text)
            self.assertIn("wrong-device.jpg 05-01-2026 12:00:00 DateTimeOriginal +02:00 Canon EOS R50", compact_text)


def _unknown_device_metadata() -> Metadata:
    return _unknown_device_metadata_at(datetime(2026, 1, 5, 12, 0, 0))


def _unknown_device_metadata_at(selected_datetime: datetime) -> Metadata:
    return Metadata(
        selected_datetime=selected_datetime,
        timestamp_field="DateTimeOriginal",
        device_name="UnknownDevice",
        quality="metadata",
        timezone_offset="+02:00",
    )


def _metadata_with_timezone_issue(selected_datetime: datetime) -> Metadata:
    return Metadata(
        selected_datetime=selected_datetime,
        timestamp_field="DateTimeOriginal",
        device_name="Canon EOS M50",
        quality="metadata",
        timezone_offset="+02:00",
    )


def _settings(root: Path, *, dry_run: bool) -> Settings:
    return Settings(
        destination_folder=root / "destination",
        dry_run=dry_run,
        log_level="INFO",
        exiftool_path="exiftool",
        filename_prefix="",
        hash_length=12,
        allowed_photo_extensions=frozenset({"jpg", "heic"}),
        allowed_video_extensions=frozenset({"mov", "mp4"}),
        ignored_folders=frozenset(),
    )


def _strip_colors(value: str) -> str:
    return re.sub(r"\033\[[0-9;]*m", "", value)


def _compact(value: str) -> str:
    return re.sub(r"[ \t]+", " ", value)


def _yellow(value: str) -> str:
    return f"{YELLOW}{value}{RESET}"


if __name__ == "__main__":
    unittest.main()
