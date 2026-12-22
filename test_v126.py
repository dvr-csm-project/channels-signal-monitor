"""Regression coverage for v1.2.4–1.2.6; no network or production files."""
import copy
import json
import tempfile
import unittest
from unittest.mock import patch
import app
import recording as r


class DirectTunerTests(unittest.TestCase):
    def test_verification(self):
        s = dict(app.DEFAULT, threshold=60)
        def tuner(q, **kw):
            return dict({'VctNumber':'9.1', 'TargetIP':s['dvr_ip'],
                         'SignalQualityPercent':q}, **kw)
        cases = [([tuner(55)], True), ([tuner(60)], True),
                 ([tuner(61)], False), ([tuner(100)], False),
                 ([tuner(0), tuner(100)], False),
                 ([tuner(45), tuner(55)], True), ([], False),
                 ([tuner(None)], False), ([tuner(True)], False),
                 ([tuner(101)], False), ([tuner(0, TargetIP='192.168.50.90')], False),
                 ([{'Frequency':599000000, 'SignalQualityPercent':0}], False),
                 ({}, False)]
        for response, expected in cases:
            with self.subTest(response=response), patch.object(app,'get_json',return_value=response) as mock:
                self.assertIs(app.verify_tuner_quality(s,'9.1')[0], expected)
                mock.assert_called_once_with(app.tuner_url(s)+'/status.json')
        with patch.object(app,'get_json',side_effect=TimeoutError):
            self.assertFalse(app.verify_tuner_quality(s,'9.1')[0])


class SettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        for p in (patch.object(app,'DATA',tmp.name), patch.object(app,'TOKEN',''),
                  patch.dict(app.STATE,settings=copy.deepcopy(app.DEFAULT))):
            p.start(); self.addCleanup(p.stop)
        app.init()

    def test_defaults_and_restart(self):
        s=app.STATE['settings']; self.assertEqual(s['channels'],{})
        for key in ('enabled','recording_enabled','recording_auto_trash','recording_relaxed'):
            self.assertIs(s[key],False)
        self.assertEqual(s['recording_lead'],5)
        self.assertEqual(app.validate(s),s)
        app.init();self.assertEqual(app.STATE['settings'],s)

    def test_lead_bounds(self):
        for n in (2,5,60):
            with self.subTest(n=n): self.assertEqual(app.validate(dict(app.DEFAULT,recording_lead=n))['recording_lead'],n)
        for n in (0,1,61):
            with self.subTest(n=n),self.assertRaises(ValueError): app.validate(dict(app.DEFAULT,recording_lead=n))

    def test_legacy_lead_migration(self):
        app.save_settings(dict(app.DEFAULT,recording_lead=1,threshold=65))
        app.init();self.assertEqual(app.STATE['settings']['recording_lead'],2)
        self.assertEqual(app.STATE['settings']['threshold'],65)
        with app.db() as c:
            self.assertEqual(json.loads(c.execute('SELECT value FROM config WHERE id=1').fetchone()[0])['recording_lead'],2)
        app.init();self.assertEqual(app.STATE['settings']['recording_lead'],2)


class DurationTests(unittest.TestCase):
    def setUp(self):
        self.p={'start':1000,'duration':1890,'backup_start':940,'backup_duration':1950}
        self.f={'Completed':True,'Processed':True,'FileSize':12345,'Checksum':'test',
                'CreatedAt':1011,'Duration':1878.401933,'Airing':{'Time':1030,'Duration':1800}}

    def test_padding_exception(self):
        self.assertFalse(r.complete(self.f,self.p))
        self.assertTrue(r.complete(self.f,self.p,relaxed=True))
        for shortfall in (0,5,10,15,15.1,20):
            with self.subTest(shortfall=shortfall):
                self.assertEqual(r.complete(dict(self.f,Duration=1890-shortfall),self.p,relaxed=True),shortfall<=15)

    def test_missing_or_insufficient_padding(self):
        for f in (dict(self.f,CreatedAt=1028),dict(self.f,CreatedAt=None),
                  dict(self.f,Airing={}),dict(self.f,Airing={'Time':1000,'Duration':1800}),
                  dict(self.f,Airing={'Time':1030,'Duration':1858})):
            with self.subTest(f=f): self.assertFalse(r.complete(f,self.p,relaxed=True))

    def test_other_integrity_required(self):
        for update in ({'Completed':False},{'Processed':False},{'Checksum':''},{'Deleted':True},{'FileSize':0}):
            with self.subTest(update=update): self.assertFalse(r.complete(dict(self.f,**update),self.p,relaxed=True))

    def test_backup_duration_strict(self):
        for actual in (1950,1945,1940):
            with self.subTest(actual=actual): self.assertEqual(r.complete(dict(self.f,Duration=actual),self.p,True,True),actual>=1945)

    def test_legacy_duration(self):
        p={'start':1000,'duration':1890}
        self.assertEqual(r.backup_start(p),1000);self.assertEqual(r.backup_duration(p),1890)
        self.assertTrue(r.complete(dict(self.f,Duration=1890),p,True))

    def test_overlap(self):
        p=dict(self.p,fallback='6003')
        for start,duration,ch,expected in [(940,100,'6003',True),(900,100,'6003',True),
            (2800,200,'6003',True),(840,100,'6003',False),(2890,100,'6003',False),
            (940,100,'870',False),(1200,100,'6003',True),(940,None,'6003',True)]:
            with self.subTest(start=start,duration=duration,ch=ch):
                self.assertEqual(r.backup_overlap({'Time':start,'Duration':duration,'Channels':[ch]},p),expected)

if __name__=='__main__': unittest.main()
