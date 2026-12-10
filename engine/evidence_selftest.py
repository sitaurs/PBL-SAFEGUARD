"""Regression checks for held tracks, frame binding and annotated evidence; no live I/O."""
import copy
from io import BytesIO
import sqlite3
import unittest
from PIL import Image
import core
import temporal as T
import evidence
import backend_journal as journal

class EvidenceTests(unittest.TestCase):
    def camera(self):
        ce = core.CameraEngine('cam-test', {})
        ce.mode = T.NORMAL; ce.last_t = 100
        f = T.Filter('helmet', ce.p); f.state = T.VIOLATION; f.last = (100, T.MISSING)
        ce.filters[1] = {'helmet': f}
        ce.view[1] = {'id':1, 'box':[20,30,150,220], 'conf':0.9,
                      'labels':{'helmet':T.MISSING}, 't':100}
        ce.frame_reference = {'source_frame_seq':10, 'source_frame_at':100,
                              'source_width':320, 'source_height':240,'source_objects':[]}
        return ce

    def test_lost_track_does_not_open_on_empty_new_frame(self):
        ce=self.camera(); ce.last_t=100.1; ce.incident_step(100.1)
        self.assertIsNone(ce.incident)

    def test_unknown_or_present_or_weak_person_cannot_open(self):
        for label,conf in [(T.UNKNOWN,.9),(T.PRESENT,.9),(T.MISSING,.39)]:
            ce=self.camera(); ce.view[1].update(conf=conf,labels={'helmet':label})
            ce.incident_step(100); self.assertIsNone(ce.incident)

    def test_current_missing_person_opens_with_bound_evidence(self):
        ce=self.camera(); ce.incident_step(100)
        self.assertEqual(ce.incident['source_frame_seq'],10)
        self.assertEqual(ce.incident['evidence_people'][0]['id'],1)
        self.assertEqual(ce.incident['kinds'],['helmet'])

    def test_person_cut_at_horizontal_boundary_does_not_open(self):
        for box in [[0,3,81,240],[250,3,320,240]]:
            ce=self.camera(); ce.view[1]['box']=box
            ce.incident_step(100); self.assertIsNone(ce.incident)

    def image_and_incident(self):
        ce=self.camera(); ce.incident_step(100)
        b=BytesIO(); Image.new('RGB',(320,240),'gray').save(b,'JPEG')
        return ce.incident,b.getvalue()

    def test_mismatched_or_nearest_or_no_person_rejected(self):
        inc,jpeg=self.image_and_incident()
        for seq,at,quality in [(11,100,'exact_frame'),(10,101,'exact_frame'),(10,100,'nearest_frame')]:
            with self.assertRaises(ValueError): evidence.prepare(inc,jpeg,seq,at,quality)
        inc['evidence_people']=[]
        with self.assertRaises(ValueError): evidence.prepare(inc,jpeg,10,100,'exact_frame')

    def test_annotated_pixels_and_original_audit_survive_dedup(self):
        inc,raw=self.image_and_incident()
        rendered,metadata=evidence.prepare(inc,raw,10,100,'exact_frame')
        im=Image.open(BytesIO(rendered))
        self.assertEqual(im.getexif()[270],evidence.MARKER)
        r,g,b=im.getpixel((20,100)); self.assertGreater(r,g+40)
        db=sqlite3.connect(':memory:'); journal.setup(db); journal.record(db,inc,now=100)
        journal.capture(db,inc,rendered,100,10,'exact_frame',original_jpeg=raw,metadata=metadata)
        journal.capture(db,inc,b'changed',100,10,'exact_frame',original_jpeg=b'changed',metadata='{}')
        self.assertEqual(db.execute('SELECT count(*) FROM backend_evidence').fetchone()[0],1)
        self.assertEqual(db.execute('SELECT original_jpeg FROM backend_evidence_audit').fetchone()[0],raw)
        self.assertEqual(db.execute('SELECT jpeg FROM backend_evidence').fetchone()[0],rendered)

if __name__=='__main__': unittest.main()
