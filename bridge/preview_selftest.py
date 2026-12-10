"""Local-only checks for annotated app previews; no production data or WhatsApp."""
import asyncio
from io import BytesIO
import sqlite3
import time
import unittest
from aiohttp import ClientSession, web
from PIL import Image
import preview_overlay as overlay
from bridge import Bridge

def jpeg():
    out=BytesIO(); Image.new('RGB',(320,240),'gray').save(out,'JPEG');return out.getvalue()

def result(now):
    return {'type':'result','seq':42,'t_in':now,'w':320,'h':240,
            'objects':[['person',.91,30,30,180,210],['helmet',.8,60,35,100,60]]}

class OverlayTests(unittest.TestCase):
    def test_exact_frame_has_boxes_and_distinct_preview_marker(self):
        r=result(100)
        output=overlay.render(jpeg(),r,seq=42,captured_at=100,quality='exact_frame',now=100.5)
        im=Image.open(BytesIO(output));self.assertEqual(im.getexif()[270],overlay.MARKER)
        red,green,blue=im.getpixel((30,100));self.assertGreater(blue,red+60)
        self.assertLessEqual(len(output),1048576)

    def test_wrong_seq_nearest_stale_and_dimensions_rejected(self):
        for field,value in [('seq',43),('quality','nearest_frame'),('captured_at',99),('now',104)]:
            args=dict(seq=42,captured_at=100,quality='exact_frame',now=100.5);args[field]=value
            with self.assertRaises(ValueError):overlay.render(jpeg(),result(100),**args)
        r=result(100);r['w']=640
        with self.assertRaises(ValueError):overlay.render(jpeg(),r,seq=42,captured_at=100,quality='exact_frame',now=100.5)

    def test_empty_detection_does_not_reuse_previous_boxes(self):
        r=result(100);r['objects']=[]
        output=overlay.render(jpeg(),r,seq=42,captured_at=100,quality='exact_frame',now=100.5)
        red,green,blue=Image.open(BytesIO(output)).getpixel((30,100))
        self.assertLess(abs(blue-red),5)

    def test_only_latest_fresh_inference_result_selected(self):
        old=result(90);new=result(99);skip={'type':'skip','seq':43,'t_in':100}
        self.assertIs(overlay.latest_result([new,skip,old],100),new)
        self.assertIsNone(overlay.latest_result([old,skip],100))

class HttpPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_bridge_uploads_exact_annotated_frame_and_safe_fallback(self):
        at=time.time(); r=result(at); uploads=[]; quality='exact_frame'
        async def results(req): return web.json_response({'results':[r]})
        async def frame(req):
            self.assertEqual(req.query['seq'],'42')
            return web.Response(body=jpeg(),content_type='image/jpeg',headers={
                'X-Frame-Received-At':str(at),'X-Source-Frame-Seq':'42','X-Match-Quality':quality})
        async def raw(req):
            return web.Response(body=jpeg(),content_type='image/jpeg',headers={
                'X-Frame-Received-At':str(at),'X-Source-Frame-Seq':'45'})
        async def upload(req):
            self.assertEqual(req.headers['Authorization'],'Bearer fixture')
            form=await req.post();uploads.append((form['source_frame_seq'],form['file'].file.read()))
            return web.Response(status=204)
        app=web.Application();app.router.add_get('/api/results',results)
        app.router.add_get('/api/evidence/cam-test',frame);app.router.add_get('/api/preview/cam-test',raw)
        app.router.add_put('/edge/v1/cameras/cam-test/preview',upload)
        runner=web.AppRunner(app);await runner.setup();site=web.TCPSite(runner,'127.0.0.1',0);await site.start()
        port=site._server.sockets[0].getsockname()[1];base='http://127.0.0.1:'+str(port)
        db=sqlite3.connect(':memory:');bridge=Bridge(db,base,'fixture',relay=base,cameras=['cam-test'],test_http=True)
        try:
            async with ClientSession() as http:
                await bridge.previews(http)
                quality='nearest_frame';await bridge.previews(http)
            self.assertEqual([seq for seq,_ in uploads],['42','45'])
            im=Image.open(BytesIO(uploads[0][1]));red,green,blue=im.getpixel((30,100))
            self.assertGreater(blue,red+60)
            im=Image.open(BytesIO(uploads[1][1]));red,green,blue=im.getpixel((30,100))
            self.assertLess(abs(blue-red),5)
        finally:
            await runner.cleanup();db.close()

if __name__=='__main__':unittest.main()
