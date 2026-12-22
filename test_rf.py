import unittest
import app
from unittest.mock import patch
from all_tuners_logger import lines

class RFTests(unittest.TestCase):
    def setUp(self):
        p = patch.dict(app.RF_LABELS, {599000000: ('9.1', 'TestStation')}); p.start(); self.addCleanup(p.stop)
        p = patch.dict('all_tuners_logger.RF_LABELS', {599000000: '9.1'}); p.start(); self.addCleanup(p.stop)
        self.rf={'Resource':'tuner3','Frequency':599000000,'SignalStrengthPercent':80,'SignalQualityPercent':64,'SymbolQualityPercent':100}
    def test_known_rf(self):
        t=app.describe_tuner(self.rf)
        self.assertEqual((t['MonitorChannel'],t['MonitorName'],t['MonitorMode']),('9.1','TestStation','rf'))
        self.assertNotIn('VctNumber',t)
        self.assertNotIn('MonitorMode',self.rf)
    def test_virtual_precedence(self):
        t=app.describe_tuner(dict(self.rf,VctNumber='9.2',VctName='TestStation2'))
        self.assertEqual((t['MonitorChannel'],t['MonitorMode']),('9.2','virtual'))
    def test_unknown_frequency(self):
        t=app.describe_tuner(dict(self.rf,Frequency=545000000))
        self.assertEqual((t['MonitorChannel'],t['MonitorName'],t['MonitorMode']),('RF 545 MHz','','rf'))
    def test_idle(self):
        t=app.describe_tuner({'Resource':'tuner0'})
        self.assertEqual(t['MonitorMode'],'idle')
        self.assertEqual(app.tuner_samples([t],1),[])
    def test_history_includes_zero(self):
        t=app.describe_tuner(dict(self.rf,SignalQualityPercent=0,SymbolQualityPercent=0))
        self.assertEqual(app.tuner_samples([t],1),[(1,'tuner3','9.1',0,80,0)])
    def test_missing_quality_skipped(self):
        t=app.describe_tuner(dict(self.rf,SignalQualityPercent=None))
        self.assertEqual(app.tuner_samples([t],1),[])
    def test_logger(self):
        result=list(lines([self.rf,{'Resource':'tuner0'},dict(self.rf,VctNumber='9.2'),dict(self.rf,Frequency=545000000)],'stamp'))
        self.assertEqual(len(result),3)
        self.assertIn('tuner3 9.1 SS=80 SNQ=64 SEQ=100 MODE=rf FREQ=599000000',result[0])
        self.assertIn('tuner3 9.2',result[1]); self.assertIn('MODE=virtual',result[1]); self.assertIn('RF-545000000Hz',result[2])
