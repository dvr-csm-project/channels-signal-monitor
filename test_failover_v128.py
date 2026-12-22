import app
import copy
import unittest
from unittest.mock import patch

IP = '192.168.50.100'
KEY = '6-stream-10A00000-9.1-' + IP

def playing(ch, state='playing'):
    return {
        'status': state,
        'dvr_ready': True,
        'channel': {'number': ch}
    }

def stopped():
    return {'status': 'stopped', 'dvr_ready': True}


class FailoverTests(unittest.TestCase):

    def setUp(self):
        self.settings = copy.deepcopy(app.DEFAULT)
        self.settings.update(
            enabled=True,
            threshold=60,
            delay=3,
            channels={'9.1':'870'},
            dvr_ip='192.168.50.10',
            tuner_ip='192.168.50.20'
        )

        app.TOKEN = 'test-only'
        app.STATE['settings'] = copy.deepcopy(self.settings)
        app.PENDING.clear()
        app.COOLDOWN.clear()
        app.ATTEMPTED.clear()
        app.FAILOVER_WORKERS.clear()

        self.status = playing('9.1')
        self.activity = {
            KEY: 'Watching ch9.1 WFTV from Test TV: quality=56%'
        }
        self.tuner_quality = 55
        self.events = []
        self.commands = []
        self.tune_count = 0
        self.scenario = 'success'

    def request(self,url,method='GET',body=None,timeout=3):

        if url.endswith('/dvr/clients/info'):
            platform = (
                'iOS' if self.scenario=='unsupported'
                else 'AndroidTV'
            )
            return [{
                'local_ip': IP,
                'hostname': 'Test TV',
                'platform': platform
            }]

        if url.endswith('/status.json'):
            return [{
                'VctNumber':'9.1',
                'TargetIP':'192.168.50.10',
                'SignalQualityPercent':self.tuner_quality
            }]

        if url.endswith('/dvr'):
            return {'activity':copy.deepcopy(self.activity)}

        if url.endswith('/api/status'):
            if self.scenario=='offline' and self.tune_count:
                raise TimeoutError('Client unavailable')
            return copy.deepcopy(self.status)

        if method=='POST':
            endpoint=url.split(':57000',1)[1]
            self.commands.append((endpoint,timeout))

            if endpoint=='/api/stop':
                self.status=stopped()
                self.activity={}
                return self.status

            if endpoint=='/api/play/channel/870':
                self.tune_count+=1

                if self.tune_count==1:

                    if self.scenario=='late_success':
                        self.status=playing('870')
                        raise TimeoutError('timed out')

                    if self.scenario=='manual_change':
                        self.status=playing('35.1')
                        raise TimeoutError('timed out')

                    if self.scenario=='manual_pause':
                        self.status=playing('9.1','paused')
                        raise TimeoutError('timed out')

                    if self.scenario=='disabled':
                        app.STATE['settings']['enabled']=False
                        self.status=stopped()
                        self.activity={}
                        raise TimeoutError('timed out')

                    if self.scenario=='recovered':
                        self.status=playing('9.1')
                        self.activity={
                            KEY:'Watching ch9.1 WFTV: quality=100%'
                        }
                        raise TimeoutError('timed out')

                    if self.scenario=='buffering':
                        self.status=playing('870','buffering')
                        return self.status

                    if self.scenario in (
                        'lost_stream','both_fail','offline',
                        'error_dialog'
                    ):
                        self.activity={}
                        self.status=stopped()

                        if self.scenario=='error_dialog':
                            self.status=playing('9.1','error')

                        raise TimeoutError('timed out')

                    if self.scenario=='false_response':
                        return playing('870')

                if self.scenario=='both_fail':
                    raise TimeoutError('timed out')

                self.status=playing('870')
                self.activity={}
                return self.status

        raise AssertionError('Unexpected request: '+url)

    def run_worker(self):
        app.FAILOVER_WORKERS.add(IP)

        with patch.object(app,'get_json',self.request), \
             patch.object(app,'event',
                          lambda *args:self.events.append(args)), \
             patch.object(app.time,'sleep',lambda n:None):

            app.failover_worker(
                KEY,'9.1',IP,56,self.settings
            )

        self.assertNotIn(IP,app.FAILOVER_WORKERS)
        self.assertIn(IP,app.COOLDOWN)

    def result(self):
        return self.events[-1][-1] if self.events else ''

    def test_01_normal_switch(self):
        self.run_worker()
        self.assertEqual(self.tune_count,1)
        self.assertIn('independent verification',self.result())
        self.assertEqual(self.commands[0][1],15)

    def test_02_false_alarm(self):
        self.tuner_quality=96
        self.run_worker()
        self.assertEqual(self.commands,[])
        self.assertIn('Failover suppressed',self.result())

    def test_03_lost_original_stream(self):
        self.scenario='lost_stream'
        self.run_worker()
        self.assertEqual(self.tune_count,2)
        self.assertIn('after playback recovery',self.result())
        self.assertIn(('/api/stop',10),self.commands)

    def test_04_error_dialog(self):
        self.scenario='error_dialog'
        self.run_worker()
        self.assertIn('after playback recovery',self.result())

    def test_05_late_success(self):
        self.scenario='late_success'
        self.run_worker()
        self.assertEqual(self.tune_count,1)
        self.assertIn('Switch confirmed',self.result())

    def test_06_manual_channel_change(self):
        self.scenario='manual_change'
        self.run_worker()
        self.assertEqual(len(self.commands),1)

    def test_07_manual_pause(self):
        self.scenario='manual_pause'
        self.run_worker()
        self.assertEqual(len(self.commands),1)

    def test_08_disabled_during_switch(self):
        self.scenario='disabled'
        self.run_worker()
        self.assertEqual(len(self.commands),1)

    def test_09_signal_recovered(self):
        self.scenario='recovered'
        self.run_worker()
        self.assertEqual(len(self.commands),1)

    def test_10_both_attempts_fail(self):
        self.scenario='both_fail'
        self.run_worker()
        self.assertEqual(self.tune_count,2)
        self.assertEqual(len(self.commands),3)
        self.assertIn('not confirmed after recovery',self.result())

    def test_11_client_offline(self):
        self.scenario='offline'
        self.run_worker()
        self.assertEqual(len(self.commands),1)

    def test_12_unsupported_client(self):
        self.scenario='unsupported'
        self.run_worker()
        self.assertEqual(self.commands,[])

    def test_13_already_stopped_initially(self):
        self.status=stopped()
        self.run_worker()
        self.assertEqual(self.commands,[])

    def test_14_fallback_buffering(self):
        self.scenario='buffering'
        self.run_worker()
        self.assertEqual(len(self.commands),1)
        self.assertNotIn('Switch confirmed',self.result())

    def test_15_false_confirmation_response(self):
        self.scenario='false_response'
        self.run_worker()
        self.assertEqual(self.tune_count,2)
        self.assertIn('after playback recovery',self.result())

    def test_16_confirmation_delay(self):
        with patch.object(app.threading,'Thread') as thread:
            app.process(self.activity,self.settings,100)
            app.process(self.activity,self.settings,102)
            thread.assert_not_called()
            app.process(self.activity,self.settings,103)
            thread.assert_called_once()

    def test_17_duplicate_worker_prevented(self):
        app.FAILOVER_WORKERS.add(IP)
        with patch.object(app.threading,'Thread') as thread:
            app.process(self.activity,self.settings,100)
            app.process(self.activity,self.settings,105)
            thread.assert_not_called()

    def test_18_no_repeat_same_failure(self):
        app.ATTEMPTED.add(KEY)
        with patch.object(app.threading,'Thread') as thread:
            app.process(self.activity,self.settings,100)
            app.process(self.activity,self.settings,105)
            thread.assert_not_called()

    def test_19_new_incident_after_recovery(self):
        app.ATTEMPTED.add(KEY)
        app.process({},self.settings,100)
        self.assertNotIn(KEY,app.ATTEMPTED)

    def test_20_monitor_only(self):
        self.settings['enabled']=False
        app.STATE['settings']['enabled']=False
        with patch.object(app.threading,'Thread') as thread:
            app.process(self.activity,self.settings,100)
            app.process(self.activity,self.settings,105)
            thread.assert_not_called()


    def test_21_signal_recovers_after_stop(self):
        self.scenario='lost_stream'
        original_request=self.request

        def request(url,method='GET',body=None,timeout=3):
            result=original_request(url,method,body,timeout)
            if url.endswith('/api/stop'):
                self.activity={
                    KEY:'Watching ch9.1 WFTV: quality=100%'
                }
            return result

        self.request=request
        self.run_worker()
        self.assertEqual(self.tune_count,2)
        self.assertIn('after playback recovery',self.result())

    def test_22_manual_change_after_stop(self):
        self.scenario='lost_stream'
        original_request=self.request

        def request(url,method='GET',body=None,timeout=3):
            result=original_request(url,method,body,timeout)
            if url.endswith('/dvr') and ('/api/stop',10) in self.commands:
                self.status=playing('35.1')
            return result

        self.request=request
        self.run_worker()
        self.assertEqual(self.tune_count,1)
        self.assertIn('Recovery cancelled',self.result())

    def test_23_recovery_window_expires(self):
        self.scenario='lost_stream'
        original_request=self.request
        clock=[100]

        def request(url,method='GET',body=None,timeout=3):
            if url.endswith('/api/play/channel/870'):
                try:
                    return original_request(url,method,body,timeout)
                finally:
                    clock[0]=161
            return original_request(url,method,body,timeout)

        self.request=request
        with patch.object(app.time,'monotonic',lambda:clock[0]):
            self.run_worker()

        self.assertEqual(self.tune_count,1)
        self.assertNotIn(('/api/stop',10),self.commands)
        self.assertIn('time limit reached',self.result())

    def test_24_fallback_finishes_buffering(self):
        self.scenario='buffering'
        original_request=self.request
        checks=[0]

        def request(url,method='GET',body=None,timeout=3):
            if url.endswith('/api/status') and self.tune_count:
                checks[0]+=1
                if checks[0]>=3:
                    self.status=playing('870')
            return original_request(url,method,body,timeout)

        self.request=request
        self.run_worker()
        self.assertEqual(self.tune_count,1)
        self.assertIn('Switch confirmed',self.result())

    def test_25_recovery_not_started_without_token(self):
        app.TOKEN=''
        with patch.object(app.threading,'Thread') as thread:
            app.process(self.activity,self.settings,100)
            app.process(self.activity,self.settings,105)
            thread.assert_not_called()


if __name__=='__main__':
    unittest.main(verbosity=2)
