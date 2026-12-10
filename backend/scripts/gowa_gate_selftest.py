"""No database, network or actual WhatsApp sends."""
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
import unittest
import httpx
from PIL import Image
import gowa_worker as gate

class GateTests(unittest.TestCase):
    def test_unpaired_error_and_connected_states(self):
        s=SimpleNamespace(gowa_base_url='https://example.invalid',gowa_device_id='fixture',gowa_username='fixture',gowa_password='fixture')
        for status,body,expected in [(200,{'results':{'is_connected':True,'is_logged_in':True}},True),
                                     (200,{'results':{'is_connected':False,'is_logged_in':True}},False),
                                     (200,{'results':{}},False),(401,{},False)]:
            r=httpx.Response(status,json=body,request=httpx.Request('GET','https://example.invalid'))
            with patch.object(gate.httpx,'get',return_value=r): self.assertIs(gate.ready(s),expected)
        with patch.object(gate.httpx,'get',side_effect=httpx.ConnectError('fixture')):
            self.assertFalse(gate.ready(s))

    def test_plain_and_corrupt_images_never_call_provider(self):
        provider=gate.gowa.MockGowa(); adapter=gate.AnnotatedOnly(provider)
        b=BytesIO(); Image.new('RGB',(32,32)).save(b,'JPEG')
        for data in [b.getvalue(),b'invalid']:
            result=adapter.send_image('fixture','fixture',data)
            self.assertEqual(result.code,'EVIDENCE_NOT_ANNOTATED')
        self.assertEqual(provider.calls,[])

    def test_annotated_bytes_reach_provider_unchanged(self):
        provider=gate.gowa.MockGowa(); adapter=gate.AnnotatedOnly(provider)
        b=BytesIO(); exif=Image.Exif(); exif[270]='SafeGuard annotated evidence v1'
        Image.new('RGB',(32,32)).save(b,'JPEG',exif=exif)
        result=adapter.send_image('fixture','fixture',b.getvalue())
        self.assertEqual(result.outcome,gate.gowa.ACCEPTED)
        self.assertEqual(len(provider.calls),1)

if __name__=='__main__': unittest.main()
