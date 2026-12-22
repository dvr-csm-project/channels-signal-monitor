import unittest
import copy
from unittest.mock import patch
import recording as r


class ReceptionSafetyTests(unittest.TestCase):

    def setUp(self):
        self.p = {
            'start':1000,
            'duration':1890,
            'backup_start':940,
            'backup_duration':1950,
            'relaxed_at_creation':True
        }

        def stats(v):
            return dict(
                Initial=v,Last=v,Min=v,Max=v,
                Sum=v*945,GoodCount=945,BadCount=0
            )

        self.original = {
            'ID':'100',
            'Path':'original.mpg',
            'GroupID':'original',
            'Completed':True,
            'Processed':True,
            'Duration':1890,
            'CreatedAt':1000,
            'FileSize':2000000000,
            'Checksum':'original-checksum',
            'Airing':{'Time':1030,'Duration':1800},
            'SignalStats':{
                'SS':stats(100),
                'SNQ':stats(100),
                'SEQ':stats(100),
                **{k:stats(0) for k in (
                    'TSERR','NETERR','STREAMTIMEOUT',
                    'DVRBUF','DVRDROP'
                )},
                **{k:dict(GoodCount=945,BadCount=0)
                   for k in (
                    'Grade','NetworkGrade',
                    'SignalGrade','StreamGrade'
                )}
            },
            'BufferStats':{'BufferDrop':stats(0)}
        }

        self.backup = {
            'ID':'101',
            'Path':'backup.mpg',
            'GroupID':'backup',
            'Completed':True,
            'Processed':True,
            'Duration':1950,
            'FileSize':1000000000,
            'Checksum':'backup-checksum'
        }

    def evaluate(self,relaxed=True):
        with patch.object(r,'file_identity',return_value=True):
            return r.evaluation(
                copy.deepcopy(self.original),
                copy.deepcopy(self.backup),
                copy.deepcopy(self.p),60,relaxed
            )[0]

    def test_clean_recording(self):
        self.assertTrue(self.evaluate())

    def test_single_zero_quality_retained(self):
        self.original['SignalStats']['SNQ'].update(
            Min=0,Sum=94400,GoodCount=944,BadCount=1
        )
        self.assertFalse(self.evaluate())

    def test_misleading_quality_aggregate(self):
        self.original['SignalStats']['SNQ'].update(
            Min=0,Sum=94200,GoodCount=944,BadCount=1
        )
        self.assertFalse(self.evaluate())

    def test_threshold_boundary(self):
        self.original['SignalStats']['SNQ']['Min']=60
        self.assertFalse(self.evaluate())

    def test_single_transport_error(self):
        self.original['SignalStats']['TSERR'].update(
            Max=1,Sum=1,Last=1,
            GoodCount=944,BadCount=1
        )
        self.assertFalse(self.evaluate())

    def test_twenty_transport_errors(self):
        self.original['SignalStats']['TSERR'].update(
            Max=20,Sum=20,Last=20,
            GoodCount=944,BadCount=1
        )
        self.assertFalse(self.evaluate())

    def test_symbol_error(self):
        self.original['SignalStats']['SEQ']['Min']=99
        self.assertFalse(self.evaluate())

    def test_network_error(self):
        self.original['SignalStats']['NETERR']['Max']=1
        self.assertFalse(self.evaluate())

    def test_buffer_drop(self):
        self.original['BufferStats']['BufferDrop']['Max']=1
        self.assertFalse(self.evaluate())

    def test_fractional_sample_count(self):
        self.original['SignalStats']['SNQ']['GoodCount']=944.5
        self.assertFalse(self.evaluate())

    def test_boolean_bad_count(self):
        self.original['SignalStats']['SNQ']['BadCount']=False
        self.assertFalse(self.evaluate())

    def test_clean_padding_exception(self):
        self.original.update(
            Duration=1878.401933,CreatedAt=1011
        )
        self.assertTrue(self.evaluate())
        self.assertFalse(self.evaluate(False))


if __name__=='__main__':
    unittest.main()
