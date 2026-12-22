import unittest,tempfile,os
from unittest.mock import patch
import app
class InlineWorker:
    def __init__(self,target,args,daemon=True):
        self.target=target
        self.args=args

    def start(self):
        self.target(*self.args)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        worker_patch=patch.object(app.threading,'Thread',InlineWorker)
        worker_patch.start()
        self.addCleanup(worker_patch.stop)
        app.FAILOVER_WORKERS.clear()
        app.ATTEMPTED.clear()
        self.tmp=tempfile.TemporaryDirectory();app.DATA=self.tmp.name;app.TOKEN='test';app.PENDING.clear();app.COOLDOWN.clear();app.STATE['settings']=dict(app.DEFAULT,channels={'9.1':'870'});app.init();self.s=dict(app.DEFAULT,channels={'9.1':'870'},enabled=True);app.STATE['settings']=self.s
        self.key='6-stream-1234ABCD-9.1-192.168.50.44';self.activity={self.key:'Watching ch9.1 TestStation from TestTV: strength=90% quality=60% symbol=100%'}
    def tearDown(self): self.tmp.cleanup()
    def test_parse(self):
        self.assertEqual(list(app.streams(self.activity))[0][3],60);self.assertIsNone(app.quality('symbol=100%'));self.assertEqual(list(app.streams({'recording-9.1-192.168.50.44':'Recording ch9.1 quality=40%'})),[])
    def test_switch(self):
        calls=[]
        def mock(url,method='GET',**kwargs):
            calls.append((url,method))
            if url.endswith('/dvr/clients/info'):return [{'local_ip':'192.168.50.44','connected':True,'platform':'tvOS 27','hostname':'TestTV'}]
            if url.endswith('/api/status'):return {'status':'playing','channel':{'number':'870' if getattr(mock,'switched',False) else '9.1'}}
            if url.endswith('/dvr'):return {'activity':self.activity}
            if url.endswith('/status.json'):return [{'VctNumber':'9.1','TargetIP':app.STATE['settings']['dvr_ip'],'SignalQualityPercent':60}]
            if method=='POST':
                mock.switched=True
                return {'channel':{'number':'870'}}
            raise AssertionError(url)
        with patch.object(app,'get_json',mock):
            app.process(self.activity,self.s,10);self.assertEqual(calls,[]);app.process(self.activity,self.s,12);self.assertEqual(calls,[]);app.process(self.activity,self.s,13)
        self.assertEqual(sum(m=='POST' for _,m in calls),1)
        with app.db() as c:self.assertEqual(c.execute('SELECT result FROM events').fetchone()[0],'Switch confirmed: independent verification')
    def test_recovery(self):
        with patch.object(app,'get_json') as m:
            app.process(self.activity,self.s,10);app.process({self.key:self.activity[self.key].replace('quality=60%','quality=61%')},self.s,13);m.assert_not_called()
    def test_ipad(self):
        with patch.object(app,'get_json',return_value=[{'local_ip':'192.168.50.44','connected':True,'platform':'iPadOS 27'}]) as m:
            app.process(self.activity,self.s,10);app.process(self.activity,self.s,13);self.assertEqual(m.call_count,1)
    def test_monitor_only(self):
        with patch.object(app,'get_json') as m:app.process(self.activity,dict(self.s,enabled=False),10);app.process(self.activity,dict(self.s,enabled=False),20);m.assert_not_called()
    def test_restart_restores_enabled(self):
        app.save_settings(self.s);app.init();self.assertTrue(app.STATE['settings']['enabled'])
    def test_restart_restores_disabled(self):
        app.save_settings(dict(self.s,enabled=False));app.init();self.assertFalse(app.STATE['settings']['enabled'])
    def test_no_token_disarms(self):
        app.save_settings(self.s)
        with patch.object(app,'TOKEN',''): app.init()
        self.assertFalse(app.STATE['settings']['enabled'])
    def test_legacy_migration_and_history(self):
        old={k:v for k,v in self.s.items() if k not in ('dvr_ip','tuner_ip')}
        app.save_settings(old)
        app.event('TestTV','9.1','870',60,'Switch confirmed')
        with app.db() as c: c.execute('INSERT INTO samples VALUES (?,?,?,?,?,?)',(123,'tuner0','9.1',60,90,100))
        app.init()
        self.assertEqual(app.STATE['settings'],self.s)
        with app.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM events').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM samples').fetchone()[0],1)
    def test_ip_changes(self):
        s=app.validate(dict(self.s,dvr_ip='192.168.50.63',tuner_ip='192.168.50.46'))
        app.save_settings(s);app.init();self.assertEqual(app.STATE['settings'],s)
        self.assertEqual(app.tuner_url(s),'http://192.168.50.46:80')
        with patch.object(app,'get_json',return_value={'activity':{}}) as m:
            app.get_activity(s);m.assert_called_once_with('http://192.168.50.63:8089/dvr')
    def test_invalid_ips(self):
        for ip in ['8.8.8.8','127.0.0.1','169.254.169.254','http://192.168.50.45','192.168.50.999']:
            with self.subTest(ip=ip),self.assertRaises(ValueError): app.validate(dict(self.s,dvr_ip=ip))
    def test_changed_dvr_switch_uses_new_address(self):
        s=dict(self.s,dvr_ip='192.168.50.63');app.STATE['settings']=s
        calls=[]
        def mock(url,method='GET',**kwargs):
            calls.append(url)
            if url=='http://192.168.50.63:8089/dvr/clients/info':return [{'local_ip':'192.168.50.44','connected':True,'platform':'tvOS 27','hostname':'TestTV'}]
            if url.endswith('/api/status'):return {'status':'playing','channel':{'number':'870' if getattr(mock,'switched',False) else '9.1'}}
            if url=='http://192.168.50.63:8089/dvr':return {'activity':self.activity}
            if url.endswith('/status.json'):return [{'VctNumber':'9.1','TargetIP':app.STATE['settings']['dvr_ip'],'SignalQualityPercent':60}]
            if method=='POST':
                mock.switched=True
                return {'channel':{'number':'870'}}
            raise AssertionError(url)
        with patch.object(app,'get_json',mock):
            app.process(self.activity,s,10);app.process(self.activity,s,13)
        self.assertIn('http://192.168.50.63:8089/dvr',calls)
        self.assertTrue(any('/api/play/channel/870' in v for v in calls))
    def test_disconnected_flag_does_not_block_verified_tv(self):
        calls=[]
        def mock(url,method='GET',**kwargs):
            calls.append((url,method))
            if url.endswith('/dvr/clients/info'):return [{'local_ip':'192.168.50.44','connected':False,'platform':'tvOS 27','hostname':'TestTV'}]
            if url.endswith('/api/status'):return {'status':'playing','channel':{'number':'870' if getattr(mock,'switched',False) else '9.1'}}
            if url.endswith('/dvr'):return {'activity':self.activity}
            if url.endswith('/status.json'):return [{'VctNumber':'9.1','TargetIP':app.STATE['settings']['dvr_ip'],'SignalQualityPercent':60}]
            if method=='POST':
                mock.switched=True
                return {'channel':{'number':'870'}}
            raise AssertionError(url)
        with patch.object(app,'get_json',mock):
            app.process(self.activity,self.s,10);app.process(self.activity,self.s,13)
        self.assertEqual(sum(m=='POST' for _,m in calls),1)
        self.assertEqual(sum(u.endswith('/api/status') for u,_ in calls),3)
    def test_disconnected_flag_still_requires_matching_playback(self):
        for playback in [{'status':'playing','channel':{'number':'2.1'}},{'status':'idle'}]:
            with self.subTest(playback=playback):
                app.PENDING.clear();app.COOLDOWN.clear();calls=[]
                def mock(url,method='GET',**kwargs):
                    calls.append((url,method))
                    if url.endswith('/dvr/clients/info'):return [{'local_ip':'192.168.50.44','connected':False,'platform':'tvOS 27'}]
                    if url.endswith('/api/status'):return playback
                    raise AssertionError(url)
                with patch.object(app,'get_json',mock):
                    app.process(self.activity,self.s,10);app.process(self.activity,self.s,13)
                self.assertEqual(len(calls),2)
                self.assertFalse(any(m=='POST' for _,m in calls))
    def test_disconnected_phone_remains_ineligible(self):
        self.assertIsNone(app.eligible([{'local_ip':'192.168.50.44','connected':False,'platform':'iPadOS 27'}],'192.168.50.44'))
    def test_disconnected_flag_still_rechecks_playback_before_post(self):
        calls=[];statuses=iter([{'status':'playing','channel':{'number':'9.1'}},{'status':'playing','channel':{'number':'2.1'}}])
        def mock(url,method='GET',**kwargs):
            calls.append((url,method))
            if url.endswith('/dvr/clients/info'):return [{'local_ip':'192.168.50.44','connected':False,'platform':'tvOS 27'}]
            if url.endswith('/api/status'):return next(statuses)
            if url.endswith('/dvr'):return {'activity':self.activity}
            if url.endswith('/status.json'):return [{'VctNumber':'9.1','TargetIP':app.STATE['settings']['dvr_ip'],'SignalQualityPercent':60}]
            raise AssertionError(url)
        with patch.object(app,'get_json',mock):
            app.process(self.activity,self.s,10);app.process(self.activity,self.s,13)
        self.assertEqual(sum(u.endswith('/api/status') for u,_ in calls),2)
        self.assertFalse(any(m=='POST' for _,m in calls))
if __name__=='__main__':unittest.main()
