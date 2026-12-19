import unittest
from pathlib import Path

SAVE_DRAFT = Path(__file__).resolve().with_name('save_draft.js').read_text(encoding='utf-8')


class SaveDraftJsContractTest(unittest.TestCase):
    def test_retries_only_when_no_save_request_was_sent(self):
        self.assertIn("page.on('request', onReq)", SAVE_DRAFT)
        self.assertIn('const saveRequests = [];', SAVE_DRAFT)
        self.assertIn('!saveRequests.length && !saves.length && clicks < 2', SAVE_DRAFT)

    def test_errno_is_numeric_and_failure_is_limited_to_save_endpoints(self):
        self.assertIn('const isSavePath = (path) => /addWithSchema|editWithSchema/.test(path);', SAVE_DRAFT)
        self.assertIn('Number.isFinite(Number(raw)) ? Number(raw) : raw', SAVE_DRAFT)
        self.assertIn('const saves = posts.filter((p) => isSavePath(p.path));', SAVE_DRAFT)
        self.assertIn('const bad = saves.find((p) => (p.errno !== null && p.errno !== 0)', SAVE_DRAFT)
        self.assertIn('const apiOk = posts.filter((p) => isSavePath(p.path) && p.id', SAVE_DRAFT)

    def test_listeners_are_always_removed(self):
        self.assertIn('} finally {', SAVE_DRAFT)
        finally_block = SAVE_DRAFT.split('} finally {', 1)[1]
        self.assertIn("page.off('response', onResp);", finally_block)
        self.assertIn("page.off('request', onReq);", finally_block)


if __name__ == '__main__':
    unittest.main()
