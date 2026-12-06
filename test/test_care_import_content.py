import unittest
from open_webui.utils.care_import_content import merge_content


class ImportedAttachmentTest(unittest.TestCase):
    def test_untouched_source_may_update(self):
        result,conflict=merge_content('old source','old source','updated source')
        self.assertFalse(conflict);self.assertEqual(result['content'],'updated source')
    def test_native_correction_is_preserved_with_separate_incoming_source(self):
        result,conflict=merge_content('native correction','old source','updated source')
        self.assertTrue(conflict);self.assertEqual(result['content'],'native correction');self.assertEqual(result['legacy_incoming_content'],'updated source')
    def test_missing_old_proof_cannot_restore_manually_cleared_text(self):
        result,conflict=merge_content('',None,'incoming')
        self.assertTrue(conflict);self.assertEqual(result['content'],'')


if __name__=='__main__':unittest.main()
