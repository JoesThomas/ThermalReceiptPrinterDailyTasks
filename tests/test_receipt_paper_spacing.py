"""Verify actual cutter bytes, final-line safety and legacy daily preferences."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from pathlib import Path
import json
import receipt_settings
from escpos.printer import Dummy
from receipt.printer_layout import ContentPrinter
from receipt.capture import RecordingPrinter
from receipt.layout import OrderedPrinter, validate
from receipt_settings import validate_settings


class PaperSpacingTests(TestCase):
    def test_default_cut_leaves_two_blank_lines_and_finishes_last_line(self):
        device = Dummy()
        printer = ContentPrinter(device)
        printer.text('\n  \nFinal footer')
        printer.cut()
        raw = device.output
        self.assertIn(b'Final footer\n\n\n\x1dVA\x00', raw)
        self.assertNotIn(b'\x1bd\x06', raw)  # No library six-line feed.
        self.assertEqual(raw.count(b'\n'), 3)
        printer.text('\n\nNext receipt\n')
        self.assertTrue(device.output.endswith(b'Next receipt\n'))

    def test_empty_or_repeated_cut_does_not_add_blank_paper(self):
        device = Dummy()
        printer = ContentPrinter(device)
        printer.cut()
        self.assertEqual(device.output, b'\x1dVA\x00')
        printer.text('Text\n')
        printer.cut()
        before = device.output
        printer.cut()
        self.assertEqual(device.output, before + b'\x1dVA\x00')

    def test_image_only_receipt_finishes_raster_before_bottom_margin(self):
        from io import BytesIO
        from PIL import Image

        image = BytesIO()
        Image.new("1", (8, 8), 1).save(image, format="PNG")
        image.seek(0)
        device = Dummy()
        printer = ContentPrinter(device)
        printer.image(image)
        printer.cut()
        self.assertTrue(device.output.endswith(b'\n\n\n\x1dVA\x00'))

    def test_partial_only_profile_and_unknown_profile_fallback(self):
        device = Mock()
        device.profile = SimpleNamespace(supports=lambda name: name == 'paperPartCut')
        printer = ContentPrinter(device)
        printer.cut()
        device._raw.assert_called_once_with(b'\x1dVB\x00')
        device.cut.assert_not_called()
        device = Mock()
        device.profile = SimpleNamespace()
        ContentPrinter(device).cut()
        device.cut.assert_called_once_with()
        device._raw.assert_not_called()

    def test_explicit_cut_options_are_preserved(self):
        device = Dummy()
        ContentPrinter(device).cut(mode='PART', feed=True)
        self.assertIn(b'\x1bd\x06', device.output)

    def test_deferred_and_reordered_pages_trim_only_leading_blank_lines(self):
        for reordered in (False, True):
            with self.subTest(reordered=reordered):
                device = Dummy()
                recorder = RecordingPrinter(ContentPrinter(device), defer=True)
                printer = OrderedPrinter(recorder, ['actions','information']) if reordered else recorder
                for name in ('information', 'actions'):
                    if reordered:
                        printer.begin(name)
                    printer.text('\n\n')
                    printer.text(name + '\n\nInside\n')
                    printer.cut()
                if reordered:
                    printer.flush()
                recorder.send()
                self.assertEqual(device.output.count(b'\x1dVA\x00'), 2)
                self.assertEqual(device.output.count(b'\n\n'), 4)  # Internal gap and bottom margin per page.
                self.assertNotIn(b'\x1bd\x06', device.output)

    def test_legacy_daily_detail_is_ignored_and_finance_choice_remains_separate(self):
        for detail in ('compact', 'detailed'):
            layout = validate({'detail': detail, 'paper_saver': True})
            self.assertNotIn('detail', layout)
            raw = {'layout': {'detail': detail}}
            validate_settings(raw)
            with TemporaryDirectory() as folder:
                path = Path(folder) / 'settings.json'
                path.write_text(json.dumps(raw))
                with patch.object(receipt_settings, 'SETTINGS_FILE', path):
                    settings, warning = receipt_settings.settings_state()
                self.assertIsNone(warning)
                self.assertNotIn('detail', settings['layout'])
                self.assertEqual(json.loads(path.read_text()), raw)  # Read-only compatibility.
