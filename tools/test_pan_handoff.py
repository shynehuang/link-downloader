"""Step 1 网盘交接的纯离线测试，不启动 Qt、MCP 或 pan-engine。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from testkit import sandbox

sandbox()

from app.ai_assistant import Assistant
from link_agent.pan_handoff import detect, handoff, receive
from link_agent.runtime import Problem, Runtime
from link_agent.store import Store


class PanHandoffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='pan-mcp-step1-'))
        cls.runtime = Runtime(cls.root / 'assistant', cls.root / 'output', ('python',),
                              desktop=cls.root / 'desktop')
        cls.runtime.home.mkdir(parents=True)
        cls.store = Store(cls.runtime)

    def test_supported_shares_and_codes_are_local_only(self):
        links, pan_like = detect('百度分享 https://pan.baidu.com/s/1AbcDEF9，提取码：x9y8')
        self.assertTrue(pan_like)
        self.assertEqual(links[0]['provider'], 'baidu')
        self.assertEqual(links[0]['id'], '1AbcDEF9')
        self.assertEqual(links[0]['pwd'], 'x9y8')
        self.assertNotIn('提取码', links[0])

        links, _ = detect('https://pan.quark.cn/s/AbCdEfGh?pwd=abcd')
        self.assertEqual((links[0]['provider'], links[0]['pwd']), ('quark', 'abcd'))
        self.assertFalse((self.runtime.desktop / 'pan').exists())

    def test_invalid_pan_link_is_rejected_without_redirect(self):
        links, pan_like = detect('https://pan.baidu.com/redirect?to=https://example.com/file')
        self.assertEqual(links, [])
        self.assertTrue(pan_like)
        with self.assertRaises(Problem) as ctx, mock.patch('link_agent.pan_handoff.app_open', return_value=True):
            handoff(self.store, 'https://pan.baidu.com/redirect?to=https://example.com/file')
        self.assertEqual(ctx.exception.code, 'unsupported_pan_link')

    def test_embedded_pan_text_does_not_trigger_handoff(self):
        links, pan_like = detect('https://example.com/?next=https%3A%2F%2Fpan.baidu.com%2Fs%2F1AbcDEF9')
        self.assertEqual(links, [])
        self.assertFalse(pan_like)

        links, pan_like = detect('https://evilpan.baidu.com/s/1AbcDEF9')
        self.assertEqual(links, [])
        self.assertFalse(pan_like)

    def test_plain_media_link_keeps_original_chain(self):
        with mock.patch('link_agent.pan_handoff.app_open') as opened:
            self.assertIsNone(handoff(self.store, 'https://example.com/video.mp4'))
        opened.assert_not_called()

    def test_closed_desktop_does_not_write_handoff(self):
        text = 'https://pan.xunlei.com/s/AbCdEfGh'
        with mock.patch('link_agent.pan_handoff.app_open', return_value=False):
            result = handoff(self.store, text)
        self.assertEqual(result['status'], 'desktop_required')
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pan_handoffs WHERE status='pending'").fetchone()[0], 0)
        self.assertFalse((self.runtime.desktop / 'pan').exists())

    def test_open_desktop_is_idempotent_and_waits_for_user(self):
        text = 'https://pan.quark.cn/s/AbCdEfGh 提取码：abcd'
        with mock.patch('link_agent.pan_handoff.app_open', side_effect=[True, True]):
            first = handoff(self.store, text)
        self.assertEqual(first['status'], 'waiting_user_confirmation')
        self.assertIn('尚未开始下载', first['message'])

        with mock.patch('link_agent.pan_handoff.app_open', return_value=True):
            duplicate = handoff(self.store, text)
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(duplicate['handoff_id'], first['handoff_id'])

        request = Store(self.runtime).take_pan_handoffs()
        self.assertEqual(len(request), 1)
        self.assertEqual(request[0]['links'][0]['pwd'], 'abcd')
        self.assertNotIn('addShareTasks', request[0])
        self.assertEqual(Store(self.runtime).take_pan_handoffs(), [])

    def test_assistant_only_consumes_after_ai_event(self):
        with mock.patch.object(Store, 'take_pan_handoffs', return_value=['request']) as take:
            assistant = Assistant(self.runtime)
            self.assertEqual(assistant.take_pan_handoffs(False), [])
            take.assert_not_called()
            self.assertEqual(assistant.take_pan_handoffs(True), ['request'])
            take.assert_called_once()

    def test_desktop_receiver_uses_native_preview_without_queueing(self):
        class Pan:
            alive = True

        class Receiver:
            pan = Pan()

            def __init__(self):
                self.calls = []

            def _show_from_tray(self):
                self.calls.append('show')

            def _pan_submit_links(self, links):
                self.calls.append(('preview', links))

            def _go(self, page):
                self.calls.append(('page', page))

            def notify(self, message):
                self.calls.append(('notice', message))

        receiver = Receiver()
        links = [{'provider': 'quark', 'id': 'AbCdEfGh', 'url': 'https://pan.quark.cn/s/AbCdEfGh', 'pwd': ''}]
        self.assertTrue(receive(receiver, {'links': links}))
        self.assertEqual(receiver.calls[0:3], ['show', ('preview', links), ('page', 'parse')])
        self.assertNotIn('addShareTasks', receiver.calls)


if __name__ == '__main__':
    unittest.main(verbosity=2)
